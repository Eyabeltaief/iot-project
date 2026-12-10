
import csv
import io
import json
import queue
import random
import threading
import time
from datetime import date, datetime, timedelta

import paho.mqtt.client as mqtt
import streamlit as st
from alarm_audio import (
    create_fall_alarm_tone as generate_fall_alarm_tone,
    create_normal_alarm_tone as generate_normal_alarm_tone,
)
from activity_classifier import classify_activity, classify_bathroom_stay

st.set_page_config(
    page_title="CareTwin",
    page_icon="🏠",
    layout="wide"
)

BROKER = "127.0.0.1"
PORT = 1883
TOPIC = "careTwin/sensors/#"

TOPICS = {
    "bedroom_bed": "careTwin/sensors/bed",
    "motion_living": "careTwin/sensors/motion",
    "motion_kitchen": "careTwin/sensors/motion",
    "motion_bathroom": "careTwin/sensors/motion",
    "door_front": "careTwin/sensors/door",
    "plug_kettle": "careTwin/sensors/plug",
    "fall_detector": "careTwin/sensors/fall",
}

ROOMS = {
    "bedroom_bed": "bedroom",
    "motion_living": "living_room",
    "motion_kitchen": "kitchen",
    "motion_bathroom": "bathroom",
    "door_front": "entrance",
    "plug_kettle": "kitchen",
    "fall_detector": "house",
}

ROOM_NAMES = {
    "bedroom": "Chambre",
    "living_room": "Salon",
    "kitchen": "Cuisine",
    "bathroom": "Salle de bain",
    "entrance": "Entrée",
    "house": "Maison",
}

REQUIRED_FIELDS = {
    "sensor_id", "room", "event", "value", "timestamp"
}


# ================= MQTT =================

@st.cache_resource
def get_mqtt_resources():

    message_queue = queue.Queue()
    connected_event = threading.Event()

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            print("Connexion MQTT réussie")
            connected_event.set()
            client.subscribe(TOPIC, qos=1)
        else:
            connected_event.clear()
            print("Erreur MQTT :", reason_code)

    def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
        connected_event.clear()
        print("Déconnexion MQTT :", reason_code)

    def on_message(client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))

            message_queue.put({
                "data": data,
                "topic": msg.topic
            })

            print("Message MQTT reçu :", data)

        except Exception as exc:
            print("Erreur de réception MQTT :", exc)

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id="careTwin_dashboard"
    )

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=5)

    try:
        client.connect(BROKER, PORT, 60)
        client.loop_start()

        if not connected_event.wait(timeout=5):
            print("Connexion MQTT non confirmée")

    except Exception as exc:
        print("Erreur de connexion MQTT :", exc)

    return client, message_queue


mqtt_client, message_queue = get_mqtt_resources()


# ================= SESSION STATE =================

def init_state(key, value):
    if key not in st.session_state:
        st.session_state[key] = value


init_state("sensor_states", {
    "bedroom_bed": 0,
    "motion_living": 0,
    "motion_kitchen": 0,
    "motion_bathroom": 0,
    "door_front": "closed",
    "plug_kettle": "off",
    "fall_detector": 0,
})

init_state("person", {
    "room": None,
    "activity": "En attente de détection",
    "sleeping": False,
    "presence": False,
    "fallen": False,
})

init_state("realtime_messages", [])
init_state("scenario_events", [])
init_state("scenario_index", 0)
init_state("scenario_running", False)
init_state("scenario_next_at", 0.0)
init_state("scenario_name", "")
init_state("scenario_result", "")
init_state("generated_dataset", None)
init_state("alerts", [])
init_state("bathroom_started_at", None)
init_state("bathroom_started_monotonic", None)
init_state("bathroom_alerted", False)


@st.cache_data
def create_fall_alarm_tone():
    return generate_fall_alarm_tone()


@st.cache_data
def create_normal_alarm_tone():
    return generate_normal_alarm_tone()


# ================= VALIDATION JSON =================

def create_event(sensor_id, event, value, event_time):
    return {
        "sensor_id": sensor_id,
        "room": ROOMS[sensor_id],
        "event": event,
        "value": value,
        "timestamp": event_time.isoformat(timespec="seconds"),
    }


def validate_event(data):

    if not isinstance(data, dict) or set(data) != REQUIRED_FIELDS:
        return False, "Format JSON incorrect."

    sensor = data.get("sensor_id")

    if sensor not in TOPICS:
        return False, "Capteur inconnu."

    if data.get("room") != ROOMS[sensor]:
        return False, "Pièce incorrecte."

    rules = {
        "bedroom_bed": ("bed_occupancy", (0, 1)),
        "motion_living": ("motion_detected", (0, 1)),
        "motion_kitchen": ("motion_detected", (0, 1)),
        "motion_bathroom": ("motion_detected", (0, 1)),
        "door_front": ("door_status", ("opened", "closed")),
        "plug_kettle": ("kettle_status", ("on", "off")),
        "fall_detector": ("fall_detected", (0, 1)),
    }

    expected_event, allowed_values = rules[sensor]

    if data.get("event") != expected_event:
        return False, "Type d'événement incorrect."

    if data.get("value") not in allowed_values:
        return False, "Valeur incorrecte."

    try:
        datetime.fromisoformat(data.get("timestamp", ""))
    except (ValueError, TypeError):
        return False, "Horodatage incorrect."

    return True, "Message valide."


# ================= PUBLICATION MQTT =================

def publish_event(data):

    valid, message = validate_event(data)

    if not valid:
        return False, message

    if not mqtt_client.is_connected():
        return False, "Client MQTT déconnecté."

    try:
        result = mqtt_client.publish(
            TOPICS[data["sensor_id"]],
            json.dumps(data),
            qos=1
        )

        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            return False, mqtt.error_string(result.rc)

        return True, "Message publié."

    except Exception as exc:
        return False, str(exc)


