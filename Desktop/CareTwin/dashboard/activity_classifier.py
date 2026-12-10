from datetime import datetime


NIGHT_ACTIVITY_START = 22
NIGHT_ACTIVITY_END = 6


def classify_activity(message):
    if (
        message["sensor_id"] == "fall_detector"
        and message["event"] == "fall_detected"
        and message["value"] == 1
    ):
        return {
            "status": "Urgente",
            "reason": "Détection de chute : vérification immédiate nécessaire."
        }

    event_time = datetime.fromisoformat(message["timestamp"])
    is_night = (
        event_time.hour >= NIGHT_ACTIVITY_START
        or event_time.hour < NIGHT_ACTIVITY_END
    )

    if not is_night:
        return {
            "status": "Normale",
            "reason": "Aucune règle d'anomalie ne s'applique à cette heure."
        }

    sensor_id = message["sensor_id"]
    value = message["value"]

    if sensor_id == "door_front" and value == "opened":
        return {
            "status": "Anormale",
            "reason": "Ouverture de la porte d'entrée pendant la nuit."
        }

    if sensor_id == "bedroom_bed" and value == 0:
        return {
            "status": "Anormale",
            "reason": "Sortie du lit détectée pendant la nuit."
        }

    if sensor_id.startswith("motion_") and value == 1:
        return {
            "status": "Anormale",
            "reason": "Mouvement détecté dans la maison pendant la nuit."
        }

    if sensor_id == "plug_kettle" and value == "on":
        return {
            "status": "Anormale",
            "reason": "Bouilloire allumée pendant la nuit."
        }

    return {
        "status": "Normale",
        "reason": "Aucune règle d'anomalie n'a été déclenchée."
    }


def classify_bathroom_stay(duration_minutes, threshold_minutes=20):
    if duration_minutes >= threshold_minutes:
        return {
            "status": "Anormale",
            "reason": (
                "Présence prolongée dans la salle de bain "
                f"({duration_minutes:.0f} min, seuil {threshold_minutes} min)."
            )
        }

    return {
        "status": "Normale",
        "reason": (
            f"Durée dans la salle de bain : {duration_minutes:.0f} min."
        )
    }
