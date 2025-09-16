from flask import Flask, request, jsonify, render_template
import sqlite3
from datetime import datetime, timedelta

app = Flask(__name__)
DB_NAME = "appointments.db"

# --- Time partitions ---
PARTITIONS = {
    "morning": ("09:00", "12:00"),
    "afternoon": ("12:00", "15:00"),
    "evening": ("15:00", "18:00")
}

# --- Database Initialization ---
def init_db():
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    try:
        # Slot table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                part TEXT NOT NULL,
                time TEXT NOT NULL,
                is_booked INTEGER DEFAULT 0,
                patient_id INTEGER,
                phone TEXT
            )
        """)
        # Patient ID counter
        cur.execute("""
            CREATE TABLE IF NOT EXISTS patient_counter (
                id INTEGER PRIMARY KEY CHECK (id=1),
                counter INTEGER
            )
        """)
        # Patient details table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS patients (
                patient_id INTEGER PRIMARY KEY,
                phone TEXT NOT NULL
            )
        """)

        # Initialize counter
        cur.execute("INSERT OR IGNORE INTO patient_counter (id, counter) VALUES (1, 0)")
        conn.commit()
    finally:
        conn.close()

init_db()

def get_db_connection():
    return sqlite3.connect(DB_NAME)

def generate_patient_id():
    """Generate patient id between 1 and 100"""
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("SELECT counter FROM patient_counter WHERE id=1")
    current = cur.fetchone()[0]

    new_id = (current % 100) + 1  # cycle between 1 and 100

    cur.execute("UPDATE patient_counter SET counter=? WHERE id=1", (new_id,))
    conn.commit()
    conn.close()

    return new_id

def generate_slots(part, count):
    """Generate slots for given part and count."""
    start_str, end_str = PARTITIONS[part]
    start_time = datetime.strptime(start_str, "%H:%M")
    end_time = datetime.strptime(end_str, "%H:%M")

    slots = []
    current = start_time
    while current < end_time and len(slots) < count:
        slots.append(current.strftime("%H:%M"))
        current += timedelta(minutes=30)
    return slots


# --- Root Page (serves templates/index.html) ---
@app.route("/")
def index():
    return render_template("index.html")

# --- API 1: Get All Slots ---
@app.route("/ivr/get-all-slots", methods=["GET"])
def get_all_slots():
    conn = get_db_connection()
    cur = conn.cursor()

    result = {}
    for part in PARTITIONS.keys():
        cur.execute("SELECT COUNT(*) FROM slots WHERE part=? AND is_booked=0", (part,))
        count = cur.fetchone()[0]
        result[part] = count

    conn.close()
    return jsonify(result)


# --- API 2: Set Appointment Slot ---
@app.route("/ivr/set-appointment-slot", methods=["POST"])
def set_appointment_slot():
    data = request.get_json()
    phone = data.get("phone")
    part = data.get("slot")

    if part not in PARTITIONS:
        return jsonify({"error": "Invalid slot partition"}), 400

    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("SELECT id, time FROM slots WHERE part=? AND is_booked=0 ORDER BY time LIMIT 1", (part,))
    slot = cur.fetchone()

    if not slot:
        conn.close()
        return jsonify({"error": "No slots available"}), 400

    slot_id, slot_time = slot
    patient_id = generate_patient_id()

    # Save booking in slots table
    cur.execute("""
        UPDATE slots SET is_booked=1, patient_id=?, phone=? WHERE id=?
    """, (patient_id, phone, slot_id))

    # Save patient info (overwrite if same ID reused after cycle)
    cur.execute("""
        INSERT OR REPLACE INTO patients (patient_id, phone) VALUES (?, ?)
    """, (patient_id, phone))

    conn.commit()
    conn.close()

    return jsonify({
        "patient_id": patient_id,
        "time": slot_time
    })


# --- API 3: Get My Appointment ---
@app.route("/ivr/get-my-appointment/<int:patient_id>", methods=["GET"])
def get_my_appointment(patient_id):
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("SELECT time FROM slots WHERE patient_id=?", (patient_id,))
    row = cur.fetchone()
    conn.close()

    if not row:
        return jsonify({"error": "Appointment not found"}), 404

    return jsonify({"time": row[0]})


# --- API 4: Set Slots ---
@app.route("/ivr/set-slots", methods=["POST"])
def set_slots():
    data = request.get_json()
    conn = get_db_connection()
    cur = conn.cursor()

    try:
        for part, count in data.items():
            if part not in PARTITIONS:
                continue

            # delete old unbooked slots
            cur.execute("DELETE FROM slots WHERE part=? AND is_booked=0", (part,))

            # regenerate slots
            new_slots = generate_slots(part, count)
            for t in new_slots:
                cur.execute("INSERT INTO slots (part, time) VALUES (?, ?)", (part, t))

        conn.commit()
        return jsonify({"status": "ok"})
    except Exception as e:
        print("Error:", e)
        return jsonify({"status": "failed"}), 500
    finally:
        conn.close()

# --- API 5: get all appointment ---

@app.route("/ivr/get-all-appointments", methods=["GET"])
def get_all_appointments():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT s.patient_id, p.phone, s.time
        FROM slots s
        JOIN patients p ON p.patient_id = s.patient_id
        WHERE s.is_booked = 1
        ORDER BY s.time ASC
        """
    )
    appointments = [{"patient_id": row[0], "phone": row[1], "time": row[2]} for row in cursor.fetchall()]
    conn.close()
    return jsonify(appointments)



if __name__ == "__main__":
    app.run(debug=True)
