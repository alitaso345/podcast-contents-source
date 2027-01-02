"""原稿 (episodes/*.md) を読む。"""

import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date as Day, datetime, timedelta, timezone
from pathlib import Path

JAPAN = timezone(timedelta(hours=9))


class ScriptError(Exception):
    """原稿の間違い。"""


@dataclass(frozen=True)
class Line:
    speaker: str
    text: str


@dataclass(frozen=True)
class Section:
    title: str
    lines: tuple[Line, ...]


@dataclass(frozen=True)
class Source:
    title: str
    url: str


@dataclass(frozen=True)
class Episode:
    number: int
    title: str
    date: datetime
    summary: str
    sections: tuple[Section, ...]
    sources: tuple[Source, ...]
    path: Path
    # 出典で確かめた日。公開の日をずらしても、概要に本当の日を出すため
    checked: Day | None = None


def read_episodes(folder: Path, speakers: Collection[str]) -> list[Episode]:
    """全部の回を、番号の順に返す。"""
    episodes = sorted((read_episode(path, speakers) for path in folder.glob("*.md")), key=lambda episode: episode.number)
    for number, episode in enumerate(episodes, 1):
        if episode.number != number:
            raise ScriptError(f"第{number}回がありません (次にあるのは{episode.path.name})")
    for before, after in zip(episodes, episodes[1:]):
        if after.date <= before.date:
            raise ScriptError(f"{after.path.name}: 公開の日時を、第{before.number}回より後にしてください。古いと、アプリで新着になりません")
    return episodes


def read_episode(path: Path, speakers: Collection[str]) -> Episode:
    script = path.read_text(encoding="utf-8")

    def error(number: int, message: str) -> ScriptError:
        return ScriptError(f"{path.name}:{number}: {message}")

    # XMLに書けない文字。1つ入るだけで、RSSの全体が読めなくなる
    if hidden := re.search(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", script):
        raise error(script.count("\n", 0, hidden.start()) + 1, "見えない制御文字が入っています。消してください")
    paragraphs = [(number, text.strip()) for number, text in enumerate(script.splitlines(), 1) if text.strip()]
    if len(paragraphs) < 2:
        raise error(1, "題名と公開の日時がありません")
    (title_at, title_line), (date_at, date_line), *rest = paragraphs
    title = re.fullmatch(r"# 第(\d+)回 (.+)", title_line)
    if not title:
        raise error(title_at, "最初の行は「# 第1回 題名」の形にしてください")
    try:
        date = datetime.strptime(date_line, "公開: %Y-%m-%d %H:%M").replace(tzinfo=JAPAN)
    except ValueError:
        raise error(date_at, "「公開: 2026-12-29 00:01」の形にしてください") from None
    checked = date.date()
    if rest and rest[0][1].startswith("確認: "):
        checked_at, checked_line = rest.pop(0)
        try:
            checked = datetime.strptime(checked_line, "確認: %Y-%m-%d").date()
        except ValueError:
            raise error(checked_at, "「確認: 2026-12-29」の形にしてください") from None

    summary: list[str] = []
    sections: list[tuple[int, str, list[Line]]] = []
    sources: list[Source] = []
    for number, text in rest:
        if text.startswith("## "):
            sections.append((number, text[3:].strip(), []))
        elif not sections:
            summary.append(text)
        elif sections[-1][1] == "出典":
            link = re.fullmatch(r"- \[(.+)\]\((https?://\S+)\)", text)
            if not link:
                raise error(number, "出典は「- [題名](URL)」の形にしてください")
            sources.append(Source(*link.groups()))
        else:
            speaker, colon, words = text.partition(": ")
            if not colon:
                raise error(number, f"話し手が書かれていません。「{'」「'.join(speakers)}」のどれかで始めてください")
            if speaker not in speakers:
                raise error(number, f"知らない話し手です: {speaker}")
            sections[-1][2].append(Line(speaker, words.strip()))

    if not sources:
        raise ScriptError(f"{path.name}: 最後に「## 出典」とリンクを書いてください")
    spoken = [section for section in sections if section[1] != "出典"]
    for number, name, lines in spoken:
        if not lines:
            raise error(number, f"「{name}」に、話すことがありません")
    return Episode(
        number=int(title[1]), title=title[2], date=date, summary="\n".join(summary),
        sections=tuple(Section(name, tuple(lines)) for _, name, lines in spoken), sources=tuple(sources), path=path, checked=checked)
