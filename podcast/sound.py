"""1回分の音声を作り、MP3にする。"""

import hashlib
import json
import os
import re
import subprocess
from array import array
from dataclasses import asdict, astuple, dataclass
from operator import mul
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from podcast.music import DIVIDER, ENDING, OPENING
from podcast.script import Episode
from podcast.voice import RATE, Engine, Word

if TYPE_CHECKING:
    from podcast.feed import Show

MINIMUM = 300.0
# 文の間、話し手が変わる間、節の前、鈴の音のあとの秒数。声の前後にも、0.1秒ずつ間がある。
SENTENCE, TURN, SECTION, BELL = 0.2, 0.3, 0.7, 0.25
# 1文ずつそろえる大きさ (最大を1とする)。あとで全体を上げるので、余裕を持たせる
LEVEL = 0.1
# 左右のスピーカーから同じ音を出したときの大きさ。ポッドキャストで広く使われている値
LOUDNESS = -16.0
# 声より低い所には雑音しかない
NO_RUMBLE = "highpass=f=80"


class SoundError(Exception):
    """音声を作れない。"""


@dataclass(frozen=True)
class Audio:
    """できあがった1回分の音声。`starts`は、節の始まる秒。`made_from`は、何から作ったかの印。"""
    seconds: float
    bytes: int
    starts: tuple[float, ...]
    made_from: str


def sentences(text: str) -> list[str]:
    """文に分ける。かっこの中の文は、外の文とひと続きにする。"""
    found, depth, start = [], 0, 0
    for place, letter in enumerate(text, 1):
        depth += (letter in "「『（") - (letter in "」』）")
        if letter in "。！？" and depth == 0 and text[place:place + 1] not in ("。", "！", "？"):
            found.append(text[start:place].strip())
            start = place
    return [sentence for sentence in [*found, text[start:].strip()] if sentence]


def even(pcm: bytes, volume: float) -> bytes:
    """声の出ている所の大きさを、どの文でも同じにする。エンジンは、短い返事ほど大きく返す。"""
    samples, step = array("h", pcm), RATE // 50
    parts = (samples[place:place + step] for place in range(0, len(samples), step))
    powers = [sum(map(mul, part, part)) / len(part) for part in parts]
    spoken = [power for power in powers if power > max(powers) / 100]
    if not spoken:
        return pcm
    scale = min(LEVEL * volume * 32768 / fmean(spoken) ** 0.5, 32767 / max(map(abs, samples)))
    return array("h", (int(sample * scale) for sample in samples)).tobytes()


def fingerprint(episode: Episode, show: "Show", words: list[Word]) -> str:
    """話す内容、声、出てくる言葉の読み方だけから作る印。題名や概要を直しても変わらない。"""
    spoken = [[astuple(line) for line in section.lines] for section in episode.sections]
    text = "".join(line.text for section in episode.sections for line in section.lines)
    used = sorted(astuple(word) for word in words if word.surface in text)
    speakers = {line.speaker for section in episode.sections for line in section.lines}
    voices = {speaker: astuple(voice) for speaker, voice in show.voices.items() if speaker in speakers}
    return hashlib.sha256(json.dumps([spoken, used, voices], sort_keys=True).encode()).hexdigest()[:16]


def read_audio(folder: Path, number: int) -> Audio | None:
    try:
        saved = json.loads((folder / f"{number:02}.json").read_text())
    except FileNotFoundError:
        return None
    return Audio(**saved | {"starts": tuple(saved["starts"])})


def make_audio(episode: Episode, show: "Show", words: list[Word], engine: Engine, folder: Path, *, minimum: float = MINIMUM) -> Audio:
    """音声を作って`folder`に置く。途中で失敗したら、前からあるものには触れない。"""
    pcm, starts = _perform(episode, show, engine)
    seconds = len(pcm) / 2 / RATE
    if seconds < minimum:
        raise SoundError(f"第{episode.number}回は{seconds:.0f}秒で、短すぎます。{minimum:.0f}秒以上にしてください")
    name = f"{episode.number:02}"
    with TemporaryDirectory(dir=folder.parent) as work:
        mp3 = Path(work) / f"{name}.mp3"
        _encode(pcm, mp3, episode, show)
        audio = Audio(seconds=round(seconds, 3), bytes=mp3.stat().st_size, starts=starts, made_from=fingerprint(episode, show, words))
        note = Path(work) / f"{name}.json"
        note.write_text(json.dumps(asdict(audio)) + "\n")
        os.replace(mp3, folder / mp3.name)
        os.replace(note, folder / note.name)
    return audio


def _perform(episode: Episode, show: "Show", engine: Engine) -> tuple[bytes, tuple[float, ...]]:
    sound = bytearray()
    starts = []
    for index, section in enumerate(episode.sections):
        if index:
            sound += _silence(SECTION)
        starts.append(round(len(sound) / 2 / RATE, 3))
        sound += (DIVIDER if index else OPENING) + _silence(BELL)
        for turn, line in enumerate(section.lines):
            voice = show.voices[line.speaker]
            for place, sentence in enumerate(sentences(line.text)):
                if turn or place:
                    sound += _silence(SENTENCE if place else TURN)
                sound += even(engine.say(sentence, voice), voice.volume)
    return bytes(sound + _silence(SECTION) + ENDING), tuple(starts)


def _silence(seconds: float) -> bytes:
    return bytes(2 * int(seconds * RATE))


def _encode(pcm: bytes, path: Path, episode: Episode, show: "Show") -> None:
    measured = _ffmpeg(pcm, "-af", f"{NO_RUMBLE},ebur128=dualmono=true", "-f", "null", "-")
    gain = LOUDNESS - float(re.findall(r"I:\s+(-?[\d.]+) LUFS", measured)[-1])
    credit = "、".join(voice.credit for voice in show.voices.values())
    _ffmpeg(
        pcm, "-af", f"{NO_RUMBLE},volume={gain:.2f}dB,alimiter=limit=0.84:level=false",
        "-c:a", "libmp3lame", "-b:a", "96k", "-ar", str(RATE), "-ac", "1",
        "-metadata", f"title=第{episode.number}回 {episode.title}", "-metadata", f"album={show.title}", "-metadata", f"artist={show.title}",
        "-metadata", f"track={episode.number}", "-metadata", f"comment={credit}", "-id3v2_version", "3", str(path))


def _ffmpeg(pcm: bytes, *options: str) -> str:
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:", *options], input=pcm, capture_output=True)
    log = result.stderr.decode(errors="replace")
    if result.returncode:
        raise SoundError(f"MP3にできませんでした: {log[-500:]}")
    return log