def send_virtual_event(sensor_id, event, value):

    data = create_event(
        sensor_id,
        event,
        value,
        datetime.now()
    )

    success, message = publish_event(data)

    if success:
        st.success("Événement envoyé : " + sensor_id)
    else:
        st.error(message)


# ================= ENREGISTREMENT MQTT EN TEMPS RÉEL =================

def add_alert(status, reason, timestamp):
    alerts = st.session_state.alerts
    if any(
        not alert["acknowledged"] and alert["reason"] == reason
        for alert in alerts
    ):
        return

    alerts.append({
        "id": f"alert-{len(alerts) + 1}",
        "status": status,
        "reason": reason,
        "timestamp": timestamp,
        "acknowledged": False,
        "sound_stopped": False,
    })


def acknowledge_alert(alert_id):
    for alert in st.session_state.alerts:
        if alert["id"] == alert_id:
            alert["acknowledged"] = True
            break


def finish_bathroom_presence(end_timestamp, threshold_minutes):
    started_at = st.session_state.bathroom_started_at
    if started_at is None:
        return None

    start = datetime.fromisoformat(started_at)
    end = datetime.fromisoformat(end_timestamp)
    if start.tzinfo is None:
        start = start.astimezone()
    if end.tzinfo is None:
        end = end.astimezone()
    elapsed_minutes = max(
        (end - start).total_seconds() / 60,
        (
            time.monotonic()
            - st.session_state.bathroom_started_monotonic
        ) / 60
    )
    result = classify_bathroom_stay(elapsed_minutes, threshold_minutes)

    if result["status"] == "Anormale":
        add_alert(result["status"], result["reason"], end_timestamp)

    st.session_state.bathroom_started_at = None
    st.session_state.bathroom_started_monotonic = None
    st.session_state.bathroom_alerted = False
    return result


def monitor_bathroom_presence(threshold_minutes):
    started = st.session_state.bathroom_started_monotonic
    if started is None or st.session_state.bathroom_alerted:
        return

    elapsed_minutes = (time.monotonic() - started) / 60
    if elapsed_minutes >= threshold_minutes:
        result = classify_bathroom_stay(elapsed_minutes, threshold_minutes)
        add_alert(result["status"], result["reason"], datetime.now().isoformat(
            timespec="seconds"
        ))
        st.session_state.bathroom_alerted = True


def process_sensor_event(data, topic, bathroom_threshold, source="MQTT"):
    valid, error = validate_event(data)
    if not valid:
        print("Message MQTT ignoré :", error)
        return

    record = {
        "message": data.copy(),
        "mqtt_topic": topic,
        "source": source,
        "received_at": datetime.now().isoformat(timespec="seconds"),
        "label": "à annoter",
        **classify_activity(data)
    }

    sensor = data["sensor_id"]
    value = data["value"]
    previous_value = st.session_state.sensor_states[sensor]

    if sensor != "motion_bathroom" and value == 1:
        bathroom_result = finish_bathroom_presence(
            data["timestamp"], bathroom_threshold
        )
        if bathroom_result is not None:
            record["bathroom_presence_result"] = bathroom_result

    if sensor == "motion_bathroom":
        if value == 1 and (
            previous_value != 1
            or st.session_state.bathroom_started_at is None
        ):
            st.session_state.bathroom_started_at = data["timestamp"]
            st.session_state.bathroom_started_monotonic = time.monotonic()
            st.session_state.bathroom_alerted = False
        elif value == 0:
            bathroom_result = finish_bathroom_presence(
                data["timestamp"], bathroom_threshold
            )
            if bathroom_result is not None:
                record.update(bathroom_result)

    st.session_state.sensor_states[sensor] = value
    person = st.session_state.person

    if sensor == "bedroom_bed":
        person.update(
            room="bedroom",
            activity="Dort" if value == 1 else "Réveillé(e)",
            sleeping=value == 1,
            presence=True,
            fallen=False
        )

    elif sensor in (
        "motion_living",
        "motion_kitchen",
        "motion_bathroom"
    ):
        rooms = {
            "motion_living": "living_room",
            "motion_kitchen": "kitchen",
            "motion_bathroom": "bathroom"
        }
        room = rooms[sensor]

        if value == 1:
            previous_room_sensor = {
                "living_room": "motion_living",
                "kitchen": "motion_kitchen",
                "bathroom": "motion_bathroom"
            }.get(person["room"])
            if previous_room_sensor and previous_room_sensor != sensor:
                st.session_state.sensor_states[previous_room_sensor] = 0
            person.update(
                room=room,
                activity="Mouvement détecté",
                sleeping=False,
                presence=True,
                fallen=False
            )
        elif person["room"] == room:
            person.update(
                room=None,
                activity="Aucun mouvement récent",
                sleeping=False,
                presence=False
            )

    elif sensor == "door_front":
        if value == "opened":
            person.update(
                room="entrance",
                activity="Porte ouverte",
                sleeping=False,
                presence=True,
                fallen=False
            )
        elif value == "closed" and person["room"] == "entrance":
            person.update(
                room=None,
                activity="Porte refermée",
                presence=False
            )

    elif sensor == "fall_detector":
        if value == 1:
            person.update(
                activity="Chute détectée",
                sleeping=False,
                presence=True,
                fallen=True
            )
        else:
            person.update(
                activity="Détecteur de chute réinitialisé",
                fallen=False
            )

    if record["status"] in ("Anormale", "Urgente"):
        add_alert(record["status"], record["reason"], data["timestamp"])

    st.session_state.realtime_messages.append(record)


def update_sensor_states(bathroom_threshold):
    while True:
        try:
            item = message_queue.get_nowait()
        except queue.Empty:
            break
        process_sensor_event(
            item["data"],
            item["topic"],
            bathroom_threshold
        )

