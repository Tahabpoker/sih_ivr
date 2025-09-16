import requests

BASE_URL = "http://127.0.0.1:5000"

def test_get_all_slots():
    print("\n--- GET ALL SLOTS ---")
    r = requests.get(f"{BASE_URL}/ivr/get-all-slots")
    print(r.status_code, r.json())

def test_set_slots():
    print("\n--- SET SLOTS ---")
    payload = {
        "morning": 3,
        "afternoon": 2,
        "evening": 1
    }
    r = requests.post(f"{BASE_URL}/ivr/set-slots", json=payload)
    print(r.status_code, r.json())

def test_set_appointment():
    print("\n--- SET APPOINTMENT SLOT ---")
    payload = {
        "phone": "9090221209090",
        "slot": "morning"
    }
    r = requests.post(f"{BASE_URL}/ivr/set-appointment-slot", json=payload)
    print(r.status_code, r.json())
    return r.json().get("patient_id")

def test_get_my_appointment(patient_id):
    print("\n--- GET MY APPOINTMENT ---")
    r = requests.get(f"{BASE_URL}/ivr/get-my-appointment/{patient_id}")
    print(r.status_code, r.json())

if __name__ == "__main__":
    # Step 1: Reset slots
    test_set_slots()

    # Step 2: Check available slots
    test_get_all_slots()

    # Step 3: Book appointment
    pid = test_set_appointment()

    # Step 4: Fetch appointment by patient_id
    if pid:
        test_get_my_appointment(pid)
