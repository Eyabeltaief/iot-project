import json
import time
from datetime import datetime
import paho.mqtt.client as mqtt

from scenarios import events

client = mqtt.Client()

client.connect("localhost", 1883, 60)
client.loop_start()

topics = {
    "bedroom_bed": "careTwin/sensors/bed",
    "motion_living": "careTwin/sensors/motion",
    "motion_kitchen": "careTwin/sensors/motion",
    "motion_bathroom": "careTwin/sensors/motion",
    "door_front": "careTwin/sensors/door",
    "plug_kettle": "careTwin/sensors/plug",
    "fall_detector": "careTwin/sensors/fall"
}

for event in events:
    event["timestamp"] = datetime.now().isoformat()

    topic = topics[event["sensor_id"]]
    payload = json.dumps(event)

    client.publish(topic, payload, qos=1)

    print(f"Message envoyé : {payload}")

    time.sleep(2)

client.loop_stop()
client.disconnect()

print("Simulation terminée.")