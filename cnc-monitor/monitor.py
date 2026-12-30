"""MQTT client that keeps the latest machine status.

It publishes three things: a shutdown request for the machine's computer, the
pieces of an uploaded file and requests to read a file back. The machine decides
whether to accept them. Nothing can move the machine.
"""
import json
import os
import threading
import time

ONLINE_TOPIC = "cnc/online"
STATUS_TOPIC = "cnc/status"
LOG_TOPIC = "cnc/log"
LOG_MAX = 200
COMMAND_TOPIC = "cnc/command"
RESULT_TOPIC = "cnc/command_result"
FILES_TOPIC = "cnc/files"
UPLOAD_TOPIC = "cnc/upload"
UPLOAD_RESULT_TOPIC = "cnc/upload_result"
READ_TOPIC = "cnc/read"
READ_RESULT_TOPIC = "cnc/read_result"
RESULT_S = 30  # how long the answer to a shutdown request is shown
STALE_S = 15  # the publisher repeats the status at least every 5 s

_lock = threading.Lock()
_broker = "not configured"  # then: connecting, connected, refused
_online = False
_status = {}
_received = 0.0
_log = []
_files = None  # the machine's G-code folder; None until it has sent it
_client = None
_result = None  # the machine's answer to the last shutdown request
_result_at = 0.0
_waiting = {}  # (upload id, step) or (read id, "read", offset) -> [event, reply]
_limits = None  # [[min, max] for X, Y, Z], as the machine reports them

# Where the tool has been, for the 3D view. None marks a break in the line.
TRAIL_MAX = 20000
_trail = []
_first = 0  # sequence number of _trail[0]
_epoch = time.time_ns()  # changes on restart and on clear


def _add_point(point):
    global _first
    if _trail[-1:] == [point] or (point is None and not _trail):
        return
    _trail.append(point)
    if len(_trail) > TRAIL_MAX:
        del _trail[0]
        _first += 1


def clear_trail():
    global _first, _epoch
    with _lock:
        _trail.clear()
        _first, _epoch = 0, time.time_ns()


def trail_since(epoch, seq):
    """Points the page does not have yet. reset means: drop what it has."""
    with _lock:
        reset = epoch != str(_epoch)
        start = 0 if reset else max(seq - _first, 0)
        return {"epoch": str(_epoch), "seq": _first + len(_trail),
                "reset": reset, "points": _trail[start:]}


def _valid_limits(value):
    return (isinstance(value, list) and len(value) == 3
            and all(isinstance(r, list) and len(r) == 2
                    and all(isinstance(v, (int, float)) for v in r)
                    and r[0] < r[1] for r in value))


def limits():
    with _lock:
        return _limits


def handle(topic, payload):
    global _online, _status, _received, _log, _limits, _result, _result_at, _files
    with _lock:
        if topic == ONLINE_TOPIC:
            if payload == b"online" and not _online:
                _result = None  # it is back: the last answer no longer applies
            _online = payload == b"online"
            if not _online:
                _add_point(None)
        elif topic == RESULT_TOPIC:
            try:
                data = json.loads(payload)
                _result = {"ok": bool(data["ok"]), "message": str(data.get("message", ""))[:200]}
                _result_at = time.monotonic()
            except (ValueError, TypeError, KeyError):
                return
        elif topic == UPLOAD_RESULT_TOPIC:
            try:
                data = json.loads(payload)
                waiter = _waiting[(str(data["id"]), int(data["seq"]))]
                waiter[1] = {"ok": bool(data["ok"]), "exists": bool(data.get("exists")),
                             "message": str(data.get("message", ""))[:200]}
                waiter[0].set()
            except (ValueError, TypeError, KeyError):
                return
        elif topic.startswith(READ_RESULT_TOPIC + "/"):
            try:
                _, _, read_id, offset, outcome = topic.split("/")
                waiter = _waiting[(read_id, "read", int(offset))]
            except (ValueError, KeyError):
                return
            waiter[1] = (outcome == "ok", payload)
            waiter[0].set()
        elif topic == FILES_TOPIC:
            try:
                _files = [{"name": str(f["name"]), "size": int(f["size"]), "modified": float(f["modified"])}
                          for f in json.loads(payload)["files"]]
            except (ValueError, TypeError, KeyError):
                return
        elif topic == LOG_TOPIC:
            try:
                data = json.loads(payload)
                lines = data["lines"]
            except (ValueError, TypeError, KeyError):
                return
            if isinstance(lines, list):
                times = data.get("times")  # optional, one for each line
                if not (isinstance(times, list) and len(times) == len(lines)):
                    times = [None] * len(lines)
                _log = [[t if isinstance(t, (int, float)) and 0 < t < 1e11 else None, str(line)]
                        for t, line in zip(times[-LOG_MAX:], lines[-LOG_MAX:])]
        elif topic == STATUS_TOPIC:
            try:
                data = json.loads(payload)
            except ValueError:
                return
            if isinstance(data, dict):
                if time.monotonic() - _received >= STALE_S:
                    _add_point(None)
                _status, _received = data, time.monotonic()
                if _valid_limits(data.get("limits")):
                    _limits = data["limits"]  # kept while offline
                point = [data.get(axis) for axis in "xyz"]
                if all(isinstance(v, (int, float)) for v in point):
                    _add_point(point)


