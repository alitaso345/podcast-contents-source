import dataclasses
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from podcast.feed import Audio, build_feed, read_show
from podcast.script import JAPAN, Episode, Line, Section, Source

ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
SHOW = read_show(Path(__file__).parent.parent / "show.toml")


def episode(number, title="道具の話", summary="道具の選び方。\n失敗の例も。"):
    return Episode(
        number=number, title=title, date=datetime(2026, 12, 29, 0, 0, tzinfo=JAPAN) + timedelta(minutes=number), summary=summary,
        sections=tuple(Section(name, (Line("解説", "こんにちは。"),)) for name in ("はじめに", "選び方", "まとめ")),
        sources=(Source("道具の本", "https://a.example/?a=1&b=2"),), path=Path(f"episodes/{number:02}-tools.md"))


AUDIO = Audio(seconds=3725.6, bytes=29_804_800, starts=(0.0, 61.2, 3723.0), made_from="x")


def channel(episodes=None, show=SHOW):
    episodes = episodes or [episode(1), episode(2)]
    return ET.fromstring(build_feed(show, episodes, {e.number: AUDIO for e in episodes})).find("channel")


class FeedTest(unittest.TestCase):
    def test_items_are_newest_first_with_stable_guid(self):
        items = channel().findall("item")
        self.assertEqual([item.findtext("guid") for item in items], ["ai-to-kumu-02", "ai-to-kumu-01"])
        self.assertEqual({item.find("guid").get("isPermaLink") for item in items}, {"false"})
        self.assertEqual(items[1].findtext("title"), "第1回 道具の話")
        self.assertEqual(items[1].findtext("pubDate"), "Tue, 29 Dec 2026 00:01:00 +0900")
        self.assertEqual(items[1].findtext(f"{ITUNES}episode"), "1")

    def test_enclosure_has_url_length_and_type(self):
        enclosure = channel().findall("item")[1].find("enclosure")
        self.assertEqual(enclosure.attrib, {"url": f"{SHOW.site}/audio/01.mp3", "length": "29804800", "type": "audio/mpeg"})

    def test_duration_is_in_whole_seconds(self):
        self.assertEqual(channel().find("item").findtext(f"{ITUNES}duration"), "3726")

    def test_chapters_start_each_line_with_a_time(self):
        """この形の行を、押すとそこから聴ける目次として見せるアプリが多い。前の節の終わりが聞こえないように、秒は切り上げる。"""
        self.assertIn("<p>0:00 はじめに<br>1:02 選び方<br>1:02:03 まとめ</p>", channel().find("item").findtext("description"))

    def test_special_characters_survive(self):
        item = channel([episode(1, title="A & B <C>", summary="x < y && \"z\"")]).find("item")
        self.assertEqual(item.findtext("title"), "第1回 A & B <C>")
        self.assertIn('<p>x &lt; y &amp;&amp; "z"</p>', item.findtext("description"))
        self.assertIn('<a href="https://a.example/?a=1&amp;b=2">道具の本</a>', item.findtext("description"))

    def test_credits_and_sources_are_in_every_description(self):
        for item in channel().findall("item"):
            text = item.findtext("description")
            for words in (*(voice.credit for voice in SHOW.voices.values()), "AI", "合成音声", "非公式", "2026年12月29日", "道具の本",
                          f'<a href="{SHOW.home}/blob/main/{"episodes/01-tools.md" if "01" in item.findtext("guid") else "episodes/02-tools.md"}">'):
                self.assertIn(words, text)

    def test_show_has_what_apps_need(self):
        show = channel()
        self.assertEqual(show.findtext("title"), SHOW.title)
        self.assertEqual(show.findtext("language"), "ja")
        self.assertEqual(show.find(f"{ITUNES}image").get("href"), f"{SHOW.site}/cover.jpg")
        self.assertEqual(show.findtext(f"{ITUNES}type"), "serial")
        self.assertEqual(show.find(f"{ITUNES}category").get("text"), "Technology")
        self.assertEqual(show.find("{http://www.w3.org/2005/Atom}link").get("href"), f"{SHOW.site}/feed.xml")

    def test_directory_listing_is_blocked(self):
        self.assertEqual(channel().findtext(f"{ITUNES}block"), "Yes")

    def test_no_email_address(self):
        self.assertNotRegex(build_feed(SHOW, [episode(1)], {1: AUDIO}).decode(), r"\w@\w")

    def test_same_input_gives_the_same_bytes(self):
        """変わっていないRSSを、変わったように見せない。"""
        self.assertEqual(build_feed(SHOW, [episode(1)], {1: AUDIO}), build_feed(SHOW, [episode(1)], {1: AUDIO}))

    def test_slash_at_the_end_of_the_site_is_ignored(self):
        show = dataclasses.replace(SHOW, site="https://a.example/x/")
        self.assertEqual(channel(show=show).find("item/enclosure").get("url"), "https://a.example/x/audio/02.mp3")


if __name__ == "__main__":
    unittest.main()
