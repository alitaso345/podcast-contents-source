"""VOICEVOXに文を読ませる。"""

import hashlib
import io
import json
import urllib.error
import urllib.request
import wave
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from pathlib import Path
from urllib.parse import urlencode

RATE = 24_000


class EngineError(Exception):
    """VOICEVOXか、読み方の辞書の問題。"""


@dataclass(frozen=True)
class Voice:
    name: str
    style: int
    speed: float
    volume: float


@dataclass(frozen=True)
class Word:
    """読み方の辞書の1語。`accent`は、下がる直前の拍の番号。0なら下がらない。"""
    surface: str
    reading: str
    accent: int


def read_words(path: Path) -> list[Word]:
    words = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        try:
            surface, reading, accent = line.split("\t")
            words.append(Word(surface, reading, int(accent)))
        except ValueError:
            raise EngineError(f"{path.name}:{number}: 「表記、読み、アクセント」をタブで区切ってください") from None
    return words


class Engine:
    """- Parameter cache: 作った音を文ごとに残す場所。原稿を少し直したとき、変わった文だけを作り直せる。"""

    def __init__(self, url: str = "http://127.0.0.1:50021", cache: Path | None = None):
        self._url = url
        self._cache = cache
        self._words: list[Word] = []
        # 手元で動いているので、社内などの中継を通さない
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def is_running(self) -> bool:
        try:
            return bool(self._call("GET", "/version"))
        except EngineError:
            return False

    def learn(self, words: Iterable[Word]) -> None:
        """読み方を教える。VOICEVOXにもとからある言葉は、消さない。"""
        self._words = list(words)
        known = {word["surface"]: key for key, word in json.loads(self._call("GET", "/user_dict")).items()}
        for word in self._words:
            query = {"surface": word.surface, "pronunciation": word.reading, "accent_type": word.accent, "word_type": "PROPER_NOUN", "priority": 9}
            key = known.get(_wide(word.surface))
            try:
                self._call("PUT" if key else "POST", f"/user_dict_word/{key}" if key else "/user_dict_word", query)
            except EngineError as error:
                raise EngineError(f"「{word.surface}」の読み方を覚えられません: {error}") from error

    def reading(self, text: str, voice: Voice) -> str:
        """どう読むかを、かなで返す。「'」の直前で音が下がる。"""
        return self._query(text, voice)["kana"]

    def say(self, text: str, voice: Voice) -> bytes:
        """1文を読んだ音 (16ビット、24kHz、モノラル)。"""
        file = self._cache and self._cache / f"{self._key(text, voice)}.pcm"
        if file and file.exists():
            return file.read_bytes()
        query = self._query(text, voice) | {"speedScale": voice.speed, "volumeScale": voice.volume}
        with wave.open(io.BytesIO(self._call("POST", "/synthesis", {"speaker": voice.style}, query))) as sound:
            if (sound.getframerate(), sound.getnchannels(), sound.getsampwidth()) != (RATE, 1, 2):
                raise EngineError("音の形式が、いつもと違います")
            pcm = sound.readframes(sound.getnframes())
        if file:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(pcm)
        return pcm

    def _key(self, text: str, voice: Voice) -> str:
        used = [astuple(word) for word in self._words if word.surface in text]
        return hashlib.sha256(json.dumps([text, astuple(voice), used]).encode()).hexdigest()[:32]

    def _query(self, text: str, voice: Voice) -> dict:
        return json.loads(self._call("POST", "/audio_query", {"text": text, "speaker": voice.style}))

    def _call(self, method: str, path: str, query: dict | None = None, body: dict | None = None) -> bytes:
        request = urllib.request.Request(
            f"{self._url}{path}?{urlencode(query or {})}", method=method,
            data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=300) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            raise EngineError(f"VOICEVOXが断りました ({error.code}): {error.read().decode(errors='replace')[:300]}") from error
        except OSError as error:
            raise EngineError(f"VOICEVOXにつながりません ({self._url}): {error}") from error


def _wide(text: str) -> str:
    """VOICEVOXは、辞書の表記を全角にして覚える。"""
    return "".join(chr(ord(letter) + 0xFEE0) if "!" <= letter <= "~" else letter for letter in text)