def sensor_status(sensor):

    value = st.session_state.sensor_states[sensor]

    if sensor == "bedroom_bed":
        return "Lit occupé" if value == 1 else "Lit libre"

    if sensor.startswith("motion_"):
        return "Mouvement détecté" if value == 1 else "Aucun mouvement"

    if sensor == "door_front":
        return "Porte ouverte" if value == "opened" else "Porte fermée"

    if sensor == "plug_kettle":
        return "Bouilloire allumée" if value == "on" else "Bouilloire éteinte"

    if sensor == "fall_detector":
        return "Chute détectée" if value == 1 else "Aucune chute détectée"

    return "État inconnu"


# ================= SCÉNARIOS DE DÉMONSTRATION =================

def get_scenario_events(scenario):

    today = datetime.now()

    if scenario == "Routine quotidienne":

        base = today.replace(hour=7, minute=0, second=0, microsecond=0)

        steps = [
            ("bedroom_bed", "bed_occupancy", 0, 0),
            ("motion_bathroom", "motion_detected", 1, 2),
            ("motion_kitchen", "motion_detected", 1, 5),
            ("plug_kettle", "kettle_status", "on", 6),
            ("plug_kettle", "kettle_status", "off", 7),
            ("motion_living", "motion_detected", 1, 8),
            ("bedroom_bed", "bed_occupancy", 1, 12),
        ]

    elif scenario == "Absence de mouvement":

        base = today.replace(hour=14, minute=0, second=0, microsecond=0)

        steps = [
            ("motion_living", "motion_detected", 1, 0),
            ("motion_living", "motion_detected", 0, 30),
            ("motion_kitchen", "motion_detected", 0, 30),
            ("motion_bathroom", "motion_detected", 0, 30),
        ]

    elif scenario == "Activité tardive":

        base = today.replace(hour=22, minute=0, second=0, microsecond=0)

        steps = [
            ("bedroom_bed", "bed_occupancy", 1, 0),
            ("bedroom_bed", "bed_occupancy", 0, 240),
            ("motion_living", "motion_detected", 1, 250),
            ("motion_living", "motion_detected", 0, 262),
            ("motion_kitchen", "motion_detected", 1, 270),
            ("plug_kettle", "kettle_status", "on", 276),
            ("plug_kettle", "kettle_status", "off", 282),
            ("motion_kitchen", "motion_detected", 0, 290),
        ]

    elif scenario == "Séjour prolongé dans la salle de bain":

        base = today - timedelta(minutes=25)

        steps = [
            ("motion_bathroom", "motion_detected", 1, 0),
            ("motion_bathroom", "motion_detected", 0, 25),
        ]

    elif scenario == "Chute simulée":

        base = today

        steps = [
            ("motion_bathroom", "motion_detected", 1, 0),
            ("fall_detector", "fall_detected", 1, 1),
        ]

    else:

        base = today.replace(hour=22, minute=0, second=0, microsecond=0)

        steps = [
            ("bedroom_bed", "bed_occupancy", 1, 0),
            ("door_front", "door_status", "opened", 300),
            ("door_front", "door_status", "closed", 302),
        ]

    return [
        create_event(
            sensor, event, value,
            base + timedelta(minutes=minute)
        )
        for sensor, event, value, minute in steps
    ]


def start_scenario(scenario):

    if st.session_state.scenario_running:
        st.warning("Un scénario est déjà en cours.")
        return

    st.session_state.scenario_events = get_scenario_events(scenario)
    st.session_state.scenario_index = 0
    st.session_state.scenario_name = scenario
    st.session_state.scenario_running = True
    st.session_state.scenario_next_at = time.monotonic()
    st.session_state.scenario_result = ""


def process_scenario_step(bathroom_threshold):

    if not st.session_state.scenario_running:
        return

    if time.monotonic() < st.session_state.scenario_next_at:
        return

    events = st.session_state.scenario_events
    index = st.session_state.scenario_index

    if index >= len(events):
        st.session_state.scenario_running = False
        return

    data = events[index]
    process_sensor_event(
        data,
        None,
        bathroom_threshold,
        source="Simulation locale"
    )

    st.session_state.scenario_index += 1
    if st.session_state.scenario_index >= len(events):
        st.session_state.scenario_running = False
        st.session_state.scenario_result = (
            f"Scénario terminé : {len(events)} étapes simulées."
        )
    else:
        st.session_state.scenario_next_at = time.monotonic() + 1.5


# ================= GÉNÉRATEUR DE DATASET SYNTHÉTIQUE =================

