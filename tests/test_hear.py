import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from podcast.hear import Difference, HearError, differences, samples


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
