import io
import struct
import unittest
import wave

from alarm_audio import create_fall_alarm_tone, create_normal_alarm_tone


class AlarmAudioTests(unittest.TestCase):
    def audio_properties(self, tone):
        with wave.open(io.BytesIO(tone), "rb") as alarm:
            frames = alarm.readframes(alarm.getnframes())
            samples = struct.unpack(
                "<" + "h" * (len(frames) // 2),
                frames
            )
            duration = alarm.getnframes() / alarm.getframerate()
            peak = max(abs(sample) for sample in samples)
        return duration, peak

    def test_fall_alarm_is_long_and_uses_a_strong_signal(self):
        duration, peak = self.audio_properties(create_fall_alarm_tone())

        self.assertGreaterEqual(duration, 5)
        self.assertGreaterEqual(peak, 0.85 * 32767)
        self.assertLessEqual(peak, 32767)

    def test_normal_alarm_is_distinct_and_uses_a_strong_signal(self):
        fall_tone = create_fall_alarm_tone()
        normal_tone = create_normal_alarm_tone()
        duration, peak = self.audio_properties(normal_tone)

        self.assertNotEqual(normal_tone, fall_tone)
        self.assertGreaterEqual(duration, 2.5)
        self.assertLess(duration, 4)
        self.assertGreaterEqual(peak, 0.85 * 32767)
        self.assertLessEqual(peak, 32767)


if __name__ == "__main__":
    unittest.main()