def generate_synthetic_dataset(number_of_days, seed):

    rng = random.Random(seed)

    anomaly_days = min(
        number_of_days,
        max(3, round(number_of_days * 0.30))
    )

    anomaly_types = [
        "prolonged_inactivity",
        "late_activity",
        "door_at_night"
    ]

    counts = {
        name: anomaly_days // 3
        for name in anomaly_types
    }

    for name in anomaly_types[:anomaly_days % 3]:
        counts[name] += 1

    day_types = ["normal"] * (number_of_days - anomaly_days)

    for name, count in counts.items():
        day_types.extend([name] * count)

    rng.shuffle(day_types)

    first_day = date.today() - timedelta(days=number_of_days - 1)

    records = []
    inactivity_windows = []

    def add(day_index, day_start, minute, sensor, event, value,
            scenario, label="normal", anomaly_type=""):

        event_time = day_start + timedelta(
            minutes=minute + rng.randint(-1, 1)
        )

        message = create_event(sensor, event, value, event_time)

        valid, error = validate_event(message)

        if not valid:
            raise ValueError(error)

        records.append({
            "message": message,
            "label": label,
            "scenario": scenario,
            "day_index": day_index + 1,
            "anomaly_type": anomaly_type
        })

    for day_index, day_type in enumerate(day_types):

        day_start = datetime.combine(
            first_day + timedelta(days=day_index),
            datetime.min.time()
        )

        morning = rng.randint(-25, 25)
        midday = rng.randint(-20, 20)
        afternoon = rng.randint(-30, 30)
        evening = rng.randint(-30, 30)
        bedtime = rng.randint(-45, 45)

        routine = [
            (415 + morning, "bedroom_bed", "bed_occupancy", 0),
            (430 + morning, "motion_bathroom", "motion_detected", 1),
            (442 + morning, "motion_bathroom", "motion_detected", 0),
            (460 + morning, "motion_kitchen", "motion_detected", 1),
            (468 + morning, "plug_kettle", "kettle_status", "on"),
            (475 + morning, "plug_kettle", "kettle_status", "off"),
            (488 + morning, "motion_kitchen", "motion_detected", 0),
            (510 + morning, "motion_living", "motion_detected", 1),
            (555 + morning, "motion_living", "motion_detected", 0),
            (630 + morning, "door_front", "door_status", "opened"),
            (632 + morning, "door_front", "door_status", "closed"),
            (720 + midday, "door_front", "door_status", "opened"),
            (722 + midday, "door_front", "door_status", "closed"),
            (750 + midday, "motion_kitchen", "motion_detected", 1),
            (770 + midday, "motion_kitchen", "motion_detected", 0),
        ]

        for minute, sensor, event, value in routine:
            add(day_index, day_start, minute, sensor, event, value, day_type)

        if day_type == "prolonged_inactivity":

            start = day_start + timedelta(minutes=773 + midday)
            end = day_start + timedelta(minutes=1047 + evening)

            inactivity_windows.append({
                "start_timestamp": start.isoformat(timespec="seconds"),
                "end_timestamp": end.isoformat(timespec="seconds"),
                "duration_minutes": int(
                    (end - start).total_seconds() / 60
                ),
                "monitored_rooms": [
                    "living_room", "kitchen", "bathroom"
                ],
                "label": "anomaly",
                "anomaly_type": "prolonged_inactivity",
                "day_index": day_index + 1
            })

        else:

            add(
                day_index, day_start, 900 + afternoon,
                "motion_bathroom", "motion_detected", 1, day_type
            )

            add(
                day_index, day_start, 912 + afternoon,
                "motion_bathroom", "motion_detected", 0, day_type
            )

        evening_events = [
            (1050 + evening, "motion_living", "motion_detected", 1),
            (1100 + evening, "motion_living", "motion_detected", 0),
            (1140 + evening, "motion_kitchen", "motion_detected", 1),
            (1170 + evening, "motion_kitchen", "motion_detected", 0),
            (1350 + bedtime, "bedroom_bed", "bed_occupancy", 1)
        ]

        for minute, sensor, event, value in evening_events:
            add(day_index, day_start, minute, sensor, event, value, day_type)

        next_day = day_start + timedelta(days=1)

        if day_type == "late_activity":

            late_events = [
                (120, "bedroom_bed", "bed_occupancy", 0),
                (130, "motion_living", "motion_detected", 1),
                (142, "motion_living", "motion_detected", 0),
                (150, "motion_kitchen", "motion_detected", 1),
                (156, "plug_kettle", "kettle_status", "on"),
                (162, "plug_kettle", "kettle_status", "off"),
                (170, "motion_kitchen", "motion_detected", 0),
                (185, "bedroom_bed", "bed_occupancy", 1)
            ]

            for minute, sensor, event, value in late_events:
                add(
                    day_index, next_day, minute,
                    sensor, event, value, day_type,
                    "anomaly", "late_night_activity"
                )

        elif day_type == "door_at_night":

            add(
                day_index, next_day, 180,
                "door_front", "door_status", "opened",
                day_type, "anomaly", "door_opened_during_sleep"
            )

            add(
                day_index, next_day, 182,
                "door_front", "door_status", "closed",
                day_type, "anomaly", "door_opened_during_sleep"
            )

    records.sort(key=lambda item: item["message"]["timestamp"])

    normal_count = sum(
        item["label"] == "normal" for item in records
    )

    anomaly_count = sum(
        item["label"] == "anomaly" for item in records
    )

    return {
        "metadata": {
            "project": "CareTwin",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "simulation_days": number_of_days,
            "random_seed": seed,
            "description": "Données synthétiques pour les tests du prototype.",
            "normal_event_count": normal_count,
            "anomaly_event_count": anomaly_count,
            "inactivity_window_count": len(inactivity_windows),
            "day_distribution": {
                "normal": day_types.count("normal"),
                **counts
            }
        },
        "events": records,
        "inactivity_windows": inactivity_windows
    }


# ================= EXPORT CSV =================

def events_to_csv(events):

    output = io.StringIO()

    fields = [
        "sensor_id", "room", "event", "value", "timestamp",
        "label", "scenario", "anomaly_type", "day_index"
    ]

    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()

    for item in events:

        row = dict(item["message"])

        row.update({
            key: item[key]
            for key in (
                "label", "scenario", "anomaly_type", "day_index"
            )
        })

        writer.writerow(row)

    return output.getvalue().encode("utf-8-sig")


def realtime_to_csv(records):

    output = io.StringIO()

    fields = [
        "sensor_id", "room", "event", "value", "timestamp",
        "mqtt_topic", "source", "received_at", "label", "status", "reason"
    ]

    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()

    for record in records:

        row = dict(record["message"])

        row["mqtt_topic"] = record.get("mqtt_topic", "")
        row["source"] = record.get("source", "MQTT")
        row["received_at"] = record["received_at"]
        row["label"] = record["label"]
        row["status"] = record.get("status", "")
        row["reason"] = record.get("reason", "")

        writer.writerow(row)

    return output.getvalue().encode("utf-8-sig")


# ================= AVATAR =================

