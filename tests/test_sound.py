import cmath
import dataclasses
import io
import json
import math
import re
import resource
import subprocess
import threading
import unittest
import wave
from array import array
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from operator import add
from pathlib import Path
from tempfile import TemporaryDirectory

from podcast.feed import read_show
from podcast.script import JAPAN, Episode, Line, Section, Source
from podcast.sound import LEVEL, RATE, SoundError, even, fingerprint, make_audio, read_audio, sentences
from podcast.voice import Engine, EngineError, Voice, Word, read_words

SHOW = read_show(Path(__file__).parent.parent / "show.toml")
EXPLAINER, LISTENER = SHOW.voices["解説"], SHOW.voices["聞き手"]
EPISODE = Episode(
    number=3, title="道具の話", date=datetime(2026, 12, 29, tzinfo=JAPAN), summary="道具の選び方。",
    sections=(
        Section("はじめに", (Line("解説", "こんにちは。CLAUDE.mdの話です。"), Line("聞き手", "はい。"))),
        Section("道具", (Line("解説", "道具です。"),)),
    ),
    sources=(Source("本", "https://a.example/"),), path=Path("03-tools.md"))
WORDS = [Word("CLAUDE.md", "クロードエムディー", 7), Word("MCP", "エムシーピー", 5)]


def tone(seconds: float, level: float, pitch: float = 440) -> bytes:
    """- Parameter level: 山の高さ (0〜1)"""
    return array("h", (int(32767 * level * math.sin(i * pitch * 2 * math.pi / RATE)) for i in range(int(seconds * RATE)))).tobytes()


class Tone:
    """声のかわりに、1文につき決まった長さの音を返す。大きさは、1文ごとに変わる。`hum`は、声の下に混ざる低い雑音の大きさ。"""
    def __init__(self, seconds=1.0, fails_at=None, hum=0.0):
        self.seconds, self.fails_at, self.hum, self.said = seconds, fails_at, hum, []

    def say(self, text: str, voice: Voice) -> bytes:
        self.said.append((text, voice))
        if len(self.said) == self.fails_at:
            raise EngineError("止まった")
        spoken, hum = (array("h", tone(self.seconds, *sound)) for sound in ((0.1 + 0.2 * (len(self.said) % 2), 440), (self.hum, 25)))
        return array("h", map(add, spoken, hum)).tobytes()


def strength(pcm: bytes, pitch: float) -> float:
    """その高さの音が、どれだけ入っているか。"""
    turn = 2 * math.pi * pitch / RATE
    return abs(sum(value * cmath.exp(-1j * turn * i) for i, value in enumerate(array("h", pcm))))


def frames(mp3: bytes) -> list[bytes]:
    """MP3のコマの見出し。96kbps、44.1kHzの1コマは313バイトで、印のあるコマだけ1バイト長い。"""
    place = 0
    if mp3.startswith(b"ID3"):
        for byte in mp3[6:10]:
            place = place << 7 | byte
        place += 10
    heads = []
    while place + 4 <= len(mp3):
        heads.append(mp3[place:place + 3])
        place += 313 + (mp3[place + 2] >> 1 & 1)
    return heads


class SentencesTest(unittest.TestCase):
    def test_text_is_cut_after_each_ending(self):
        self.assertEqual(sentences("え、本当ですか？　それは困る！そうです。"), ["え、本当ですか？", "それは困る！", "そうです。"])

    def test_sentences_keep_brackets_together(self):
        self.assertEqual(sentences("彼は「無理だ。帰る」と言った。次へ。"), ["彼は「無理だ。帰る」と言った。", "次へ。"])

    def test_text_without_an_ending_is_one_sentence(self):
        self.assertEqual(sentences("つまり、道具"), ["つまり、道具"])


def loudness(pcm: bytes) -> float:
    values = array("h", pcm)
    return math.sqrt(sum(value * value for value in values) / len(values)) / 32768


class EvenTest(unittest.TestCase):
    """エンジンは、どの文も一番大きい所をそろえて返す。そのままだと、「え？」のような短い返事ほど大きく聞こえる。"""

    def test_loud_and_quiet_sentences_become_the_same(self):
        for level in (0.1, 0.3, 1.0):
            self.assertAlmostEqual(loudness(even(tone(0.5, level), 1.0)), LEVEL, delta=0.002)

    def test_pauses_inside_a_sentence_do_not_make_it_louder(self):
        spoken = tone(0.5, 0.5)
        paused = even(spoken + bytes(len(spoken)) + spoken, 1.0)
        self.assertAlmostEqual(loudness(paused[:len(spoken)]), LEVEL, delta=0.002)

    def test_volume_changes_one_voice(self):
        self.assertAlmostEqual(loudness(even(tone(0.5, 0.5), 0.5)), LEVEL / 2, delta=0.002)

    def test_peaks_are_never_cut(self):
        click = tone(0.02, 1.0) + tone(1.0, 0.02)
        self.assertLessEqual(max(map(abs, array("h", even(click, 1.0)))), 32767)

    def test_silence_stays_silent(self):
        self.assertEqual(even(bytes(RATE), 1.0), bytes(RATE))


