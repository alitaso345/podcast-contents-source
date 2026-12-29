"""番組を作る。

python3 -m podcast check         原稿の書き方だけを調べ、長さの見込みを出す
python3 -m podcast pending       音声を作る必要がある回の番号を出す
python3 -m podcast audio [番号…]  足りない音声を作る (AivisSpeechを動かしておく)
python3 -m podcast feed          public/feed.xml を書く
python3 -m podcast read 番号      1文ずつ、どう読むかを出す (AivisSpeechを動かしておく)
python3 -m podcast hear 番号      音声を文字に起こし、原稿と違って聞こえる所を出す (AivisSpeechとfaster-whisper)
"""

import sys
from pathlib import Path

from podcast.feed import Show, build_feed, read_show
from podcast.hear import HearError, differences, misheard_numbers, transcribe
from podcast.script import Episode, ScriptError, read_episodes
from podcast.sound import MINIMUM, SoundError, fingerprint, make_audio, read_audio, sentences
from podcast.voice import Engine, EngineError, Word, read_words

# 1分に読む字数。長さの見込みに使う
LETTERS_PER_MINUTE = 355


class Project:
    def __init__(self, root: Path):
        self.public = root / "public"
        self.sounds = self.public / "audio"
        self.show: Show = read_show(root / "show.toml")
        self.words: list[Word] = read_words(root / "words.tsv")
        self.episodes: list[Episode] = read_episodes(root / "episodes", self.show.voices)

    def pending(self) -> list[Episode]:
        """音声がない回と、音声を作ったあとで話す内容か声が変わった回。"""
        return [episode for episode in self.episodes if not self._is_ready(episode)]

    def _is_ready(self, episode: Episode) -> bool:
        audio, mp3 = read_audio(self.sounds, episode.number), self.sounds / f"{episode.number:02}.mp3"
        return bool(audio) and mp3.exists() and mp3.stat().st_size == audio.bytes and audio.made_from == fingerprint(episode, self.show, self.words)


def check(project: Project) -> None:
    for episode in project.episodes:
        letters = sum(len(line.text) for section in episode.sections for line in section.lines)
        print(f"第{episode.number}回 {episode.title}: {letters}字、約{letters / LETTERS_PER_MINUTE:.1f}分")


def audio(project: Project, engine: Engine, numbers: list[int]) -> None:
    wanted = [episode for episode in project.pending() if not numbers or episode.number in numbers]
    if not wanted:
        return
    engine.prepare(project.show.voices.values())
    engine.learn(project.words)
    project.sounds.mkdir(parents=True, exist_ok=True)
    for episode in wanted:
        made = make_audio(episode, project.show, project.words, engine, project.sounds, minimum=MINIMUM)
        print(f"第{episode.number}回 {episode.title}: {made.seconds / 60:.1f}分", flush=True)


def feed(project: Project) -> None:
    if missing := project.pending():
        raise SoundError("音声がないか、原稿と合っていません: " + "、".join(f"第{episode.number}回" for episode in missing))
    sounds = {episode.number: read_audio(project.sounds, episode.number) for episode in project.episodes}
    (project.public / "feed.xml").write_bytes(build_feed(project.show, project.episodes, sounds))


def read(project: Project, engine: Engine, numbers: list[int]) -> None:
    engine.prepare(project.show.voices.values())
    engine.learn(project.words)
    for episode in project.episodes:
        if episode.number in numbers:
            for section in episode.sections:
                for line in section.lines:
                    for sentence in sentences(line.text):
                        print(f"{sentence}\n    {engine.reading(sentence, project.show.voices[line.speaker])}")


def hear(project: Project, engine: Engine, numbers: list[int]) -> None:
    engine.prepare(project.show.voices.values())
    engine.learn(project.words)
    old = {episode.number for episode in project.pending()}
    for episode in project.episodes:
        if episode.number not in numbers:
            continue
        if episode.number in old:
            raise SoundError(f"第{episode.number}回の音声がないか、原稿と合っていません")
        voices = project.show.voices
        lines = [line for section in episode.sections for line in section.lines]
        script = [(sentence, engine.reading(sentence, voices[line.speaker])) for line in lines for sentence in sentences(line.text)]
        # 聞こえた言葉も同じエンジンで読みに直すと、漢字とかなの違いが消える
        voice = next(iter(voices.values()))
        heard = transcribe(project.sounds / f"{episode.number:02}.mp3")
        same, found = differences(script, [(second, engine.reading(text, voice)) for second, text in heard])
        found += misheard_numbers([sentence for sentence, _ in script], heard)
        print(f"第{episode.number}回: 原稿と{same:.1%}合っています")
        for place in sorted(found, key=lambda place: place.second):
            print(f"  {int(place.second) // 60}:{int(place.second) % 60:02} 「{place.written}」が「{place.heard}」に聞こえます: {place.sentence}", flush=True)


def main(arguments: list[str], root: Path, engine: Engine) -> int:
    match arguments:
        case ["check" | "pending" | "feed"]: numbers = []
        case ["audio" | "read" | "hear", *rest] if all(number.isdecimal() for number in rest): numbers = [int(number) for number in rest]
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    try:
        project = Project(root)
        match arguments[0]:
            case "check": check(project)
            case "pending": print(*(episode.number for episode in project.pending()))
            case "audio": audio(project, engine, numbers)
            case "feed": feed(project)
            case "read": read(project, engine, numbers)
            case "hear": hear(project, engine, numbers)
    except (ScriptError, SoundError, EngineError, HearError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    here = Path.cwd()
    sys.exit(main(sys.argv[1:], here, Engine(cache=here / ".cache")))