def avatar_svg(room, sleeping, activity, fallen=False):

    positions = {
        "bedroom": (190, 190),
        "living_room": (525, 190),
        "entrance": (830, 190),
        "kitchen": (255, 465),
        "bathroom": (715, 465)
    }

    if room not in positions:
        return ""

    x, y = positions[room]
    angle = 90 if sleeping or fallen else 0
    shirt_color = "#c0392b" if fallen else "#426486"
    pants_color = "#7f1d1d" if fallen else "#343b45"
    if fallen:
        activity = f"AU SOL — {activity}"

    label = (
        activity.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )

    return f"""
    <g transform="translate({x} {y}) rotate({angle})" filter="url(#shadow)">
      <ellipse cx="0" cy="-27" rx="12" ry="14"
               fill="#bd8d70" stroke="#765541"/>
      <path d="M-11 -31Q-10 -43 1 -42Q12 -40 12 -29L8 -34Q0 -38 -8 -32Z"
            fill="#40332d"/>
      <path d="M-13 -12Q0 -20 13 -12L16 12Q0 22 -16 12Z"
            fill="{shirt_color}" stroke="#263e59" stroke-width="2"/>
      <path d="M-11 -8L-24 13M11 -8L24 13"
            stroke="{shirt_color}" stroke-width="8" stroke-linecap="round"/>
      <circle cx="-24" cy="14" r="4" fill="#bd8d70"/>
      <circle cx="24" cy="14" r="4" fill="#bd8d70"/>
      <path d="M-7 13L-9 38M7 13L9 38"
            stroke="{pants_color}" stroke-width="9" stroke-linecap="round"/>
      <text x="0" y="-57" text-anchor="middle" font-size="13"
            font-weight="bold" fill="#24313d" stroke="white"
            stroke-width="4" paint-order="stroke">{label}</text>
    </g>
    """


# ================= PLAN DE LA MAISON =================

