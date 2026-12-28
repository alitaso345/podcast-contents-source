"""AivisSpeechに文を読ませる。同じ形で話せるので、VOICEVOXでも動く。"""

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

RATE = 44_100
MODEL = "https://api.aivis-project.com/v1/aivm-models/{}/download?model_type=AIVMX"


class EngineError(Exception):
    """音声エンジンか、読み方の辞書の問題。"""


@dataclass(frozen=True)
class Voice:
    """`model`はAivisHubのモデルの番号。`style`は、その中の話し方の番号。`volume`は、もう一方の声とのつり合い。"""
    credit: str
    model: str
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

    def __init__(self, url: str = "http://127.0.0.1:10101", cache: Path | None = None):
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

    def prepare(self, voices: Iterable[Voice]) -> None:
        """まだ持っていない声を、AivisHubから取ってくる。"""
        for voice in voices:
            if voice.style not in self._styles():
                self._install(MODEL.format(voice.model))
                if voice.style not in self._styles():
                    raise EngineError(f"「{voice.credit}」に、{voice.style}番の話し方がありません")

    def learn(self, words: Iterable[Word]) -> None:
        """読み方を教える。同じ表記で前に教えたものは、消して置き換える。"""
        self._words = list(words)
        before = self._dictionary()
        added = set()
        for word in self._words:
            query = {"surface": word.surface, "pronunciation": word.reading, "accent_type": word.accent, "word_type": "PROPER_NOUN", "priority": 9}
            try:
                added.add(json.loads(self._call("POST", "/user_dict_word", query)))
            except EngineError as error:
                raise EngineError(f"「{word.surface}」の読み方を覚えられません: {error}") from error
        # エンジンは、表記を全角などに直して覚える。直したあとの表記で比べる
        surfaces = {word["surface"] for key, word in self._dictionary().items() if key in added}
        for key, word in before.items():
            if word["surface"] in surfaces:
                self._call("DELETE", f"/user_dict_word/{key}")

    def reading(self, text: str, voice: Voice) -> str:
        """どう読むかを、かなで返す。「'」の直前で音が下がり、「/」で息の切れ目になる。"""
        read = ""
        for phrase in self._query(text, voice)["accent_phrases"]:
            moras = [mora["text"] for mora in phrase["moras"]]
            moras.insert(phrase["accent"], "'")
            read += "".join(moras) + ("、" if phrase["pause_mora"] else "/")
        return read.removesuffix("/")

    def say(self, text: str, voice: Voice) -> bytes:
        """1文を読んだ音 (16ビット、44.1kHz、モノラル)。"""
        file = self._cache and self._cache / f"{self._key(text, voice)}.pcm"
        if file and file.exists():
            return file.read_bytes()
        query = self._query(text, voice) | {"speedScale": voice.speed, "outputSamplingRate": RATE}
        with wave.open(io.BytesIO(self._call("POST", "/synthesis", {"speaker": voice.style}, query))) as sound:
            if (sound.getframerate(), sound.getnchannels(), sound.getsampwidth()) != (RATE, 1, 2):
                raise EngineError("音の形式が、いつもと違います")
            pcm = sound.readframes(sound.getnframes())
        if file:
            file.parent.mkdir(parents=True, exist_ok=True)
            # 途中で止まっても、切れた音を次に使わないように、書き終えてから名前を付ける
            part = file.with_suffix(".part")
            part.write_bytes(pcm)
            part.replace(file)
        return pcm

    def _key(self, text: str, voice: Voice) -> str:
        used = [astuple(word) for word in self._words if word.surface in text]
        return hashlib.sha256(json.dumps([text, astuple(voice), used]).encode()).hexdigest()[:32]

    def _styles(self) -> set[int]:
        return {style["id"] for speaker in json.loads(self._call("GET", "/speakers")) for style in speaker["styles"]}

    def _dictionary(self) -> dict[str, dict]:
        return json.loads(self._call("GET", "/user_dict"))

    def _install(self, url: str) -> None:
        # この頼みごとだけは、ファイルを送るときの形 (multipart) で書く決まり
        edge = "podcast-voice"
        body = f'--{edge}\r\nContent-Disposition: form-data; name="url"\r\n\r\n{url}\r\n--{edge}--\r\n'.encode()
        self._send("POST", "/aivm_models/install", body, f"multipart/form-data; boundary={edge}")

    def _query(self, text: str, voice: Voice) -> dict:
        return json.loads(self._call("POST", "/audio_query", {"text": text, "speaker": voice.style}))

    def _call(self, method: str, path: str, query: dict | None = None, body: dict | None = None) -> bytes:
        return self._send(method, f"{path}?{urlencode(query or {})}", None if body is None else json.dumps(body).encode())

    def _send(self, method: str, path: str, body: bytes | None, kind: str = "application/json") -> bytes:
        request = urllib.request.Request(self._url + path, method=method, data=body, headers={"Content-Type": kind})
        try:
            with self._opener.open(request, timeout=300) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            raise EngineError(f"音声エンジンが断りました ({error.code}): {error.read().decode(errors='replace')[:300]}") from error
        except OSError as error:
            raise EngineError(f"音声エンジンにつながりません ({self._url}): {error}") from error