def snapshot():
    """What the page shows. Values are only given while they are current."""
    with _lock:
        live = (_broker == "connected" and _online
                and time.monotonic() - _received < STALE_S)
        return {"broker": _broker, "online": live, "status": _status if live else {},
                "result": _result if time.monotonic() - _result_at < RESULT_S else None}


def log_lines():
    """The last [time or None, line] pairs published, also while the machine is offline."""
    with _lock:
        return list(_log)


def request_shutdown():
    """Ask the machine to power off. False if the request could not be sent."""
    global _result
    with _lock:
        # Never queued for later: a late shutdown would be a surprise.
        if _broker != "connected":
            return False
        _result = None
    # Not retained, so the broker cannot replay it when the machine next starts.
    _client.publish(COMMAND_TOPIC, "shutdown", qos=1, retain=False)
    return True


def upload_step(upload_id, seq, kind, payload, timeout=30):
    """Send one step of an upload and wait for the machine to answer it."""
    key, waiter = (upload_id, seq), [threading.Event(), None]
    with _lock:
        if _broker != "connected":
            return {"ok": False, "message": "Not connected to the MQTT broker"}
        _waiting[key] = waiter
    try:
        _client.publish(f"{UPLOAD_TOPIC}/{upload_id}/{seq}/{kind}", payload, qos=1, retain=False)
        waiter[0].wait(timeout)
    finally:
        with _lock:
            _waiting.pop(key, None)
    return waiter[1] or {"ok": False, "message": "No answer from the machine"}


def read_piece(read_id, name, offset, timeout=15):
    """Ask for part of a file. Returns (True, its bytes) or (False, why not)."""
    key, waiter = (read_id, "read", offset), [threading.Event(), None]
    with _lock:
        if _broker != "connected":
            return False, "Not connected to the MQTT broker"
        _waiting[key] = waiter
    try:
        request = json.dumps({"id": read_id, "name": name, "offset": offset})
        _client.publish(READ_TOPIC, request, qos=1, retain=False)
        waiter[0].wait(timeout)
    finally:
        with _lock:
            _waiting.pop(key, None)
    if waiter[1] is None:
        return False, "No answer from the machine. Its script may need updating."
    ok, payload = waiter[1]
    return ok, payload if ok else payload.decode("utf-8", "replace")[:200]


def files():
    with _lock:
        return _files


def _set_broker(state):
    global _broker
    with _lock:
        _broker = state


def start():
    global _client
    host = os.environ.get("MQTT_HOST")
    if not host:
        return
    import paho.mqtt.client as mqtt

    # paho-mqtt 2.x passes reason objects; 1.x (what Alpine ships) passes numbers.
    def on_connect(client, userdata, flags, reason, properties=None):
        if reason != 0:
            print(f"MQTT broker refused the connection: {reason}", flush=True)
            _set_broker("refused")
            return
        print("Connected to the MQTT broker", flush=True)
        _set_broker("connected")
        client.subscribe([(ONLINE_TOPIC, 0), (STATUS_TOPIC, 0), (LOG_TOPIC, 0), (FILES_TOPIC, 0), (RESULT_TOPIC, 0), (UPLOAD_RESULT_TOPIC, 1), (READ_RESULT_TOPIC + "/#", 1)])

    def on_disconnect(client, userdata, *args):
        reason = args[0] if len(args) == 1 else args[1]  # 1.x: (rc), 2.x: (flags, reason, properties)
        if reason == 0:
            return
        print(f"Lost the MQTT broker: {reason}", flush=True)
        with _lock:
            refused = _broker == "refused"
        if not refused:
            _set_broker("connecting")

    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    else:
        client = mqtt.Client()
    _client = client
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = lambda c, u, m: handle(m.topic, m.payload)
    if os.environ.get("MQTT_USER"):
        client.username_pw_set(os.environ["MQTT_USER"], os.environ.get("MQTT_PASS"))
    _set_broker("connecting")
    client.connect_async(host, int(os.environ.get("MQTT_PORT") or 1883))
    client.loop_start()  # retries until the broker is reachable