class FingerprintTest(unittest.TestCase):
    def setUp(self):
        self.before = fingerprint(EPISODE, SHOW, WORDS)

    def test_what_is_not_spoken_does_not_change_it(self):
        renamed = tuple(dataclasses.replace(section, title="別の題名") for section in EPISODE.sections)
        after = dataclasses.replace(EPISODE, title="別", summary="別", sources=(), sections=renamed)
        self.assertEqual(fingerprint(after, SHOW, WORDS), self.before)

    def test_spoken_words_change_it(self):
        lines = (Line("解説", "道具でした。"),)
        after = dataclasses.replace(EPISODE, sections=(EPISODE.sections[0], Section("道具", lines)))
        self.assertNotEqual(fingerprint(after, SHOW, WORDS), self.before)

    def test_only_readings_used_in_the_episode_change_it(self):
        self.assertEqual(fingerprint(EPISODE, SHOW, [WORDS[0], Word("MCP", "エムシーピー", 1)]), self.before)
        self.assertNotEqual(fingerprint(EPISODE, SHOW, [Word("CLAUDE.md", "クロードエムディー", 1), WORDS[1]]), self.before)

    def test_voice_changes_it(self):
        voices = SHOW.voices | {"解説": dataclasses.replace(EXPLAINER, speed=EXPLAINER.speed + 0.1)}
        self.assertNotEqual(fingerprint(EPISODE, dataclasses.replace(SHOW, voices=voices), WORDS), self.before)

    def test_voice_that_does_not_speak_does_not_change_it(self):
        """新しい声を足しても、前の回は作り直さない。"""
        self.assertEqual(fingerprint(EPISODE, dataclasses.replace(SHOW, voices=SHOW.voices | {"司会": EXPLAINER}), WORDS), self.before)


class MakeAudioTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def make(self, engine, minimum=0.0):
        return make_audio(EPISODE, SHOW, WORDS, engine, self.folder, minimum=minimum)

    def listen(self, start, seconds):
        """できたMP3の、その場所の音。"""
        decode = ["ffmpeg", "-v", "error", "-i", str(self.folder / "03.mp3"), "-ss", str(start), "-t", str(seconds), "-f", "s16le", "pipe:"]
        return subprocess.run(decode, capture_output=True, check=True).stdout

    def test_each_speaker_uses_their_voice_one_sentence_at_a_time(self):
        engine = Tone()
        self.make(engine)
        self.assertEqual(engine.said, [
            ("こんにちは。", EXPLAINER), ("CLAUDE.mdの話です。", EXPLAINER), ("はい。", LISTENER), ("道具です。", EXPLAINER)])

    def test_result_is_saved_and_read_back(self):
        audio = self.make(Tone())
        self.assertEqual(read_audio(self.folder, 3), audio)
        self.assertEqual(audio.bytes, (self.folder / "03.mp3").stat().st_size)
        self.assertEqual(audio.made_from, fingerprint(EPISODE, SHOW, WORDS))
        self.assertIsNone(read_audio(self.folder, 4))

    def test_starts_match_where_sections_begin(self):
        """1文を長くした分だけ、次の節の始まりがうしろへずれる。"""
        short, long = self.make(Tone(1.0)), self.make(Tone(3.0))
        self.assertEqual(short.starts[0], 0.0)
        self.assertEqual(len(short.starts), 2)
        self.assertAlmostEqual(long.starts[1] - short.starts[1], 3 * 2.0, places=2)
        self.assertAlmostEqual(long.seconds - short.seconds, 4 * 2.0, places=2)

    def test_mp3_has_a_constant_bit_rate(self):
        """細かさが途中で変わると、秒数から場所を求められず、字幕を作るアプリが困る。"""
        audio = self.make(Tone())
        mp3 = (self.folder / "03.mp3").read_bytes()
        heads = frames(mp3)
        self.assertEqual({(head[0], head[1], head[2] & 0xFC) for head in heads}, {(0xFF, 0xFB, 0x70)})
        self.assertNotIn(b"Xing", mp3[:4096])
        self.assertAlmostEqual(len(heads) * 1152 / RATE, audio.seconds, delta=0.15)

    def test_low_rumble_is_removed(self):
        """声のモデルによっては、間のところに「ゴー」という低い音が残る。"""
        self.make(Tone(hum=0.25))
        pcm = self.listen(2.6, 0.8)
        self.assertLess(strength(pcm, 25), strength(pcm, 440) / 5)

    def test_sentences_are_equally_loud_in_the_file(self):
        self.make(Tone())
        first, second = (loudness(self.listen(start, 0.8)) for start in (2.6, 3.8))
        self.assertAlmostEqual(first / second, 1, delta=0.05)

    def test_credit_is_written_in_the_file(self):
        self.make(Tone())
        head = (self.folder / "03.mp3").read_bytes()[:4096]
        self.assertTrue(EXPLAINER.credit.encode("utf-16-le") in head)

    def test_engine_failure_leaves_no_files(self):
        with self.assertRaises(EngineError):
            self.make(Tone(fails_at=3))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_failure_keeps_the_audio_made_before(self):
        before = self.make(Tone())
        with self.assertRaises(EngineError):
            self.make(Tone(fails_at=3))
        self.assertEqual(read_audio(self.folder, 3), before)

    def test_short_episode_is_an_error(self):
        with self.assertRaisesRegex(SoundError, "第3回.*短"):
            self.make(Tone(), minimum=300)
        self.assertEqual(list(self.folder.iterdir()), [])


