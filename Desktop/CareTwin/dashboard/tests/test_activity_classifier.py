import unittest

from activity_classifier import classify_activity, classify_bathroom_stay


class ActivityClassifierTests(unittest.TestCase):
    def classify(self, sensor_id, value, timestamp, event="motion_detected"):
        return classify_activity({
            "sensor_id": sensor_id,
            "event": event,
            "value": value,
            "timestamp": timestamp
        })

    def test_door_opened_at_night_is_anomalous(self):
        result = self.classify(
            "door_front", "opened", "2026-11-27T03:00:00"
        )
        self.assertEqual(result["status"], "Anormale")

    def test_nighttime_movement_is_anomalous(self):
        result = self.classify(
            "motion_kitchen", 1, "2026-11-27T02:10:00"
        )
        self.assertEqual(result["status"], "Anormale")

    def test_daytime_activity_is_not_flagged(self):
        result = self.classify(
            "motion_kitchen", 1, "2026-11-27T08:00:00"
        )
        self.assertEqual(result["status"], "Normale")

    def test_six_am_is_outside_night_window(self):
        result = self.classify(
            "door_front", "opened", "2026-11-27T06:00:00"
        )
        self.assertEqual(result["status"], "Normale")

    def test_fall_detection_is_urgent_at_any_hour(self):
        result = self.classify(
            "fall_detector", 1, "2026-11-27T14:00:00", "fall_detected"
        )
        self.assertEqual(result["status"], "Urgente")

    def test_bathroom_stay_at_threshold_is_anomalous(self):
        result = classify_bathroom_stay(20, threshold_minutes=20)
        self.assertEqual(result["status"], "Anormale")

    def test_short_bathroom_stay_is_normal(self):
        result = classify_bathroom_stay(8, threshold_minutes=20)
        self.assertEqual(result["status"], "Normale")


if __name__ == "__main__":
    unittest.main()
