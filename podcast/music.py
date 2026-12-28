"""始まり、話の変わり目、終わりに鳴らす、鈴のような音。計算で作るので、だれの曲でもない。"""

import math
from array import array

from podcast.voice import RATE

D5, F5, A5, D6 = 587.33, 739.99, 880.0, 1174.66  # レ、ファ♯、ラ、高いレ


def _bells(notes: list[tuple[float, float]], seconds: float, level: float = 0.11) -> bytes:
    """- Parameter notes: 鳴らし始める秒と、音の高さ。"""
    sound = [0.0] * int(seconds * RATE)
    for start, pitch in notes:
        for times, strength, decay in ((1, 1.0, 0.55), (2, 0.35, 0.3), (3, 0.12, 0.18)):
            for index in range(int(start * RATE), len(sound)):
                age = index / RATE - start
                sound[index] += strength * min(1, age / 0.006) * math.exp(-age / decay) * math.sin(2 * math.pi * pitch * times * age)
    # 終わりを切ると「プツッ」と鳴るので、最後の0.2秒で消す
    fade = 0.2 * RATE
    return array("h", (int(32767 * level * value * min(1, (len(sound) - index) / fade)) for index, value in enumerate(sound))).tobytes()


OPENING = _bells([(0, D5), (0.17, F5), (0.34, A5), (0.51, D6)], 2.2)
DIVIDER = _bells([(0, A5), (0.15, D6)], 1.2)
ENDING = _bells([(0, D6), (0.2, A5), (0.4, F5), (0.6, D5)], 2.8)
