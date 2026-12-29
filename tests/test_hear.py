import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from podcast import hear
from podcast.hear import Difference, HearError, differences, misheard_numbers, samples, transcribe


class DifferencesTest(unittest.TestCase):
    def test_same_sounds_in_other_pieces_are_not_different(self):
        script = [("この方がいい。", "コノホ'オガ/イ'イ"), ("では、次です。", "デ'ワ、ツギ'デス")]
        heard = [(0.0, "コノホオガ'/イ'イデワ"), (1.2, "ツギ'デス")]
        self.assertEqual(differences(script, heard), (1.0, []))

    def test_word_heard_as_another_word(self):
        script = [("始めます。", "ハジメマ'ス"), ("AIの話です。", "エエア'イノ/ハナシ'デス")]
        heard = [(0.0, "ハジメマ'ス"), (2.5, "レンアイノ/ハナシ'デス")]
        same, found = differences(script, heard)
        self.assertEqual(found, [Difference(2.5, "AIの話です。", "エエ", "レン")])
        self.assertAlmostEqual(same, 13 / 15)

    def test_one_wrong_sound_is_a_slip_of_the_ear(self):
        same, found = differences([("一件も戻らない。", "イッケンモ")], [(0.0, "イチケンモ")])
        self.assertEqual(found, [])
        self.assertLess(same, 1)

    def test_wrong_sounds_in_one_word_are_reported_together(self):
        script = [("道具で探す。", "ドウグ'デ/サガス")]
        self.assertEqual(differences(script, [(3.0, "ロウムデ/サガス")])[1], [Difference(3.0, "道具で探す。", "ドウグ", "ロウム")])

    def test_missing_and_extra_words(self):
        script = [("一つめ。", "ヒトツメ'"), ("二つめ。", "フタツメ'")]
        self.assertEqual(differences(script, [(0.0, "ヒトツメ")])[1], [Difference(0.0, "二つめ。", "フタツメ", "")])
        extra = [(0.0, "ヒトツメ"), (1.0, "フタツメ"), (9.0, "ゴシチョオ")]
        self.assertEqual(differences(script, extra)[1], [Difference(9.0, "二つめ。", "", "ゴシチョオ")])

    def test_nothing_heard(self):
        self.assertEqual(differences([("一つめ。", "ヒトツメ'")], []), (0.0, [Difference(0.0, "一つめ。", "ヒトツメ", "")]))


class MisheardNumbersTest(unittest.TestCase):
    def test_number_with_another_unit(self):
        script = ["次の話です。", "別の人たちは、900行の変更に、返事をしました。"]
        heard = [(0.0, "次の話です"), (7.5, "別の人たちは900秒の変更に返事をしました")]
        self.assertEqual(misheard_numbers(script, heard), [Difference(7.5, script[1], "900行", "900秒")])

    def test_another_number(self):
        script = ["割合は、およそ75パーセントです。"]
        self.assertEqual(misheard_numbers(script, [(3.0, "割合はおよそ70%です。")]), [Difference(3.0, script[0], "75パーセント", "70パーセント")])

    def test_number_heard_as_a_word(self):
        script = ["AIで、10の言葉に訳せる。"]
        self.assertEqual(misheard_numbers(script, [(0.0, "AIで銃の言葉に訳せる")]), [Difference(0.0, script[0], "10の", "銃の")])

    def test_same_number_written_another_way(self):
        script = ["一つめは、98パーセント。", "1,000のエージェントに、二、三回たずねて、2.5倍。"]
        heard = [(0.0, "1つめは98%"), (2.0, "1000のエージェントに2,3回尋ねて2.5倍")]
        self.assertEqual(misheard_numbers(script, heard), [])

    def test_number_written_in_kanji(self):
        script = ["条件は、三つあります。"]
        self.assertEqual(misheard_numbers(script, [(0.0, "条件は3つあります")]), [])
        self.assertEqual(misheard_numbers(script, [(0.0, "条件は四つあります")]), [Difference(0.0, script[0], "3つ", "4つ")])

    def test_nothing_heard(self):
        self.assertEqual(misheard_numbers(["3回です。"], []), [Difference(0.0, "3回です。", "3回", "")])


class SamplesTest(unittest.TestCase):
    def test_mp3_becomes_16000_numbers_a_second(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "01.mp3"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2:sample_rate=44100", str(path)], check=True)
            numbers = samples(path)
        self.assertAlmostEqual(len(numbers) / 16000, 2, delta=0.1)
        self.assertAlmostEqual(max(numbers), 1 / 8, delta=0.02)

    def test_unreadable_audio_is_reported_by_name(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "03.mp3"
            path.write_text("音声ではない")
            with self.assertRaisesRegex(HearError, "03.mp3"):
                samples(path)


class TranscribeTest(unittest.TestCase):
    def test_many_episodes_share_one_model(self):
        """読み込むたびに約1.5GBが残るので、回ごとに読み込むと、メモリーが足りなくなって止まる。"""
        loaded = []

        class Model:
            def __init__(self, name, **options): loaded.append(name)
            def transcribe(self, sound, **options): return [SimpleNamespace(start=1.5, text=f"{len(sound) // 16000}秒の音")], None

        hear._model.cache_clear()
        self.addCleanup(hear._model.cache_clear)
        parts = {"faster_whisper": SimpleNamespace(WhisperModel=Model), "numpy": SimpleNamespace(frombuffer=lambda data, kind: data, float32="f")}
        with mock.patch.dict(sys.modules, parts), TemporaryDirectory() as folder:
            path = Path(folder) / "01.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2:sample_rate=44100", str(path)], check=True)
            self.assertEqual([transcribe(path), transcribe(path)], [[(1.5, "2秒の音")]] * 2)
        self.assertEqual(len(loaded), 1)
