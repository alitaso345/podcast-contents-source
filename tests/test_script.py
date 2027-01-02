import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from podcast.script import Line, ScriptError, Section, Source, read_episode, read_episodes

SPEAKERS = ("解説", "聞き手")
SCRIPT = """\
# 第1回 道具の話

公開: 2026-12-29 00:01

道具の選び方。

失敗の例も。

## はじめに

解説: こんにちは。

聞き手: 何の話ですか？

## 道具

解説: 道具の話です。

## 出典

- [道具の本](https://a.example/tools)
- [別の本](https://b.example/?a=1&b=2)
"""


class ScriptTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, text, name="01-tools.md"):
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def assert_error(self, text, *parts):
        with self.assertRaises(ScriptError) as caught:
            read_episode(self.write(text), SPEAKERS)
        for part in parts:
            self.assertIn(part, str(caught.exception))

    def test_reads_title_date_summary_sections_and_sources(self):
        episode = read_episode(self.write(SCRIPT), SPEAKERS)
        self.assertEqual((episode.number, episode.title), (1, "道具の話"))
        self.assertEqual(episode.date, datetime(2026, 12, 29, 0, 1, tzinfo=timezone(timedelta(hours=9))))
        self.assertEqual(episode.summary, "道具の選び方。\n失敗の例も。")
        self.assertEqual(episode.sections, (
            Section("はじめに", (Line("解説", "こんにちは。"), Line("聞き手", "何の話ですか？"))),
            Section("道具", (Line("解説", "道具の話です。"),)),
        ))
        self.assertEqual(episode.sources, (
            Source("道具の本", "https://a.example/tools"), Source("別の本", "https://b.example/?a=1&b=2")))

    def test_paragraph_without_a_speaker_is_an_error(self):
        self.assert_error(SCRIPT.replace("聞き手: 何の話ですか？", "何の話ですか？"), "01-tools.md:13", "話し手")

    def test_unknown_speaker_is_an_error(self):
        self.assert_error(SCRIPT.replace("聞き手: 何", "司会: 何"), "01-tools.md:13", "司会")

    def test_missing_sources_is_an_error(self):
        self.assert_error(SCRIPT[:SCRIPT.index("## 出典")], "出典")

    def test_line_in_the_sources_that_is_not_a_link_is_an_error(self):
        self.assert_error(SCRIPT + "- 題名だけ\n", "01-tools.md:23", "出典")

    def test_section_without_lines_is_an_error(self):
        self.assert_error(SCRIPT.replace("解説: 道具の話です。\n", ""), "道具")

    def test_checked_day_can_differ_from_the_published_day(self):
        published = "公開: 2026-12-29 00:01"
        script = SCRIPT.replace(published, published.replace("2026-12-29", "2026-06-18") + "\n\n確認: 2026-12-29")
        self.assertEqual(read_episode(self.write(script), SPEAKERS).checked.isoformat(), "2026-12-29")
        self.assertEqual(read_episode(self.write(SCRIPT), SPEAKERS).checked.isoformat(), "2026-12-29")
        self.assert_error(script.replace("確認: 2026-12-29", "確認: きのう"), "01-tools.md:5")

    def test_broken_heading_or_date_is_an_error(self):
        self.assert_error(SCRIPT.replace("# 第1回 ", "# "), "01-tools.md:1")
        self.assert_error(SCRIPT.replace("公開: 2026-12-29", "公開: 12月29日"), "01-tools.md:3")

    def test_hidden_control_character_is_an_error(self):
        """1つ入るだけで、RSSの全体が読めなくなる。"""
        self.assert_error(SCRIPT.replace("何の話ですか？", "何の\x08話ですか？"), "01-tools.md:13", "見えない")

    def test_episodes_are_sorted_by_number(self):
        self.write(SCRIPT.replace("第1回", "第2回").replace("00:01", "00:02"), "02-b.md")
        self.write(SCRIPT, "01-a.md")
        self.assertEqual([episode.number for episode in read_episodes(self.folder, SPEAKERS)], [1, 2])

    def test_numbers_must_be_consecutive(self):
        self.write(SCRIPT, "01-a.md")
        self.write(SCRIPT.replace("第1回", "第3回").replace("00:01", "00:03"), "03-c.md")
        with self.assertRaisesRegex(ScriptError, "第2回"):
            read_episodes(self.folder, SPEAKERS)

    def test_later_episode_must_have_a_later_date(self):
        """日付が前の回より古いと、アプリで新着にならない。"""
        self.write(SCRIPT, "01-a.md")
        self.write(SCRIPT.replace("第1回", "第2回"), "02-b.md")
        with self.assertRaisesRegex(ScriptError, "02-b.md.*公開"):
            read_episodes(self.folder, SPEAKERS)


if __name__ == "__main__":
    unittest.main()
