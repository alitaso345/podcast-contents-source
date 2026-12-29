"""できあがった音声を文字に起こし、原稿と違って聞こえる所を見つける。"""

import re
import subprocess
from array import array
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cache
from pathlib import Path

# 間に合っている音がこの数以下なら、前後の違いを1つにまとめる
NEAR = 2
# 違う音がこの数より少なければ、機械の聞き違いとみなす
SMALL = 2
# 数と、すぐあとの1文字 (単位)
NUMBER = re.compile(r"\d+(?:\.\d+)?(?:パーセント|.)?")
# 聞き取りに使うモデル。初めて使うときに、約1.6GBを取ってくる
MODEL = "large-v3-turbo"
# モデルが受け取る、1秒あたりの数
HEARING_RATE = 16000


class HearError(Exception):
    """文字に起こせない。"""


@dataclass(frozen=True)
class Difference:
    """`second`から始まる所で、`sentence`の`written`という音が、`heard`と聞こえた。"""
    second: float
    sentence: str
    written: str
    heard: str


def differences(script: list[tuple[str, str]], heard: list[tuple[float, str]]) -> tuple[float, list[Difference]]:
    """原稿 (文と読み) と、聞こえたもの (秒と読み) を、読みで比べる。

    - Returns: 原稿の音のうち合っている割合と、違う所。
    """
    owners, written = _spread(script)
    seconds, sounds = _spread([(second, reading) for second, reading in heard])
    matcher = SequenceMatcher(None, written, sounds, autojunk=False)
    same = sum(block.size for block in matcher.get_matching_blocks())
    spans: list[list[int]] = []
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == "equal":
            continue
        if spans and a - spans[-1][1] <= NEAR:
            spans[-1][1], spans[-1][3], spans[-1][4] = b, d, spans[-1][4] + max(b - a, d - c)
        else:
            spans.append([a, b, c, d, max(b - a, d - c)])
    found = [
        Difference(seconds[min(c, len(seconds) - 1)] if seconds else 0.0, owners[min(a, len(owners) - 1)], written[a:b], sounds[c:d])
        for a, b, c, d, wrong in spans if wrong >= SMALL
    ]
    return same / len(written), found


def misheard_numbers(script: list[str], heard: list[tuple[float, str]]) -> list[Difference]:
    """原稿の数が、単位まで同じに聞こえたかを見る。

    「900行」と「900秒」は1音しか違わないので、`differences`では聞き違いとして隠れる。読みではなく、文字で比べる。
    """
    owners, written = _letters([(sentence, sentence) for sentence in script])
    seconds, letters = _letters(heard)
    place: list[int | None] = [None] * len(written)
    for a, b, size in SequenceMatcher(None, written, letters, autojunk=False).get_matching_blocks():
        place[a:a + size] = range(b, b + size)
    found = []
    for number in NUMBER.finditer(written):
        # 端の文字が聞こえていなければ、その外側で聞こえた文字までを取る
        before = [at for at in place[:number.start()] if at is not None]
        after = [at for at in place[number.end():] if at is not None]
        first, last = place[number.start()], place[number.end() - 1]
        start = first if first is not None else before[-1] + 1 if before else 0
        end = last + 1 if last is not None else after[0] if after else len(letters)
        if letters[start:end] != number[0]:
            second = seconds[min(start, len(seconds) - 1)] if seconds else 0.0
            found.append(Difference(second, owners[number.start()], number[0], letters[start:end]))
    return found


def transcribe(path: Path) -> list[tuple[float, str]]:
    """音声を文字に起こす。始まりの秒と、聞こえた言葉。"""
    try:
        import numpy
        model = _model()
    except ImportError as error:
        raise HearError("文字に起こすには、faster-whisperが要ります。pip install faster-whisper で入れてください") from error
    sound = numpy.frombuffer(samples(path), numpy.float32)
    pieces, _ = model.transcribe(sound, language="ja", beam_size=2, condition_on_previous_text=False)
    return [(piece.start, piece.text) for piece in pieces]


@cache
def _model():
    """使い終わっても約1.5GBが残るので、何回分を起こすときも、1つを使い回す。"""
    from faster_whisper import WhisperModel
    return WhisperModel(MODEL, compute_type="int8")


def samples(path: Path) -> array:
    """音声を、モデルが受け取る数の並びにする。faster-whisperに読ませると、一緒に入る部品の版が合わずに止まることがある。"""
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(HEARING_RATE), "pipe:"], capture_output=True)
    if result.returncode:
        raise HearError(f"{path.name}を読めません。{result.stderr.decode().strip()}")
    return array("f", result.stdout)


def _spread(rows: list[tuple]) -> tuple[list, str]:
    """読みの1音ごとに、どの行のものかを付ける。"""
    return _join((owner, re.sub(r"[^ァ-ヴー]", "", reading)) for owner, reading in rows)


def _letters(rows: list[tuple]) -> tuple[list, str]:
    """文の1文字ごとに、どの行のものかを付ける。数の書き方をそろえ、句読点を除く。"""
    digits = str.maketrans("一二三四五六七八九", "123456789")
    return _join((owner, re.sub(r"[、。,，「」？！?!\s]", "", text).replace("%", "パーセント").translate(digits)) for owner, text in rows)


def _join(rows: Iterable[tuple]) -> tuple[list, str]:
    owners, whole = [], ""
    for owner, part in rows:
        owners += [owner] * len(part)
        whole += part
    return owners, whole