class WordsTest(unittest.TestCase):
    def test_reads_words_and_skips_notes(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "words.tsv"
            path.write_text("# 表記\t読み\tアクセント\n\nCLAUDE.md\tクロードエムディー\t7\n", encoding="utf-8")
            self.assertEqual(read_words(path), WORDS[:1])

    def test_broken_line_is_an_error_with_its_number(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "words.tsv"
            path.write_text("CLAUDE.md\tクロードエムディー\n", encoding="utf-8")
            with self.assertRaisesRegex(EngineError, "words.tsv:1"):
                read_words(path)


SPOKEN = tone(0.1, 0.5)


class SmallEngine(BaseHTTPRequestHandler):
    """音声エンジンのかわり。声は1つだけ持っていて、`gives`にある声なら足せる。"""

    def do_GET(self):
        self.answer([{"styles": [{"id": style} for style in self.server.styles]}] if self.path.startswith("/speakers") else {})

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"] or 0)).decode()
        if self.path.startswith("/audio_query"):
            def phrase(moras, accent, pause=None):
                return {"moras": [{"text": mora} for mora in moras], "accent": accent, "pause_mora": pause}
            self.answer({"accent_phrases": [phrase(["ア", "メ"], 1, {"text": "、"}), phrase(["ア", "メ", "ガ"], 3)], "kana": "雨、飴が"})
        elif self.path.startswith("/synthesis"):
            with wave.open(file := io.BytesIO(), "wb") as sound:
                sound.setnchannels(1), sound.setsampwidth(2), sound.setframerate(RATE)
                sound.writeframes(SPOKEN)
            self.answer(file.getvalue())
        else:
            self.server.asked.append(next((model for model in ("voice-a", "voice-b") if f"/{model}/" in body), body))
            self.server.styles += self.server.gives.get(self.server.asked[-1], [])
            self.answer(None)

    def answer(self, value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(value if isinstance(value, bytes) else json.dumps(value).encode())

    def log_message(self, *_):
        pass


class SmallEngineTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), SmallEngine)
        self.server.styles, self.server.gives, self.server.asked = [1], {"voice-b": [2]}, []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.engine = Engine(f"http://127.0.0.1:{self.server.server_port}")

    def test_only_missing_voices_are_fetched(self):
        voices = [dataclasses.replace(EXPLAINER, model="voice-a", style=1), dataclasses.replace(LISTENER, model="voice-b", style=2)]
        self.engine.prepare(voices)
        self.engine.prepare(voices)
        self.assertEqual(self.server.asked, ["voice-b"])

    def test_voice_that_never_arrives_is_an_error(self):
        with self.assertRaisesRegex(EngineError, re.escape(LISTENER.credit)):
            self.engine.prepare([dataclasses.replace(LISTENER, model="voice-a", style=9)])

    def test_sentence_that_could_not_be_saved_whole_is_not_used(self):
        """ディスクがいっぱいになったときなど。切れた文を、次に使ってはいけない。"""
        with TemporaryDirectory() as folder:
            engine = Engine(f"http://127.0.0.1:{self.server.server_port}", cache=Path(folder))
            soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
            resource.setrlimit(resource.RLIMIT_FSIZE, (1000, hard))
            try:
                with self.assertRaises(OSError):
                    engine.say("雨、飴が", EXPLAINER)
            finally:
                resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
            self.assertEqual(len(engine.say("雨、飴が", EXPLAINER)), len(SPOKEN))

    def test_reading_marks_where_the_pitch_falls(self):
        self.assertEqual(self.engine.reading("雨、飴が", EXPLAINER), "ア'メ、アメガ'")


@unittest.skipUnless(Engine().is_running(), "音声エンジンが動いていない")
class EngineTest(unittest.TestCase):
    def test_learned_word_is_read_as_taught(self):
        engine = Engine()
        for surface in ("組立式テスト語", "Zqx.md"):
            engine.learn([Word(surface, "クミタテシキ", 0)])
            self.assertIn("クミタテシキ", engine.reading(f"これは{surface}です。", EXPLAINER))
            engine.learn([Word(surface, "ベツノヨミカタ", 0)])
            self.assertIn("ベツノヨミカタ", engine.reading(f"これは{surface}です。", EXPLAINER))

    def test_word_the_engine_refuses_is_named(self):
        with self.assertRaisesRegex(EngineError, "だめな語"):
            Engine().learn([Word("だめな語", "ダメ", 9)])

    def test_faster_voice_is_shorter(self):
        slow = Engine().say("こんにちは。", EXPLAINER)
        fast = Engine().say("こんにちは。", dataclasses.replace(EXPLAINER, speed=1.5))
        self.assertLess(len(fast), len(slow))


if __name__ == "__main__":
    unittest.main()
