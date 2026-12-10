
# Les pièces de la maison CareTwin

rooms = {
    "bedroom": {
        "name": "Chambre",
        "sensors": ["bedroom_bed"]
    },
    "living_room": {
        "name": "Salon",
        "sensors": ["motion_living"]
    },
    "kitchen": {
        "name": "Cuisine",
        "sensors": ["motion_kitchen", "plug_kettle"]
    },
    "bathroom": {
        "name": "Salle de bain",
        "sensors": ["motion_bathroom"]
    },
    "entrance": {
        "name": "Entrée",
        "sensors": ["door_front"]
    },
    "house": {
        "name": "Maison",
        "sensors": ["fall_detector"]
    }
}

def display_rooms():
    for room_id, room in rooms.items():
        print(f"\n{room['name']}")
        print("Capteurs :", room["sensors"])


if __name__ == "__main__":
    display_rooms()
