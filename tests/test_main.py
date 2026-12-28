import contextlib
import io
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from podcast.__main__ import main
from tests.test_sound import Tone

ROOT = Path(__file__).parent.parent
SCRIPT = """# 第{0}回 道具の話

公開: 2026-12-29 00:0{0}

道具の選び方。

## はじめに

解説: 第{0}回です。{1}

## 出典

- [本](https://a.example/)
"""


class Studio(Tone):
    """声のかわりに、音を返すエンジン。"""
    def prepare(self, voices): self.voices = list(voices)
    def learn(self, words): self.words = list(words)
    def reading(self, text, voice): return "ヨミ"


class MainTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "episodes").mkdir()
        shutil.copy(ROOT / "show.toml", self.root)
        (self.root / "words.tsv").write_text("CLAUDE.md\tクロードエムディー\t7\n", encoding="utf-8")
        self.write(1, "一つめ。")
        self.write(2, "二つめ。")
        self.engine = Studio()

    def write(self, number, words):
        (self.root / f"episodes/{number:02}-tools.md").write_text(SCRIPT.format(number, words), encoding="utf-8")

    def run_command(self, *arguments):
        """- Returns: 終わりの番号と、画面に出た文字。"""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch("podcast.__main__.MINIMUM", 0):
            code = main(list(arguments), self.root, self.engine)
        return code, out.getvalue()

    def test_pending_lists_only_changed_episodes(self):
        self.assertEqual(self.run_command("pending"), (0, "1 2\n"))
        self.assertEqual(self.run_command("audio")[0], 0)
        self.assertEqual(self.run_command("pending"), (0, "\n"))
        self.write(2, "二つめを直した。")
        self.assertEqual(self.run_command("pending"), (0, "2\n"))

    def test_audio_is_made_only_where_needed(self):
        self.run_command("audio")
        self.engine.said.clear()
        self.write(1, "一つめを直した。")
        self.run_command("audio")
        self.assertEqual([text for text, _ in self.engine.said], ["第1回です。", "一つめを直した。"])

    def test_audio_can_be_made_for_one_episode(self):
        self.run_command("audio", "2")
        self.assertEqual(self.run_command("pending"), (0, "1\n"))

    def test_engine_is_ready_before_the_first_word(self):
        self.run_command("audio")
        self.assertEqual(len(self.engine.voices), 2)
        self.assertEqual([word.surface for word in self.engine.words], ["CLAUDE.md"])

    def test_missing_mp3_is_pending(self):
        self.run_command("audio")
        (self.root / "public/audio/01.mp3").unlink()
        self.assertEqual(self.run_command("pending"), (0, "1\n"))

    def test_feed_is_written(self):
        self.run_command("audio")
        self.assertEqual(self.run_command("feed")[0], 0)
        self.assertIn("第2回 道具の話", (self.root / "public/feed.xml").read_text(encoding="utf-8"))

    def test_feed_refuses_when_audio_is_missing(self):
        """原稿と音声が食い違ったまま、配信しない。"""
        self.run_command("audio")
        self.write(2, "二つめを直した。")
        code, words = self.run_command("feed")
        self.assertEqual(code, 1)
        self.assertIn("第2回", words)
        self.assertFalse((self.root / "public/feed.xml").exists())

    def test_check_shows_each_episode(self):
        code, words = self.run_command("check")
        self.assertEqual(code, 0)
        self.assertRegex(words, r"第1回 道具の話.*字")

    def test_mistake_in_a_script_is_shown_without_a_trace(self):
        self.write(2, "\n\n話し手のない段落。")
        code, words = self.run_command("check")
        self.assertEqual(code, 1)
        self.assertIn("02-tools.md:11", words)
        self.assertNotIn("Traceback", words)

    def test_read_shows_how_each_sentence_is_read(self):
        code, words = self.run_command("read", "1")
        self.assertEqual(code, 0)
        self.assertIn("一つめ。\n    ヨミ", words)

    def test_unknown_command_shows_the_usage(self):
        code, words = self.run_command("nani")
        self.assertEqual(code, 2)
        self.assertIn("pending", words)


if __name__ == "__main__":
    unittest.main()
