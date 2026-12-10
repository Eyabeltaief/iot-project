import io
import math
import struct
import wave


def _encode_tone(tones):
    sample_rate = 22050
    amplitude = 0.9
    samples = bytearray()

    for frequency, duration in tones:
        frame_count = int(sample_rate * duration)
        ramp_frames = int(sample_rate * 0.01)
        for index in range(frame_count):
            if frequency == 0:
                sample = 0
            else:
                envelope = min(
                    1,
                    index / ramp_frames,
                    (frame_count - index - 1) / ramp_frames
                )
                sample = int(
                    amplitude
                    * envelope
                    * 32767
                    * math.sin(2 * math.pi * frequency * index / sample_rate)
                )
            samples.extend(struct.pack("<h", sample))

    output = io.BytesIO()
    with wave.open(output, "wb") as alarm:
        alarm.setnchannels(1)
        alarm.setsampwidth(2)
        alarm.setframerate(sample_rate)
        alarm.writeframes(samples)

    return output.getvalue()


def create_fall_alarm_tone():
    tones = [(1040, 0.42), (0, 0.12), (780, 0.42), (0, 0.12)] * 5
    return _encode_tone(tones)


def create_normal_alarm_tone():
    tones = [(880, 0.18), (0, 0.12), (880, 0.18), (0, 0.18),
             (1240, 0.28), (0, 0.55)] * 2
    return _encode_tone(tones)
