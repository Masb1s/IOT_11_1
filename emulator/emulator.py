import os, json, time, math, random, csv
import paho.mqtt.client as mqtt
from datetime import datetime, timezone

BROKER = os.environ.get("BROKER", "localhost")
PORT = int(os.environ.get("PORT", "1883"))
STOPS_FILE = os.environ.get("STOPS_FILE", "/data/stops.txt")

def haversine(lat1, lon1, lat2, lon2):
    R = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def load_stops(path):
    stops = []
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            stops.append({
                "stop_id": row["stop_id"],
                "stop_name": row["stop_name"],
                "lat": float(row["stop_lat"]),
                "lon": float(row["stop_lon"]),
            })
    return stops

STOPS = load_stops(STOPS_FILE)

CUM = [0.0]
for i in range(1, len(STOPS)):
    CUM.append(CUM[-1] + haversine(STOPS[i-1]["lat"], STOPS[i-1]["lon"],
                                   STOPS[i]["lat"], STOPS[i]["lon"]))
TOTAL_LEN = CUM[-1]

def interpolate(progress_m):
    if progress_m <= 0:
        return STOPS[0]["lat"], STOPS[0]["lon"]
    if progress_m >= TOTAL_LEN:
        return STOPS[-1]["lat"], STOPS[-1]["lon"]
    for i in range(len(STOPS) - 1):
        if CUM[i] <= progress_m <= CUM[i+1]:
            seg = CUM[i+1] - CUM[i]
            if seg == 0:
                return STOPS[i]["lat"], STOPS[i]["lon"]
            f = (progress_m - CUM[i]) / seg
            return (STOPS[i]["lat"] + f * (STOPS[i+1]["lat"] - STOPS[i]["lat"]),
                    STOPS[i]["lon"] + f * (STOPS[i+1]["lon"] - STOPS[i]["lon"]))
    return STOPS[-1]["lat"], STOPS[-1]["lon"]

class Bus:
    SPEED_MPS = 8.0

    def __init__(self, vid, start_progress):
        self.vid = vid
        self.progress = float(start_progress)
        self.state = "moving"
        self.dwell_remaining = 0
        self.next_stop_idx = len(STOPS) - 1
        for i, d in enumerate(CUM):
            if d >= self.progress:
                self.next_stop_idx = i
                break
        self.client = None

    def connect(self):
        for attempt in range(15):
            try:
                self.client = mqtt.Client(client_id=f"emulator-{self.vid}")
                self.client.will_set(
                    f"transport/{self.vid}/status", "offline", qos=1, retain=True
                )
                self.client.connect(BROKER, PORT, 60)
                self.client.loop_start()
                time.sleep(0.5)
                self.client.publish(
                    f"transport/{self.vid}/status", "online", qos=1, retain=True
                )
                print(f"[{self.vid}] connected to {BROKER}:{PORT}")
                return
            except Exception as e:
                print(f"[{self.vid}] connect attempt {attempt+1} failed: {e}")
                time.sleep(2)
        raise RuntimeError("Cannot connect to broker")

    def publish_telemetry(self, lat, lon):
        msg = {
            "vehicle_id": self.vid,
            "timestamp": now_iso(),
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "speed_mps": round(self.SPEED_MPS, 2),
            "speed_kmh": round(self.SPEED_MPS * 3.6, 1),
            "progress_m": round(self.progress, 1),
            "state": self.state,
            "doors_open": self.state == "stopped",
            "dwell_remaining_s": self.dwell_remaining if self.state in ("stopped", "layover") else 0,
            "next_stop_id": (STOPS[self.next_stop_idx]["stop_id"]
                             if self.next_stop_idx < len(STOPS) else None),
        }
        self.client.publish(f"transport/{self.vid}/telemetry",
                            json.dumps(msg), qos=0, retain=False)

    def publish_event(self, event_type, stop_id=None):
        msg = {"vehicle_id": self.vid, "timestamp": now_iso(), "event": event_type}
        if stop_id:
            msg["stop_id"] = stop_id
        self.client.publish(f"transport/{self.vid}/events",
                            json.dumps(msg), qos=1, retain=False)

    def tick(self):
        if self.state == "moving":
            self.progress += self.SPEED_MPS
            if self.next_stop_idx < len(STOPS) and self.progress >= CUM[self.next_stop_idx]:
                self.progress = CUM[self.next_stop_idx]
                stop = STOPS[self.next_stop_idx]
                self.state = "stopped"
                self.dwell_remaining = random.randint(10, 30)
                self.publish_event("arrived", stop["stop_id"])
                print(f"[{self.vid}] ARRIVED {stop['stop_id']} ({stop['stop_name']}) dwell={self.dwell_remaining}s")

        elif self.state == "stopped":
            self.dwell_remaining -= 1
            if self.dwell_remaining <= 0:
                stop = STOPS[self.next_stop_idx]
                self.publish_event("departed", stop["stop_id"])
                print(f"[{self.vid}] DEPARTED {stop['stop_id']}")
                self.next_stop_idx += 1
                if self.next_stop_idx >= len(STOPS):
                    self.state = "layover"
                    self.dwell_remaining = 20
                else:
                    self.state = "moving"

        elif self.state == "layover":
            self.dwell_remaining -= 1
            if self.dwell_remaining <= 0:
                self.progress = 0.0
                self.next_stop_idx = 0
                self.state = "moving"
                self.publish_event("trip_started")
                print(f"[{self.vid}] TRIP_STARTED")

        lat, lon = interpolate(self.progress)
        self.publish_telemetry(lat, lon)

def main():
    print(f"Loading stops from {STOPS_FILE}: {len(STOPS)} stops, route length {TOTAL_LEN:.0f} m")
    buses = [Bus("bus1", 0.0), Bus("bus2", 1500.0), Bus("bus3", 3000.0)]
    for b in buses:
        b.connect()
    print("Emulator running (3 buses). Press Ctrl+C to stop.")
    try:
        while True:
            for b in buses:
                b.tick()
            time.sleep(1)
    except KeyboardInterrupt:
        print("Shutting down...")
        for b in buses:
            try:
                b.client.publish(f"transport/{b.vid}/status", "offline", qos=1, retain=True)
                b.client.loop_stop()
                b.client.disconnect()
            except Exception:
                pass

if __name__ == "__main__":
    main()
