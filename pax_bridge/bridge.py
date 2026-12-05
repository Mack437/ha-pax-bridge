#!/usr/bin/env python3
"""Pax Bridge: relay Home Assistant Assist utterances to Pax and speak replies.

Flow:
  HA automation -> POST /ask {text}          (queues the utterance, returns an ack)
  Pax watcher   -> GET  /queue?wait=25       (long-poll for pending utterances)
  Pax watcher   -> POST /reply {id, text}    (answer; spoken via HA TTS + notification)
  Pax           -> POST /service {domain, service, data}
                                             (call an allowlisted HA service)
  Pax           -> GET  /state?entity_id=... (read one entity's state)
  Pax           -> GET  /states?domain=...   (list entity states, optionally by domain)

All endpoints except /health require the shared token
(Authorization: Bearer <token> or X-Pax-Token: <token>).
/service only accepts the domain/service pairs in ALLOWED_SERVICES;
everything else (shell_command, homeassistant.restart, hassio, backup,
recorder, ...) is rejected.
"""

import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA_DIR = os.environ.get("PAX_DATA_DIR", "/data")
OPTIONS_PATH = os.path.join(DATA_DIR, "options.json")
QUEUE_PATH = os.path.join(DATA_DIR, "queue.json")
TOKEN_PATH = os.path.join(DATA_DIR, "token.txt")
HA_API_URL = os.environ.get("HA_API_URL", "http://supervisor/core/api").rstrip("/")
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")

ACK_TEXT = "Asking Pax. Give me a moment."


def log(msg):
    print(f"[pax-bridge] {msg}", flush=True)


