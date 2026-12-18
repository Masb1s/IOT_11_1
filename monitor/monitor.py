import os, json, time
import paho.mqtt.client as mqtt

BROKER = os.environ.get("BROKER", "localhost")
PORT = int(os.environ.get("PORT", "1883"))

LAST_LOG = {}

def on_connect(client, userdata, flags, rc):
    print(f"Monitor connected (rc={rc})")
    client.subscribe("transport/stops/+/arrivals", qos=1)
    client.subscribe("transport/+/events", qos=1)
    client.subscribe("transport/+/status", qos=1)

def on_message(client, userdata, msg):
    try:
        topic = msg.topic

        if "/arrivals" in topic:
            data = json.loads(msg.payload.decode())
            sid = data.get("stop_id", "?")
            vid = data.get("vehicle_id", "?")
            key = (sid, vid)
            now = time.time()
            if key in LAST_LOG and now - LAST_LOG[key] < 5:
                return
            LAST_LOG[key] = now
            status = data.get("status", "?")
            eta = data.get("eta_seconds", "?")
            dist = data.get("distance_m", "?")
            print(f"[STOP {sid} {data.get('stop_name','')}] bus={vid} status={status} eta={eta}s dist={dist}m")

        elif "/events" in topic:
            data = json.loads(msg.payload.decode())
            print(f"[EVENT] {data.get('vehicle_id')}: {data.get('event')} {data.get('stop_id','')} @ {data.get('timestamp','')}")

        elif "/status" in topic:
            print(f"[STATUS] {msg.payload.decode()}")
    except Exception as e:
        print(f"Monitor error: {e}")

def main():
    client = mqtt.Client(client_id="monitor")
    client.on_connect = on_connect
    client.on_message = on_message

    for attempt in range(15):
        try:
            client.connect(BROKER, PORT, 60)
            break
        except Exception as e:
            print(f"Monitor connect attempt {attempt+1} failed: {e}")
            time.sleep(2)

    print("Monitor running...")
    client.loop_forever()

if __name__ == "__main__":
    main()