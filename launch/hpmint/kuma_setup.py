"""Create or update the BKK monitors in Uptime Kuma on HP Mint.

Idempotent: monitors are matched by name. Existing ones are updated,
missing ones are created. Monitors not in MONITORS are never touched.

Reads KUMA_USER and KUMA_PASS from the environment. Reads the ntfy topic
from /srv/bkk/secrets/ntfy-topic. Writes push URLs to an env file.
Never prints push tokens or credentials.
"""
import argparse
import json
import os
import sys

KUMA_URL = "http://127.0.0.1:3001"
PUSH_BASE = "http://192.168.1.127:3001/api/push/"
NTFY_SERVER = "https://ntfy.sh"
NTFY_NAME = "ntfy BKK"
NTFY_TOPIC_FILE = "/srv/bkk/secrets/ntfy-topic"
PUSH_ENV_HP = "/srv/bkk/secrets/kuma-push.env"
PUSH_ENV_PC_NAME = "kuma-push.env"

# Production runs on the Acer (192.168.1.129). The "Pi ..." names stay: monitors are matched by name.
# Keys: name, type, url or host, interval, notify, plus optional extras.
MONITORS = [
    {"name": "Pi production", "type": "http", "url": "http://192.168.1.129:8000/healthz",
     "interval": 60, "notify": True},
    {"name": "Pi ENVIRO", "type": "http", "url": "http://192.168.1.129:5050/",
     "interval": 60, "notify": True},
    {"name": "PC AI worker", "type": "http", "url": "http://192.168.1.105:8100/",
     "interval": 60, "notify": True, "accepted_statuscodes": ["200-499"]},
    {"name": "Public site", "type": "keyword", "url": "https://bkksmartstreet.com/healthz",
     "keyword": "ok", "interval": 300, "notify": True},
    {"name": "HP Mint test", "type": "http", "url": "http://192.168.1.127:8001/healthz",
     "interval": 60, "notify": False},
    {"name": "DNS router", "type": "dns", "hostname": "bkksmartstreet.com",
     "dns_resolve_server": "192.168.1.1", "interval": 300, "notify": True},
    {"name": "Internet", "type": "ping", "hostname": "1.1.1.1",
     "interval": 120, "notify": True},
    {"name": "BMA site", "type": "http", "url": "http://www.bmatraffic.com/",
     "interval": 600, "notify": True, "accepted_statuscodes": ["200-399"], "maxretries": 0},
    {"name": "Pi backup → NAS", "type": "push", "interval": 93600, "notify": True},
    {"name": "PC pull Pi backup", "type": "push", "interval": 93600, "notify": True},
    {"name": "PC backup → HP Mint", "type": "push", "interval": 93600, "notify": True},
]

# Push monitor name -> env variable name in the push env files.
PUSH_VARS = {
    "Pi backup → NAS": "PUSH_PI_BACKUP",
    "PC pull Pi backup": "PUSH_PC_PULL",
    "PC backup → HP Mint": "PUSH_PC_BACKUP",
}


def plan(existing_names, specs):
    """Split specs into (to_create, to_update) by name."""
    to_create, to_update = [], []
    for spec in specs:
        (to_update if spec["name"] in existing_names else to_create).append(spec)
    return to_create, to_update


def write_env_file(path, values):
    """Write KEY=value lines and set mode 600 where the OS supports it."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for key, value in values.items():
            f.write(f"{key}={value}\n")
    if os.name != "nt":
        os.chmod(path, 0o600)


def ntfy_has_title(poll_text, name):
    """True if any ntfy JSON message title mentions the monitor name."""
    for line in poll_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("event") == "message" and name in str(msg.get("title", "")):
            return True
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--push-env-out", default=None,
                        help="also write the push env file to this path")
    args = parser.parse_args(argv)

    from uptime_kuma_api import UptimeKumaApi, MonitorType  # imported late

    user = os.environ.get("KUMA_USER")
    password = os.environ.get("KUMA_PASS")
    if not user or not password:
        print("KUMA_USER and KUMA_PASS must be set", file=sys.stderr)
        return 2
    with open(NTFY_TOPIC_FILE, encoding="utf-8") as f:
        topic = f.read().strip()

    type_map = {"http": MonitorType.HTTP, "keyword": MonitorType.KEYWORD,
                "dns": MonitorType.DNS, "ping": MonitorType.PING,
                "push": MonitorType.PUSH}

    api = UptimeKumaApi(KUMA_URL)
    api.login(user, password)
    try:
        notif_id = None
        for n in api.get_notifications():
            if n.get("name") == NTFY_NAME:
                notif_id = n["id"]
        if notif_id is None:
            res = api.add_notification(name=NTFY_NAME, type="ntfy",
                                       ntfyserverurl=NTFY_SERVER,
                                       ntfytopic=topic, isDefault=False)
            notif_id = res["id"]

        existing = {m["name"]: m for m in api.get_monitors()}
        to_create, to_update = plan(set(existing), MONITORS)
        created = 0
        for spec in to_create:
            kwargs = {k: v for k, v in spec.items()
                      if k not in ("name", "type", "notify")}
            kwargs["type"] = type_map[spec["type"]]
            kwargs["name"] = spec["name"]
            if spec["notify"]:
                kwargs["notificationIDList"] = {notif_id: True}
            api.add_monitor(**kwargs)
            created += 1
        updated = 0
        for spec in to_update:
            mon = existing[spec["name"]]
            kwargs = {k: v for k, v in spec.items()
                      if k not in ("name", "type", "notify")}
            kwargs["type"] = type_map[spec["type"]]
            kwargs["id"] = mon["id"]
            if spec["notify"]:
                kwargs["notificationIDList"] = {**(mon.get("notificationIDList") or {}), notif_id: True}
            api.edit_monitor(**kwargs)
            updated += 1
        print(f"{created} created, {updated} updated")

        monitors = {m["name"]: m for m in api.get_monitors()}
        push_values = {}
        for name, var in PUSH_VARS.items():
            token = monitors[name]["pushToken"]
            push_values[var] = PUSH_BASE + token
        write_env_file(PUSH_ENV_HP, push_values)
        if args.push_env_out:
            write_env_file(args.push_env_out, {
                "PUSH_PC_PULL": push_values["PUSH_PC_PULL"],
                "PUSH_PC_BACKUP": push_values["PUSH_PC_BACKUP"],
            })
        return 0
    finally:
        api.disconnect()


if __name__ == "__main__":
    sys.exit(main())