def build_floor_plan():

    p = st.session_state.person

    avatar = avatar_svg(
        p["room"],
        p["sleeping"],
        p["activity"],
        p.get("fallen", False)
    )

    svg = f"""
    <svg viewBox="0 0 1000 650" width="100%"
         xmlns="http://www.w3.org/2000/svg">

    <defs>
      <pattern id="wood" width="48" height="32" patternUnits="userSpaceOnUse">
        <rect width="48" height="32" fill="#d8c2a5"/>
        <path d="M0 0H48M0 16H48M20 0V16M38 16V32"
              stroke="#b99e7c" opacity=".45"/>
      </pattern>

      <pattern id="tile" width="36" height="36" patternUnits="userSpaceOnUse">
        <rect width="36" height="36" fill="#dce5e6"/>
        <path d="M0 0H36V36H0Z" fill="none" stroke="#b8c9cb"/>
      </pattern>

      <filter id="shadow" x="-50%" y="-50%" width="200%" height="200%">
        <feGaussianBlur in="SourceAlpha" stdDeviation="3"/>
        <feOffset dx="1" dy="3"/>
        <feMerge>
          <feMergeNode/>
          <feMergeNode in="SourceGraphic"/>
        </feMerge>
      </filter>
    </defs>

    <rect x="40" y="40" width="920" height="560" fill="#f0ece4"/>
    <rect x="48" y="48" width="294" height="262" fill="url(#wood)"/>
    <rect x="352" y="48" width="350" height="262" fill="url(#wood)"/>
    <rect x="712" y="48" width="240" height="262" fill="url(#wood)"/>
    <rect x="48" y="320" width="424" height="272" fill="url(#wood)"/>
    <rect x="482" y="320" width="470" height="272" fill="url(#tile)"/>

    <!-- Chambre -->
    <rect x="75" y="105" width="205" height="155" rx="12"
          fill="#785d48" stroke="#4c392e" stroke-width="5"/>
    <rect x="84" y="114" width="187" height="137" rx="9"
          fill="#f4f0e9" stroke="#c8b8a4" stroke-width="2"/>
    <rect x="93" y="122" width="75" height="35" rx="10" fill="#fffdf8"/>
    <rect x="184" y="122" width="75" height="35" rx="10" fill="#fffdf8"/>
    <path d="M88 174Q177 158 267 174V246H88Z"
          fill="#a8b8c4" stroke="#788c9d" stroke-width="2"/>
    <rect x="53" y="112" width="18" height="45" rx="3" fill="#9a795a"/>
    <rect x="285" y="112" width="18" height="45" rx="3" fill="#9a795a"/>

    <!-- Salon -->
    <rect x="400" y="93" width="220" height="98" rx="17"
          fill="#8c7568" stroke="#58483f" stroke-width="4"/>
    <rect x="411" y="103" width="198" height="77" rx="12" fill="#c5b4a6"/>
    <path d="M476 105V178M544 105V178" stroke="#9a887b" stroke-width="3"/>
    <rect x="444" y="215" width="140" height="65" rx="8"
          fill="#b58f66" stroke="#70563d" stroke-width="4"/>
    <rect x="455" y="225" width="118" height="45" rx="5" fill="#d9bd96"/>
    <circle cx="665" cy="93" r="19" fill="#8b6b4c"/>
    <path d="M665 93Q635 67 648 56Q665 55 665 93Q680 51 695 62Q700 80 665 93"
          fill="#648365"/>

    <!-- Entrée -->
    <rect x="770" y="103" width="135" height="42" rx="4"
          fill="#987456" stroke="#604832" stroke-width="3"/>
    <path d="M780 124H895M810 104V144M850 104V144"
          stroke="#6f5139" stroke-width="2"/>
    <rect x="775" y="205" width="125" height="67" rx="8"
          fill="#b7a18a" stroke="#8d7862" stroke-width="2"/>

    <!-- Cuisine -->
    <rect x="75" y="355" width="340" height="66" rx="5"
          fill="#aa9277" stroke="#6b5948" stroke-width="4"/>
    <rect x="85" y="364" width="85" height="48" rx="4" fill="#d4c8b8"/>
    <rect x="185" y="364" width="83" height="48" rx="4" fill="#d9d0c4"/>
    <rect x="285" y="364" width="117" height="48" rx="4" fill="#c9d2d0"/>
    <circle cx="360" cy="380" r="10" fill="#4c4d4b"/>
    <circle cx="385" cy="380" r="10" fill="#4c4d4b"/>
    <circle cx="360" cy="402" r="7" fill="#4c4d4b"/>
    <circle cx="385" cy="402" r="7" fill="#4c4d4b"/>
    <rect x="145" y="470" width="190" height="76" rx="9"
          fill="#a77e57" stroke="#654b35" stroke-width="4"/>
    <rect x="157" y="481" width="166" height="54" rx="6" fill="#d2b38e"/>

    <!-- Salle de bain -->
    <rect x="515" y="355" width="190" height="85" rx="22"
          fill="#f8fbfa" stroke="#82999c" stroke-width="5"/>
    <rect x="529" y="367" width="162" height="61" rx="18" fill="#c3dfe4"/>
    <rect x="770" y="355" width="105" height="60" rx="9"
          fill="#f7f8f5" stroke="#87999a" stroke-width="4"/>
    <ellipse cx="822" cy="385" rx="27" ry="17" fill="#c5dfe4"/>
    <rect x="790" y="478" width="57" height="75" rx="24"
          fill="#f7f8f5" stroke="#89999a" stroke-width="4"/>
    <ellipse cx="818" cy="493" rx="17" ry="23" fill="#c5dfe4"/>

    <!-- Murs extérieurs et cloisons -->
    <rect x="40" y="40" width="920" height="560"
          fill="none" stroke="#34383a" stroke-width="16"/>

    <path d="M345 40V145M345 215V310M705 40V145M705 215V310"
          stroke="#34383a" stroke-width="14" fill="none"/>

    <path d="M40 315H370M445 315H700M780 315H960M475 315V430M475 500V600"
          stroke="#34383a" stroke-width="14" fill="none"/>

    <!-- Portes -->
    <path d="M345 215V145A70 70 0 0 1 415 215M345 215H415"
          stroke="#8b694b" stroke-width="3" fill="none"/>
    <path d="M705 215V145A70 70 0 0 1 775 215M705 215H775"
          stroke="#8b694b" stroke-width="3" fill="none"/>
    <path d="M445 315V390A75 75 0 0 1 370 315M445 315H370"
          stroke="#8b694b" stroke-width="3" fill="none"/>
    <path d="M780 315V390A75 75 0 0 1 855 315M780 315H855"
          stroke="#8b694b" stroke-width="3" fill="none"/>
    <path d="M475 500H550A70 70 0 0 0 475 430M475 500V430"
          stroke="#8b694b" stroke-width="3" fill="none"/>

    <!-- Noms des pièces -->
    <g font-family="Arial" text-anchor="middle" fill="#29343a">
      <text x="190" y="78" font-size="20" font-weight="bold">CHAMBRE</text>
      <text x="525" y="78" font-size="20" font-weight="bold">SALON</text>
      <text x="830" y="78" font-size="20" font-weight="bold">ENTRÉE</text>
      <text x="255" y="350" font-size="20" font-weight="bold">CUISINE</text>
      <text x="715" y="350" font-size="20" font-weight="bold">SALLE DE BAIN</text>

      <text x="190" y="580" font-size="13">Lit : {sensor_status('bedroom_bed')}</text>
      <text x="525" y="290" font-size="13">Mouvement : {sensor_status('motion_living')}</text>
      <text x="830" y="290" font-size="13">Porte : {sensor_status('door_front')}</text>
      <text x="255" y="565" font-size="13">Mouvement : {sensor_status('motion_kitchen')}</text>
      <text x="715" y="565" font-size="13">Mouvement : {sensor_status('motion_bathroom')}</text>
    </g>

    {avatar}
    </svg>
    """

    html = """
    <!DOCTYPE html>
    <html lang="fr">
    <head>
        <meta charset="UTF-8">
        <style>
            html, body { margin:0; padding:0; background:white; }
            svg {
                display:block;
                width:520px;
                max-width:100%;
                height:auto;
                margin:0 auto;
            }
        </style>
    </head>
    <body>
    """ + svg + """
    </body>
    </html>
    """

    st.iframe(
        html,
        height=370,
        width="stretch",
        alt="Plan du domicile avec la dernière pièce détectée"
    )


# ================= DIGITAL TWIN =================

