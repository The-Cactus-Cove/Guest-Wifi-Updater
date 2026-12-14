# Guest WiFi password rotation

Home Assistant changes the password of the **Cactus Cove** guest SSID for each booking, and locks guests out at checkout.

- **New booking:** two desert/vacation words plus the last 4 digits of the guest's phone, for example `CactusGetaway5555`.
- **Checkout:** a random 32-character password nobody knows. Changing the password makes UniFi re-provision the SSID, which drops every connected guest device.
- The live password is always in `input_text.guest_wifi_password`, for the guest portal and the e-ink display.

## Files

| File | Goes to | What it is |
| --- | --- | --- |
| `guest_wifi.yaml` | `config/packages/guest_wifi.yaml` | Helpers, word list, scripts, seed automation |
| `unifi_wifi_password.py` | `config/scripts/unifi_wifi_password.py` | Talks to the UniFi API. Standard library only, runs inside the HA container. |

## What it creates in Home Assistant

| Entity | Purpose |
| --- | --- |
| `input_text.guest_access_code` | Guest access code, typically the last 4 digits of their phone number. Seeded with `5555` at startup while empty. The booking calendar sync will write it later. |
| `input_text.guest_wifi_password` | Current guest WiFi password. Only updated after UniFi confirms the change. |
| `script.guest_wifi_new_booking_password` | Makes a `Word1Word2####` password and applies it. |
| `script.guest_wifi_checkout_password` | Applies a random password (checkout lockout). |
| `script.guest_wifi_set_password` | The shared step: pushes a password to UniFi, then stores it. Call it directly to set a specific password. |
| `shell_command.unifi_set_guest_wifi_password` | Runs the Python script. |

If UniFi refuses the change, the helper keeps the old password, and you get a Telegram message through `notify.apprise` (rename that action in `guest_wifi.yaml` if yours has a different name).

## Setup

### 1. Create a UniFi API key

1. In UniFi Network, go to **Settings > Control Plane > Integrations** and create an API key named `Home Assistant`.
2. The key acts as the user who creates it, so create it while signed in as an admin who can change WiFi settings.

### 2. Add the settings to `secrets.yaml`

In `config/secrets.yaml`:

```yaml
unifi_host: "192.168.1.1"
unifi_api_key: "paste-the-key-here"
unifi_guest_ssid: "The Cactus Cove"
unifi_verify_tls: false
```

The UCG uses a self-signed certificate, which is why TLS verification is off. The connection stays on the Default VLAN.

### 3. Copy the files and turn on packages

```bash
cd ~/docker/smart-home/homeassistant/config
mkdir -p packages scripts
# copy guest_wifi.yaml to packages/ and unifi_wifi_password.py to scripts/
```

If `configuration.yaml` doesn't already load packages, add:

```yaml
homeassistant:
  packages: !include_dir_named packages
```

### 4. Test the UniFi connection from inside the container

```bash
docker exec -it home-assistant python3 /config/scripts/unifi_wifi_password.py list
docker exec -it home-assistant python3 /config/scripts/unifi_wifi_password.py show
```

`list` should print the four SSIDs. `show` prints the guest SSID's settings with the password hidden. If either fails, the error says why (bad key, can't reach 192.168.1.1, SSID name wrong).

### 5. Restart Home Assistant and try it

1. **Developer tools > YAML > Check configuration**, then restart.
2. Check that `input_text.guest_access_code` shows `5555`.
3. Run **Guest WiFi - new booking password**. `input_text.guest_wifi_password` should change to something like `SaguaroSiesta5555`, and your phone should need the new password to join The Cactus Cove network.
4. Run **Guest WiFi - checkout lockout** and check that a phone on the guest WiFi gets kicked off.

## Notes

- **Guest portal:** read the password with `GET /api/states/input_text.guest_wifi_password` and a long-lived token. After checkout this holds the random lockout password, so the portal should only show it during an active stay.
- **How it talks to UniFi:** the official UniFi Network Integration API (`/proxy/network/integration/v1/.../wifi/broadcasts`). Its update replaces the whole SSID config, so the script reads the current config, changes only the passphrase, and sends it back. Run `show` after a UniFi Network upgrade if anything stops working.
- **Word list:** in `guest_wifi.yaml` under `script.guest_wifi_new_booking_password` > `variables` > `words`. Add or remove words freely; it always picks two different words.
- The HA UniFi Network integration also has a "Regenerate password" button per SSID, but it can't set a chosen password, so this uses the API directly.
