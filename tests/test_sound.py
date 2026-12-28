import dataclasses
import json
import math
import struct
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from podcast.feed import read_show
from podcast.script import JAPAN, Episode, Line, Section, Source
from podcast.sound import RATE, SoundError, fingerprint, make_audio, read_audio, sentences
from podcast.voice import Engine, EngineError, Voice, Word, read_words

SHOW = read_show(Path(__file__).parent.parent / "show.toml")
EPISODE = Episode(
    number=3, title="道具の話", date=datetime(2026, 12, 29, tzinfo=JAPAN), summary="道具の選び方。",
    sections=(
        Section("はじめに", (Line("解説", "こんにちは。CLAUDE.mdの話です。"), Line("聞き手", "はい。"))),
        Section("道具", (Line("解説", "道具です。"),)),
    ),
    sources=(Source("本", "https://a.example/"),), path=Path("03-tools.md"))
WORDS = [Word("CLAUDE.md", "クロードエムディー", 7), Word("MCP", "エムシーピー", 5)]


class Tone:
    """声のかわりに、1文につき決まった長さの音を返す。"""
    def __init__(self, seconds=1.0, fails_at=None):
        self.seconds, self.fails_at, self.said = seconds, fails_at, []

    def say(self, text: str, voice: Voice) -> bytes:
        self.said.append((text, voice.name))
        if len(self.said) == self.fails_at:
            raise EngineError("止まった")
        count = int(self.seconds * RATE)
        return struct.pack(f"<{count}h", *(int(8000 * math.sin(i * 440 * 2 * math.pi / RATE)) for i in range(count)))


def frames(mp3: bytes) -> list[bytes]:
    """MP3のコマの見出し。64kbps、24kHzなら、1コマはちょうど192バイト。"""
    size = 0
    if mp3.startswith(b"ID3"):
        for byte in mp3[6:10]:
            size = size << 7 | byte
        size += 10
    return [mp3[place:place + 3] for place in range(size, len(mp3) - 191, 192)]


class SentencesTest(unittest.TestCase):
    def test_text_is_cut_after_each_ending(self):
        self.assertEqual(sentences("え、本当ですか？　それは困る！そうです。"), ["え、本当ですか？", "それは困る！", "そうです。"])

    def test_sentences_keep_brackets_together(self):
        self.assertEqual(sentences("彼は「無理だ。帰る」と言った。次へ。"), ["彼は「無理だ。帰る」と言った。", "次へ。"])

    def test_text_without_an_ending_is_one_sentence(self):
        self.assertEqual(sentences("つまり、道具"), ["つまり、道具"])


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
        voices = SHOW.voices | {"解説": dataclasses.replace(SHOW.voices["解説"], speed=1.1)}
        self.assertNotEqual(fingerprint(EPISODE, dataclasses.replace(SHOW, voices=voices), WORDS), self.before)


class MakeAudioTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def make(self, engine, minimum=0.0):
        return make_audio(EPISODE, SHOW, WORDS, engine, self.folder, minimum=minimum)

    def test_each_speaker_uses_their_voice_one_sentence_at_a_time(self):
        engine = Tone()
        self.make(engine)
        self.assertEqual(engine.said, [
            ("こんにちは。", "青山龍星"), ("CLAUDE.mdの話です。", "青山龍星"), ("はい。", "四国めたん"), ("道具です。", "青山龍星")])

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
        self.assertEqual({(head[0], head[1], head[2] & 0xFC) for head in heads}, {(0xFF, 0xF3, 0x84)})
        self.assertNotIn(b"Xing", mp3[:4096])
        self.assertAlmostEqual(len(heads) * 576 / RATE, audio.seconds, delta=0.15)

    def test_credit_is_written_in_the_file(self):
        self.make(Tone())
        head = (self.folder / "03.mp3").read_bytes()[:4096]
        self.assertTrue("VOICEVOX:青山龍星".encode("utf-16-le") in head)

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


@unittest.skipUnless(Engine().is_running(), "VOICEVOXが動いていない")
class EngineTest(unittest.TestCase):
    VOICE = SHOW.voices["解説"]

    def test_learned_word_is_read_as_taught(self):
        engine = Engine()
        engine.learn([Word("組立式テスト語", "クミタテシキテストゴ", 0)])
        self.assertIn("クミタテ", engine.reading("組立式テスト語です。", self.VOICE))
        engine.learn([Word("組立式テスト語", "ベツノヨミカタ", 0)])
        self.assertIn("ベツノヨミカタ", engine.reading("組立式テスト語です。", self.VOICE))

    def test_word_the_engine_refuses_is_named(self):
        with self.assertRaisesRegex(EngineError, "だめな語"):
            Engine().learn([Word("だめな語", "ダメ", 9)])

    def test_faster_voice_is_shorter(self):
        slow = Engine().say("こんにちは。", self.VOICE)
        fast = Engine().say("こんにちは。", dataclasses.replace(self.VOICE, speed=1.5))
        self.assertLess(len(fast), len(slow))


if __name__ == "__main__":
    unittest.main()