@st.fragment(run_every=0.5)
def display_house(bathroom_threshold):

    update_sensor_states(bathroom_threshold)
    process_scenario_step(bathroom_threshold)
    monitor_bathroom_presence(bathroom_threshold)

    if mqtt_client.is_connected():
        st.badge("En ligne", icon=":material/wifi:", color="green")
    else:
        st.badge("Broker MQTT hors ligne", icon=":material/wifi_off:", color="orange")

    person = st.session_state.person
    location = ROOM_NAMES.get(person["room"], "Non déterminée")
    records = st.session_state.realtime_messages
    classified_records = [
        record for record in records if "status" in record
    ]
    normal_count = sum(
        record["status"] == "Normale" for record in classified_records
    )
    open_alerts = [
        alert for alert in st.session_state.alerts
        if not alert["acknowledged"]
    ]

    with st.container(horizontal=True):
        st.metric("Événements", len(records), border=True)
        st.metric(
            "Activités habituelles",
            f"{normal_count}/{len(classified_records)}"
            if classified_records else "—",
            border=True
        )
        st.metric(
            "Alertes à traiter",
            len(open_alerts),
            border=True
        )

    st.markdown(
        f"**Position estimée :** {location}  ·  "
        f"**Activité :** {person['activity']}"
    )

    floor_col, monitor_col = st.columns([1.25, 1])
    with floor_col:
        with st.container(border=True):
            st.subheader("Plan du domicile", icon=":material/home:")
            build_floor_plan()

    with monitor_col:
        with st.container(border=True):
            st.subheader("Alerte active", icon=":material/notifications_active:")
            if open_alerts:
                latest_alert = open_alerts[-1]
                message = (
                    f"{latest_alert['reason']} "
                    f"Détectée à {latest_alert['timestamp'][11:16]}."
                )
                is_urgent = latest_alert["status"] == "Urgente"
                if is_urgent:
                    st.error(message, title="Chute détectée")
                else:
                    st.warning(message, title="Activité anormale à vérifier")
                sound_stopped = latest_alert.get("sound_stopped", False)
                if sound_stopped:
                    st.caption("Sonnerie arrêtée. L'alerte reste à traiter.")
                else:
                    st.audio(
                        create_fall_alarm_tone()
                        if is_urgent else create_normal_alarm_tone(),
                        format="audio/wav",
                        autoplay=True,
                        loop=True,
                        alt=(
                            "Sirène de chute répétée"
                            if is_urgent
                            else "Signal sonore répété d'activité inhabituelle"
                        )
                    )
                    st.caption(
                        ":material/volume_up: "
                        + (
                            "Sirène de chute en boucle."
                            if is_urgent
                            else "Signal d'anomalie en boucle."
                        )
                        + " L'autoplay peut être bloqué par le navigateur."
                    )
                if st.button(
                    "Relancer la sonnerie" if sound_stopped
                    else "Arrêter la sonnerie",
                    key=f"toggle_alarm_{latest_alert['id']}",
                    icon=(
                        ":material/play_arrow:" if sound_stopped
                        else ":material/volume_off:"
                    )
                ):
                    latest_alert["sound_stopped"] = not sound_stopped
                    st.rerun()
                if st.button(
                    "Confirmer la prise en charge",
                    key=f"ack_{latest_alert['id']}",
                    icon=":material/check:"
                ):
                    acknowledge_alert(latest_alert["id"])
                    st.rerun()
            else:
                st.success("Aucune alerte. Aucune anomalie détectée.")

        with st.container(border=True):
            st.subheader("Activité récente", icon=":material/history:")
            if records:
                for record in records[-5:][::-1]:
                    message = record["message"]
                    room = ROOM_NAMES.get(message["room"], message["room"])
                    time_label = message["timestamp"][11:16]
                    status = record.get("status", "Reçu")
                    st.markdown(
                        f"**{time_label}** · {room} · "
                        f"{record.get('source', 'MQTT')} · "
                        f"{message['event']} — **{status}**"
                    )
            else:
                st.caption(
                    "Cliquez sur un scénario pour voir la personne "
                    "se déplacer sur le plan."
                )

        with st.container(border=True):
            st.subheader(
                "Scénarios de démonstration",
                icon=":material/play_circle:"
            )
            st.caption(
                "Lancez un scénario tout en gardant le plan visible. "
                "La position évolue étape par étape en simulation locale, "
                "sans dépendre du broker MQTT."
            )
            st.markdown("**Activité habituelle**")
            st.caption("Réveil → salle de bain → cuisine → salon → repos.")
            if st.button(
                "Routine quotidienne",
                key="demo_routine",
                width="stretch",
                disabled=st.session_state.scenario_running
            ):
                start_scenario("Routine quotidienne")

            st.markdown("**Activités inhabituelles**")
            demo_scenarios = [
                ("Séjour prolongé salle de bain", "bathroom"),
                ("Activité nocturne", "late"),
                ("Ouverture de porte la nuit", "unusual"),
                ("Simulation de chute", "fall"),
            ]
            for row in range(2):
                demo_cols = st.columns(2)
                for col, (label, scenario_key) in zip(
                    demo_cols,
                    demo_scenarios[row * 2:row * 2 + 2]
                ):
                    if col.button(
                        label,
                        key=f"demo_{scenario_key}",
                        width="stretch",
                        disabled=st.session_state.scenario_running
                    ):
                        scenario_names = {
                            "bathroom": (
                                "Séjour prolongé dans la salle de bain"
                            ),
                            "late": "Activité tardive",
                            "unusual": "Événement inhabituel",
                            "fall": "Chute simulée",
                        }
                        start_scenario(scenario_names[scenario_key])

            if st.session_state.scenario_running:
                total = len(st.session_state.scenario_events)
                st.info(
                    f"Scénario en cours : {st.session_state.scenario_name} "
                    f"({st.session_state.scenario_index}/{total})"
                )
                st.progress(
                    st.session_state.scenario_index / total if total else 0
                )
            elif st.session_state.scenario_result:
                st.success(st.session_state.scenario_result)

    st.subheader("État des capteurs")

    c1, c2, c3 = st.columns(3)

    with c1:
        st.write("Chambre :", sensor_status("bedroom_bed"))
        st.write("Salon :", sensor_status("motion_living"))

    with c2:
        st.write("Cuisine :", sensor_status("motion_kitchen"))
        st.write("Salle de bain :", sensor_status("motion_bathroom"))

    with c3:
        st.write("Entrée :", sensor_status("door_front"))
        st.write("Bouilloire :", sensor_status("plug_kettle"))
        st.write("Détecteur de chute :", sensor_status("fall_detector"))

    with st.expander("Historique et export des événements"):
        st.caption(
            "Cet historique regroupe les messages MQTT et les simulations "
            "locales. Les activités non supervisées nécessitent une annotation."
        )
        if records:
            export = {
                "metadata": {
                    "project": "CareTwin",
                    "source": "Messages MQTT et scénarios simulés localement",
                    "count": len(records),
                    "label_note": (
                        "Les événements doivent être annotés avant "
                        "une utilisation supervisée en IA."
                    )
                },
                "events": records
            }
            c1, c2 = st.columns(2)
            with c1:
                st.download_button(
                    "Télécharger JSON temps réel",
                    json.dumps(export, ensure_ascii=False, indent=2),
                    "careTwin_realtime.json",
                    "application/json",
                    width="stretch"
                )
            with c2:
                st.download_button(
                    "Télécharger CSV temps réel",
                    realtime_to_csv(records),
                    "careTwin_realtime.csv",
                    "text/csv",
                    width="stretch"
                )
            with st.expander("Afficher les 5 derniers messages"):
                for record in records[-5:][::-1]:
                    st.json(record)
        else:
            st.caption("Aucun événement MQTT enregistré pour le moment.")

    st.caption(
        "Prototype de surveillance par règles : la durée suppose que les "
        "événements du capteur décrivent une entrée et une sortie. "
        "Une vraie détection de chute exige un capteur dédié."
    )


