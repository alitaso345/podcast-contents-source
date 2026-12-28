"""RSSを書く。"""

import tomllib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from email.utils import format_datetime
from html import escape
from pathlib import Path

from podcast.script import Episode

NAMESPACES = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd", "atom": "http://www.w3.org/2005/Atom"}
for prefix, address in NAMESPACES.items():
    ET.register_namespace(prefix, address)


@dataclass(frozen=True)
class Voice:
    name: str
    style: int
    speed: float
    volume: float


@dataclass(frozen=True)
class Show:
    """`show.toml`に書いた、番組全体の決まり。"""
    title: str
    description: str
    language: str
    category: str
    id: str
    home: str
    site: str
    voices: dict[str, Voice]


@dataclass(frozen=True)
class Audio:
    """できあがった1回分の音声。`chapters`は、節の始まる秒と題名。`made_from`は、何から作ったかの印。"""
    seconds: float
    bytes: int
    chapters: tuple[tuple[float, str], ...]
    made_from: str


def read_show(path: Path) -> Show:
    fields = tomllib.loads(path.read_text(encoding="utf-8"))
    voices = {speaker: Voice(**voice) for speaker, voice in fields.pop("voices").items()}
    return Show(**fields, voices=voices)


def build_feed(show: Show, episodes: list[Episode], audio: dict[int, Audio]) -> bytes:
    site = show.site.rstrip("/")
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    def add(parent: ET.Element, name: str, text: str | None = None, /, **attributes: str) -> ET.Element:
        prefix, colon, local = name.partition(":")
        element = ET.SubElement(parent, f"{{{NAMESPACES[prefix]}}}{local}" if colon else name, attributes)
        element.text = text
        return element

    add(channel, "title", show.title)
    add(channel, "link", show.home)
    add(channel, "atom:link", rel="self", type="application/rss+xml", href=f"{site}/feed.xml")
    add(channel, "description", _paragraphs(show.description))
    add(channel, "language", show.language)
    add(channel, "itunes:author", show.title)
    add(channel, "itunes:image", href=f"{site}/cover.jpg")
    add(channel, "itunes:category", text=show.category)
    add(channel, "itunes:explicit", "false")
    # 第1回から順に聴く番組
    add(channel, "itunes:type", "serial")
    # Apple Podcastsなどの検索に載せない
    add(channel, "itunes:block", "Yes")

    for episode in sorted(episodes, key=lambda episode: episode.number, reverse=True):
        sound = audio[episode.number]
        item = add(channel, "item")
        add(item, "title", f"第{episode.number}回 {episode.title}")
        add(item, "guid", f"{show.id}-{episode.number:02}", isPermaLink="false")
        add(item, "link", _script(show, episode))
        add(item, "pubDate", format_datetime(episode.date))
        add(item, "description", _description(show, episode, sound))
        add(item, "enclosure", url=f"{site}/audio/{episode.number:02}.mp3", length=str(sound.bytes), type="audio/mpeg")
        add(item, "itunes:duration", str(round(sound.seconds)))
        add(item, "itunes:episode", str(episode.number))
        add(item, "itunes:explicit", "false")
    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True) + b"\n"


def _description(show: Show, episode: Episode, audio: Audio) -> str:
    chapters = "<br>".join(f"{_clock(start)} {escape(title, quote=False)}" for start, title in audio.chapters)
    sources = "<br>".join(_link(source.url, source.title) for source in episode.sources)
    voices = "、".join(f"VOICEVOX:{voice.name}" for voice in show.voices.values())
    date = f"{episode.date.year}年{episode.date.month}月{episode.date.day}日"
    return "".join([
        _paragraphs(episode.summary),
        f"<p>{chapters}</p>",
        f"<p>出典<br>{sources}</p>",
        f"<p>{_link(_script(show, episode), '原稿を読む')}</p>",
        f"<p>原稿はAIが書き、合成音声が読み上げている、非公式の学習番組です。内容は{date}に出典で確かめたものです。<br>声: {voices}</p>",
    ])


def _script(show: Show, episode: Episode) -> str:
    return f"{show.home}/blob/main/episodes/{episode.path.name}"


def _paragraphs(text: str) -> str:
    return "".join(f"<p>{escape(line, quote=False)}</p>" for line in text.split("\n") if line)


def _link(url: str, title: str) -> str:
    return f'<a href="{escape(url)}">{escape(title, quote=False)}</a>'


def _clock(seconds: float) -> str:
    minutes, second = divmod(int(seconds), 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02}:{second:02}" if hours else f"{minute}:{second:02}"
