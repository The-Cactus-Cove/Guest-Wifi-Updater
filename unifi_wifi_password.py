#!/usr/bin/env python3
"""Change the passphrase of a UniFi WiFi network (SSID) from Home Assistant.

Uses the official UniFi Network Integration API (UniFi Network 9.x / 10.x / 11.x)
with an API key. Standard library only, so it runs inside the stock
homeassistant/home-assistant container with no extra packages.

Home Assistant calls it through shell_command (see guest_wifi.yaml):

    python3 /config/scripts/unifi_wifi_password.py set "CactusGetaway5555"

Other commands, for setup and testing from a shell inside the container:

    python3 /config/scripts/unifi_wifi_password.py list     # sites and SSIDs
    python3 /config/scripts/unifi_wifi_password.py show     # the guest SSID's settings (passphrase hidden)

Settings are read from /config/secrets.yaml (override the path with
UNIFI_SECRETS_FILE):

    unifi_host: "192.168.1.1"
    unifi_api_key: "..."           # UniFi Network > Settings > Control Plane > Integrations
    unifi_guest_ssid: "Cactus Cove"
    unifi_verify_tls: false         # optional, the UCG uses a self-signed cert
    unifi_site: "default"           # optional, the site's internalReference or name

Exit code 0 means the new passphrase was saved on the controller. Anything else
means it was not, and the reason is on stderr.
"""

import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request

SECRETS_FILE = os.environ.get("UNIFI_SECRETS_FILE", "/config/secrets.yaml")
TIMEOUT = 20


def read_secrets(path):
    """Tiny parser for the flat `key: value` lines we need from secrets.yaml."""
    wanted = {"unifi_host", "unifi_api_key", "unifi_guest_ssid", "unifi_verify_tls", "unifi_site"}
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"^\s*([A-Za-z0-9_]+)\s*:\s*(.*?)\s*$", line)
            if not m or m.group(1) not in wanted:
                continue
            val = m.group(2)
            if val and val[0] in "\"'" and val[-1] == val[0]:
                val = val[1:-1]
            else:
                val = val.split(" #", 1)[0].strip()
            out[m.group(1)] = val
    for key in ("unifi_host", "unifi_api_key", "unifi_guest_ssid"):
        if not out.get(key):
            sys.exit(f"Missing {key} in {path}")
    return out


class Unifi:
    def __init__(self, cfg):
        self.base = f"https://{cfg['unifi_host']}/proxy/network/integration/v1"
        self.key = cfg["unifi_api_key"]
        verify = str(cfg.get("unifi_verify_tls", "false")).lower() in ("true", "yes", "1")
        self.ctx = ssl.create_default_context() if verify else ssl._create_unverified_context()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={
                "X-API-KEY": self.key,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=self.ctx) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")[:500]
            sys.exit(f"UniFi API {method} {path} failed: HTTP {err.code} {detail}")
        except urllib.error.URLError as err:
            sys.exit(f"Can't reach UniFi at {self.base}: {err.reason}")
        return json.loads(raw) if raw else None

    def paged(self, path):
        items, offset = [], 0
        while True:
            page = self.call("GET", f"{path}?offset={offset}&limit=200")
            batch = page.get("data", [])
            items.extend(batch)
            offset += len(batch)
            if not batch or offset >= page.get("totalCount", 0):
                return items

    def site_id(self, wanted):
        sites = self.paged("/sites")
        for site in sites:
            if wanted in (site.get("internalReference"), site.get("name"), site.get("id")):
                return site["id"]
        if len(sites) == 1:
            return sites[0]["id"]
        sys.exit(f"Site {wanted!r} not found. Sites: {[s.get('name') for s in sites]}")

    def broadcast(self, site, ssid):
        for wb in self.paged(f"/sites/{site}/wifi/broadcasts"):
            if wb.get("name") == ssid:
                return self.call("GET", f"/sites/{site}/wifi/broadcasts/{wb['id']}")
        sys.exit(f"SSID {ssid!r} not found on site {site}")


def redact(obj):
    obj = json.loads(json.dumps(obj))
    sec = obj.get("securityConfiguration") or {}
    if "passphrase" in sec:
        sec["passphrase"] = "***"
    return obj


def main(argv):
    if len(argv) < 2 or argv[1] not in ("set", "show", "list"):
        sys.exit(__doc__)
    cfg = read_secrets(SECRETS_FILE)
    api = Unifi(cfg)
    site = api.site_id(cfg.get("unifi_site") or "default")

    if argv[1] == "list":
        for wb in api.paged(f"/sites/{site}/wifi/broadcasts"):
            print(f"{wb.get('name')!r}  id={wb.get('id')}  enabled={wb.get('enabled')}")
        return

    wb = api.broadcast(site, cfg["unifi_guest_ssid"])
    if argv[1] == "show":
        print(json.dumps(redact(wb), indent=2))
        return

    if len(argv) != 3:
        sys.exit("Usage: set <passphrase>")
    passphrase = argv[2]
    if not 8 <= len(passphrase) <= 63 or not passphrase.isascii() or not passphrase.isprintable():
        sys.exit("Passphrase must be 8-63 printable ASCII characters")

    sec = wb.get("securityConfiguration") or {}
    if "passphrase" not in sec and not sec.get("type", "").endswith("_PERSONAL"):
        sys.exit(f"SSID security type {sec.get('type')!r} has no passphrase")

    # The PUT replaces the whole WiFi broadcast, so send back everything the
    # GET returned, minus the read-only fields, with only the passphrase changed.
    wb_id = wb["id"]
    body = {k: v for k, v in wb.items() if k not in ("id", "metadata")}
    body["securityConfiguration"]["passphrase"] = passphrase
    api.call("PUT", f"/sites/{site}/wifi/broadcasts/{wb_id}", body)

    check = api.call("GET", f"/sites/{site}/wifi/broadcasts/{wb_id}")
    stored = (check.get("securityConfiguration") or {}).get("passphrase")
    if stored is not None and stored != passphrase:
        sys.exit("UniFi accepted the change but still reports the old passphrase")
    print(json.dumps({"ok": True, "ssid": wb.get("name")}))


if __name__ == "__main__":
    main(sys.argv)