# ================= INTERFACE PRINCIPALE =================

with st.sidebar:
    st.title("CareTwin", icon=":material/home_health:")
    st.caption("Surveillance du domicile")
    bathroom_threshold = st.slider(
        "Seuil d'alerte salle de bain (minutes)",
        min_value=5,
        max_value=60,
        value=20,
        step=5,
        key="bathroom_threshold",
        help=(
            "Une alerte est créée si la présence simulée dépasse cette durée. "
            "Le capteur de mouvement seul ne mesure pas une présence réelle."
        )
    )

st.title("Tableau de bord CareTwin", icon=":material/dashboard:")
st.caption("Suivi des déplacements et des événements du domicile.")

display_house(bathroom_threshold)

# ================= SIMULATION MANUELLE =================

st.header("Simulation manuelle des capteurs")
st.caption(
    "La simulation manuelle permet de parcourir les pièces et de vérifier "
    "les alertes. Le signal de chute est un événement simulé."
)

manual_controls = [
    ("Chambre", [
        ("Entrer dans le lit", "bedroom_bed", "bed_occupancy", 1),
        ("Sortir du lit", "bedroom_bed", "bed_occupancy", 0)
    ]),
    ("Salon", [
        ("Entrer dans le salon", "motion_living", "motion_detected", 1),
        ("Quitter le salon", "motion_living", "motion_detected", 0)
    ]),
    ("Cuisine", [
        ("Entrer dans la cuisine", "motion_kitchen", "motion_detected", 1),
        ("Quitter la cuisine", "motion_kitchen", "motion_detected", 0)
    ]),
    ("Salle de bain", [
        ("Entrer dans la salle de bain", "motion_bathroom", "motion_detected", 1),
        ("Quitter la salle de bain", "motion_bathroom", "motion_detected", 0)
    ]),
    ("Porte d'entrée", [
        ("Ouvrir la porte", "door_front", "door_status", "opened"),
        ("Fermer la porte", "door_front", "door_status", "closed")
    ]),
    ("Détecteur de chute", [
        ("Simuler une chute", "fall_detector", "fall_detected", 1),
        ("Réinitialiser le détecteur", "fall_detector", "fall_detected", 0)
    ]),
    ("Bouilloire", [
        ("Allumer la bouilloire", "plug_kettle", "kettle_status", "on"),
        ("Éteindre la bouilloire", "plug_kettle", "kettle_status", "off")
    ]),
]

for section, controls in manual_controls:

    st.markdown(f"#### {section}")

    cols = st.columns(2)

    for col, (label, sensor, event, value) in zip(cols, controls):

        if col.button(
            label,
            key=f"manual_{sensor}_{value}",
            width="stretch"
        ):
            send_virtual_event(sensor, event, value)


# ================= GÉNÉRATEUR SYNTHÉTIQUE =================

st.header("Générateur de données pour l'IA")

st.write(
    "Ce générateur crée des journées synthétiques sans envoyer "
    "les milliers d'événements sur MQTT."
)

with st.form("dataset_form"):

    c1, c2 = st.columns(2)

    days = c1.number_input(
        "Nombre de jours",
        min_value=10,
        max_value=365,
        value=30,
        step=5
    )

    seed = c2.number_input(
        "Graine aléatoire",
        min_value=0,
        max_value=999999,
        value=42
    )

    generate = st.form_submit_button(
        "Générer le dataset",
        type="primary",
        width="stretch"
    )


if generate:

    with st.spinner("Génération des données..."):

        st.session_state.generated_dataset = generate_synthetic_dataset(
            int(days), int(seed)
        )

    st.success("Dataset synthétique généré.")


if st.session_state.generated_dataset is not None:

    dataset = st.session_state.generated_dataset
    meta = dataset["metadata"]

    st.subheader("Résultat du dataset synthétique")

    m1, m2, m3, m4 = st.columns(4)

    m1.metric("Jours", meta["simulation_days"])
    m2.metric("Événements", len(dataset["events"]))
    m3.metric("Normaux", meta["normal_event_count"])
    m4.metric("Anormaux", meta["anomaly_event_count"])

    st.write("Répartition des journées :")
    st.json(meta["day_distribution"])

    st.write(
        "Périodes d'absence prolongée :",
        meta["inactivity_window_count"]
    )

    c1, c2, c3 = st.columns(3)

    with c1:
        st.download_button(
            "Télécharger JSON synthétique",
            json.dumps(dataset, ensure_ascii=False, indent=2),
            "careTwin_dataset.json",
            "application/json",
            width="stretch"
        )

    with c2:
        st.download_button(
            "Télécharger CSV événements",
            events_to_csv(dataset["events"]),
            "careTwin_events.csv",
            "text/csv",
            width="stretch"
        )

    with c3:
        st.download_button(
            "Télécharger CSV inactivité",
            windows_to_csv(dataset["inactivity_windows"]),
            "careTwin_inactivity_windows.csv",
            "text/csv",
            width="stretch"
        )

    with st.expander("Voir les premiers événements synthétiques"):
        st.json(dataset["events"][:5])


st.caption("CareTwin – Simulation IoT, MQTT et Digital Twin")