def load_options():
    try:
        with open(OPTIONS_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


def resolve_token(options):
    token = (options.get("token") or "").strip()
    if token:
        return token
    try:
        with open(TOKEN_PATH) as f:
            saved = f.read().strip()
        if saved:
            return saved
    except Exception:
        pass
    token = secrets.token_hex(16)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(TOKEN_PATH, "w") as f:
        f.write(token)
    log("=" * 60)
    log(f"Generated bridge token: {token}")
    log("Give this token to Pax so the watcher can connect.")
    log("=" * 60)
    return token


class Queue:
    def __init__(self):
        self.lock = threading.Lock()
        self.event = threading.Event()
        self.items = []
        self.load()

    def load(self):
        try:
            with open(QUEUE_PATH) as f:
                self.items = json.load(f)
        except Exception:
            self.items = []

    def save(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = QUEUE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.items, f)
        os.replace(tmp, QUEUE_PATH)

    def add(self, text):
        item = {
            "id": uuid.uuid4().hex,
            "text": text,
            "ts": int(time.time()),
            "status": "pending",
            "reply": None,
        }
        with self.lock:
            self.items.append(item)
            self.save()
        self.event.set()
        return item

    def pending(self):
        with self.lock:
            return [dict(i) for i in self.items if i["status"] == "pending"]

    def wait_pending(self, wait_seconds):
        deadline = time.time() + wait_seconds
        while True:
            items = self.pending()
            if items:
                return items
            remaining = deadline - time.time()
            if remaining <= 0:
                return []
            self.event.wait(timeout=remaining)
            self.event.clear()

    def answer(self, item_id, text):
        with self.lock:
            for item in self.items:
                if item["id"] == item_id and item["status"] == "pending":
                    item["status"] = "answered"
                    item["reply"] = text
                    self.save()
                    return dict(item)
        return None


# Services Pax may call through POST /service. Anything not listed here is
# rejected, so the bridge token can never reach shell_command,
# homeassistant.restart/stop, hassio, backup, recorder, or similar.
ALLOWED_SERVICES = {
    "light": {"turn_on", "turn_off", "toggle"},
    "switch": {"turn_on", "turn_off", "toggle"},
    "button": {"press"},
    "input_boolean": {"turn_on", "turn_off", "toggle"},
    "input_number": {"set_value", "increment", "decrement"},
    "input_select": {"select_option", "select_next", "select_previous"},
    "input_text": {"set_value"},
    "input_datetime": {"set_datetime"},
    "scene": {"turn_on"},
    "script": {"turn_on", "turn_off", "toggle"},
    "automation": {"turn_on", "turn_off", "toggle", "trigger"},
    "media_player": {
        "turn_on", "turn_off", "toggle", "play_media", "media_play",
        "media_pause", "media_stop", "media_next_track", "media_previous_track",
        "volume_set", "volume_up", "volume_down", "volume_mute", "select_source",
    },
    "climate": {"set_temperature", "set_hvac_mode", "set_fan_mode", "turn_on", "turn_off"},
    "cover": {"open_cover", "close_cover", "stop_cover", "set_cover_position", "toggle"},
    "fan": {"turn_on", "turn_off", "toggle", "set_percentage", "set_preset_mode"},
    "lock": {"lock", "unlock"},
    "alarm_control_panel": {
        "alarm_arm_away", "alarm_arm_home", "alarm_arm_night",
        "alarm_arm_vacation", "alarm_disarm",
    },
    "vacuum": {"start", "stop", "pause", "return_to_base", "toggle", "turn_on", "turn_off"},
    "timer": {"start", "pause", "cancel", "finish"},
    "counter": {"increment", "decrement", "reset", "set_value"},
    "notify": {"send_message"},
    "persistent_notification": {"create", "dismiss"},
    "tts": {"speak"},
    "homeassistant": {"turn_on", "turn_off", "toggle"},
}

# Domains whose service calls must name entities of that same domain.
ENTITY_DOMAINS = {
    "light", "switch", "button", "input_boolean", "input_number",
    "input_select", "input_text", "input_datetime", "scene", "script",
    "automation", "media_player", "climate", "cover", "fan", "lock",
    "alarm_control_panel", "vacuum", "timer", "counter",
}


def ha_request(method, path, data=None):
    """Call the HA core API through the Supervisor proxy.

    Returns (http_status, parsed_json_or_text). Status 0 means the
    request never completed (no token, network error, ...).
    """
    if not SUPERVISOR_TOKEN:
        log("No SUPERVISOR_TOKEN; cannot reach HA API.")
        return 0, {"error": "no supervisor token"}
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(
        f"{HA_API_URL}{path}",
        data=body,
        headers={
            "Authorization": f"Bearer {SUPERVISOR_TOKEN}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            try:
                return resp.status, json.loads(raw or b"{}")
            except Exception:
                return resp.status, raw.decode(errors="replace")
    except urllib.error.HTTPError as e:
        raw = e.read() if hasattr(e, "read") else b""
        try:
            return e.code, json.loads(raw or b"{}")
        except Exception:
            return e.code, raw.decode(errors="replace")
    except Exception as e:
        log(f"HA API {method} {path} failed: {e}")
        return 0, {"error": str(e)}


def ha_service(domain, service, data):
    """Call a Home Assistant service through the Supervisor core API proxy."""
    status, _ = ha_request("POST", f"/services/{domain}/{service}", data)
    return 200 <= status < 300


def validate_service_call(domain, service, data):
    """Return an error string, or None when the call is allowed."""
    if domain not in ALLOWED_SERVICES:
        return f"domain not allowed: {domain}"
    if service not in ALLOWED_SERVICES[domain]:
        return f"service not allowed: {domain}.{service}"
    if not isinstance(data, dict):
        return "data must be an object"
    if domain in ENTITY_DOMAINS:
        entity_id = data.get("entity_id")
        if not entity_id:
            return "entity_id required"
        ids = entity_id if isinstance(entity_id, list) else [entity_id]
        for eid in ids:
            if not isinstance(eid, str) or not eid.startswith(domain + "."):
                return f"entity_id domain mismatch: {eid}"
    if domain == "homeassistant":
        entity_id = data.get("entity_id")
        if not entity_id:
            return "entity_id required"
    return None


def speak_reply(options, question, reply):
    notify_entity = (options.get("notify_entity") or "").strip()
    tts_entity = (options.get("tts_entity") or "").strip()
    media_player = (options.get("media_player_entity") or "").strip()
    if notify_entity:
        # Alexa announce route: reliable on Echo devices where tts.speak
        # playback fails ("music is not available as a music provider").
        ok = ha_service(
            "notify",
            "send_message",
            {"entity_id": notify_entity, "message": reply},
        )
        log(f"Notify announce {'ok' if ok else 'failed'}")
    elif tts_entity and media_player:
        ok = ha_service(
            "tts",
            "speak",
            {
                "entity_id": tts_entity,
                "media_player_entity_id": media_player,
                "message": reply,
            },
        )
        log(f"TTS speak {'ok' if ok else 'failed'}")
    else:
        log("No TTS entity/media player configured; notification only.")
    ha_service(
        "persistent_notification",
        "create",
        {
            "title": "Pax",
            "message": f"**You asked:** {question}\n\n**Pax:** {reply}",
            "notification_id": f"pax_bridge_{int(time.time())}",
        },
    )


def make_handler(queue, token, options):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authed(self):
            auth = self.headers.get("Authorization", "")
            if auth == f"Bearer {token}":
                return True
            return self.headers.get("X-Pax-Token", "") == token

        def _body_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                return json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                return {}

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path.startswith("/paxbridge/"):
                path = path[len("/paxbridge"):]
            params = dict(
                p.split("=", 1) if "=" in p else (p, "")
                for p in query.split("&")
                if p
            )
            if path == "/health":
                return self._send(200, {"ok": True, "pending": len(queue.pending())})
            if not self._authed():
                return self._send(401, {"error": "unauthorized"})
            if path == "/queue":
                try:
                    wait = min(float(params.get("wait", "0")), 55)
                except ValueError:
                    wait = 0
                items = queue.wait_pending(wait) if wait > 0 else queue.pending()
                return self._send(200, {"messages": items})
            if path == "/status":
                return self._send(
                    200,
                    {
                        "pending": len(queue.pending()),
                        "total": len(queue.items),
                    },
                )
            if path == "/state":
                entity_id = params.get("entity_id", "")
                if not entity_id or "." not in entity_id:
                    return self._send(400, {"error": "entity_id required"})
                status, result = ha_request("GET", f"/states/{entity_id}")
                if status == 0:
                    return self._send(502, {"error": "ha unreachable"})
                return self._send(status, result if isinstance(result, dict) else {"result": result})
            if path == "/states":
                domain = params.get("domain", "")
                status, result = ha_request("GET", "/states")
                if status == 0 or not isinstance(result, list):
                    return self._send(502, {"error": "ha unreachable"})
                entities = []
                for item in result:
                    eid = item.get("entity_id", "")
                    if domain and not eid.startswith(domain + "."):
                        continue
                    entities.append(
                        {
                            "entity_id": eid,
                            "state": item.get("state"),
                            "name": (item.get("attributes") or {}).get("friendly_name"),
                        }
                    )
                return self._send(200, {"entities": entities})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            path = self.path.partition("?")[0]
            if path.startswith("/paxbridge/"):
                path = path[len("/paxbridge"):]
            if not self._authed():
                return self._send(401, {"error": "unauthorized"})
            data = self._body_json()
            if path == "/ask":
                text = (data.get("text") or "").strip()
                if not text:
                    return self._send(400, {"error": "text required"})
                item = queue.add(text)
                log(f"Queued utterance {item['id'][:8]}: {text[:80]}")
                return self._send(200, {"ok": True, "id": item["id"], "ack": ACK_TEXT})
            if path == "/reply":
                item_id = data.get("id") or ""
                text = (data.get("text") or "").strip()
                if not item_id or not text:
                    return self._send(400, {"error": "id and text required"})
                item = queue.answer(item_id, text)
                if not item:
                    return self._send(404, {"error": "unknown id"})
                log(f"Reply for {item_id[:8]}: {text[:80]}")
                threading.Thread(
                    target=speak_reply, args=(options, item["text"], text), daemon=True
                ).start()
                return self._send(200, {"ok": True})
            if path == "/service":
                domain = (data.get("domain") or "").strip()
                service = (data.get("service") or "").strip()
                svc_data = data.get("data") or {}
                if not domain or not service:
                    return self._send(400, {"error": "domain and service required"})
                error = validate_service_call(domain, service, svc_data)
                if error:
                    log(f"Rejected service call {domain}.{service}: {error}")
                    return self._send(403, {"error": error})
                entity_id = svc_data.get("entity_id", "")
                log(f"Service call {domain}.{service} -> {entity_id}")
                status, result = ha_request(
                    "POST", f"/services/{domain}/{service}", svc_data
                )
                if status == 0:
                    return self._send(502, {"error": "ha unreachable"})
                ok = 200 <= status < 300
                return self._send(
                    200 if ok else status,
                    {"ok": ok, "status": status, "result": result},
                )
            return self._send(404, {"error": "not found"})

    return Handler


def install_integration():
    """Copy the bundled Pax conversation integration into /config.

    Runs at add-on startup when the config volume is mapped. Writes only
    files whose content changed; a Home Assistant restart is needed the
    first time so HA picks the integration up.
    """
    config_dir = os.environ.get("PAX_CONFIG_DIR", "/config")
    src_root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "integration")
    if not os.path.isdir(src_root):
        src_root = "/integration"
    src = os.path.join(src_root, "pax_conversation")
    if not os.path.isdir(src):
        log("Bundled integration not found; skipping install.")
        return
    dest = os.path.join(config_dir, "custom_components", "pax_conversation")
    try:
        os.makedirs(dest, exist_ok=True)
        changed = False
        for name in sorted(os.listdir(src)):
            src_path = os.path.join(src, name)
            if not os.path.isfile(src_path):
                continue
            with open(src_path, "rb") as f:
                data = f.read()
            dest_path = os.path.join(dest, name)
            try:
                with open(dest_path, "rb") as f:
                    if f.read() == data:
                        continue
            except Exception:
                pass
            with open(dest_path, "wb") as f:
                f.write(data)
            changed = True
        if changed:
            log("Installed Pax conversation integration into /config/custom_components (restart HA once to load it).")
        else:
            log("Pax conversation integration already up to date.")
    except Exception as e:
        log(f"Could not install conversation integration: {e}")


def main():
    install_integration()
    options = load_options()
    token = resolve_token(options)
    port = int(options.get("port") or 8791)
    queue = Queue()
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(queue, token, options))
    log(f"Pax Bridge listening on port {port}")
    log(f"TTS entity: {options.get('tts_entity') or '(none)'}")
    log(f"Media player: {options.get('media_player_entity') or '(none)'}")
    log(f"Notify entity: {options.get('notify_entity') or '(none)'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
