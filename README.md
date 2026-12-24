<p align="center">
  <img src="custom_components/fake_apple_tv/brand/icon@2x.png" width="128" alt="TV Remote Bridge icon">
</p>

# TV Remote Bridge for Home Assistant

[![Pollen Code](https://pollencode.com/badge/tv-remote-bridge.svg)](https://pollencode.com/t/tv-remote-bridge)

[![Validate with hassfest](https://github.com/lasharor/tv-remote-bridge/actions/workflows/hassfest.yml/badge.svg)](https://github.com/lasharor/tv-remote-bridge/actions/workflows/hassfest.yml)

[![HACS validation](https://github.com/lasharor/tv-remote-bridge/actions/workflows/hacs.yml/badge.svg)](https://github.com/lasharor/tv-remote-bridge/actions/workflows/hacs.yml)

[![Tests](https://github.com/lasharor/tv-remote-bridge/actions/workflows/tests.yml/badge.svg)](https://github.com/lasharor/tv-remote-bridge/actions/workflows/tests.yml)

[![Open your Home Assistant instance and show this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=lasharor&repository=tv-remote-bridge&category=integration)

Control **any TV in Home Assistant** with the remote that is already on your **iPhone, iPad and Apple Watch**.

TV Remote Bridge makes a TV show up as an Apple TV on your network. You pair your phone or watch with a 4-digit PIN, open the normal Remote in Control Center (or on the Watch), and every button and swipe is forwarded to the TV's `media_player` in Home Assistant. There is no app to install on the phone.

> [!NOTE]
> This is an unofficial project and is not affiliated with Apple or any TV maker. It was developed and tested with an **LG webOS** TV, an **iPhone** and an **Apple Watch** on **Home Assistant 2026.12**. Other TV brands are implemented from their integrations' documentation but are **untested** (see [Supported TVs](#supported-tvs)).

## Features

- **Pair with a PIN** from the iPhone, iPad or Apple Watch Remote. Several TVs can be set up side by side, each with its own name and PIN.
- **Full remote**: D-pad, swipe pad (swipes become arrow presses, a tap is OK), Back, Home, volume, mute, play/pause and power.
- **Input switching**: hold the Home/TV button for half a second to jump to the next input. You choose which inputs are in the cycle.
- **Wake-on-LAN** when the TV is off. Configurable: which MAC address, which broadcast address, what the Power button does, and whether any button wakes the TV.
- **Brand independent core**: volume, mute, power, play/pause, inputs and wake use the standard `media_player` services. Only the navigation keys (arrows, OK, Back, Home) need a per-brand method, and adding a brand is one table entry in [`backend.py`](custom_components/fake_apple_tv/backend.py).
- Runs entirely inside Home Assistant. No cloud, no extra add-on, no extra hardware.

## Requirements

- Home Assistant **2024.11 or newer** (developed and tested on 2026.12; older versions are untested) with the **Zeroconf** and **Network** integrations, which are on by default.
- The phone/watch and Home Assistant on the **same network** (same VLAN). The bridge is found through Bonjour/mDNS, so a guest Wi-Fi or "client isolation" will hide it.
- Home Assistant must be able to open ports and advertise on your LAN: Home Assistant OS and Supervised do this out of the box; for the Container install use host networking.
- A TV with a `media_player` entity in Home Assistant.
- To install from the store: Home Assistant **2026.11 or newer**, which has the store built in as the **Marketplace**, or an older version with [HACS](https://hacs.xyz) installed. Without either, install manually.

## Install

### From the Marketplace / HACS (recommended)

HACS is built into Home Assistant as the **Marketplace** from 2026.11. On older versions it is the separate HACS integration. The same button works on both:

[![Open your Home Assistant instance and show this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=lasharor&repository=tv-remote-bridge&category=integration)

1. Press the button above. Home Assistant opens this repository in the Marketplace (or HACS) and asks you to add it as a custom repository (category **Integration**).
2. **Download** TV Remote Bridge and **restart Home Assistant**.
3. Add your first TV: see [Set up a TV](#set-up-a-tv).

If the button does not work for you, open the Marketplace (or HACS), choose **Custom repositories**, add `https://github.com/lasharor/tv-remote-bridge` with category **Integration**, and download it from there. (You need a [My Home Assistant](https://my.home-assistant.io) link set up once for the buttons to find your instance.)

### Manually

Copy the folder `custom_components/fake_apple_tv` from this repository into your Home Assistant `config/custom_components/` folder and restart Home Assistant.

> The integration's internal ID is `fake_apple_tv` (kept so the folder name matches the domain). The name you see in the UI is **TV Remote Bridge**.

## Set up a TV

1. Go to **Settings → Devices & services → Add integration → TV Remote Bridge.**
2. Pick the TV's **media player**, choose the **name** that will appear on your phone (for example "Living room TV") and a **4-digit PIN**.
3. On the iPhone open **Control Center → Apple TV Remote**, pick the name you chose and enter the PIN. On the Apple Watch open the **Remote** app and do the same.
4. Open the integration → your TV → **Configure** to choose inputs, power behavior and wake-on-LAN settings.

The device page also shows two diagnostic sensors: the **Pairing PIN** (so you can find it later) and the **Control method** (which brand-specific method is used for navigation keys).

If the Remote icon is missing in Control Center, add it under **Settings → Control Center → Apple TV Remote** on the iPhone.

## Using the remote

| On the phone / watch | What it does on the TV |
| --- | --- |
| Swipe on the touch area | Arrow keys (about one press per 140 units of travel) |
| Tap the touch area, or press the center button | OK / Select |
| Back (chevron) | Back |
| TV / Home button, short press | Home |
| TV / Home button, **hold for ~0.6 s** | Switch to the **next input** from your list |
| Volume buttons | Volume up / down |
| Mute (speaker icon) | Toggle mute |
| Power | Configurable, see below |
| Play / Pause | Play / pause |

When the TV is **off**, a button press wakes it (unless you turn that off). Press again once it has booted: the press that woke it is not repeated.

## Settings (Configure)

| Setting | Meaning |
| --- | --- |
| **Inputs for the TV button** | Multi-select built from the TV's live source list. Empty means all of them. The TV must be on for the list to load. |
| **Power button action** | *Toggle* (wake if off, turn off if on, default), *turn off only*, *wake only*, or *do nothing*. |
| **How to wake the TV** | *Wake-on-LAN and the integration's turn on* (default), *wake-on-LAN only*, or *the integration's turn on only*. |
| **Wake the TV when any button is pressed while it is off** | On by default. |
| **Wake-on-LAN MAC address(es)** | Optional. Empty uses the MAC address(es) Home Assistant already knows for the TV. |
| **Wake-on-LAN broadcast address** | Optional. Empty means `255.255.255.255`. Use your subnet broadcast (for example `192.168.1.255`) if the TV does not wake. |

Wake-on-LAN also has to be enabled on the TV itself. The setting is usually called something like "Turn on via Wi-Fi" or "Mobile TV On" and its name and location vary by model.

## Supported TVs

The integration chooses the navigation method from the media player's integration:

| TV | Home Assistant integration | Navigation keys | Status |
| --- | --- | --- | --- |
| LG webOS | `webostv` | `webostv.button` | **Tested** |
| Android TV / Google TV | `androidtv_remote` | `remote.send_command` (`DPAD_*`) | Untested |
| Android TV (ADB) | `androidtv` | `androidtv.adb_command` | Untested |
| Samsung (Tizen) | `samsungtv` | `remote.send_command` (`KEY_*`) | Untested |
| Sony Bravia | `bravia` | `remote.send_command` | Untested |
| Roku | `roku` | `remote.send_command` | Untested |
| Philips | [philips_js](https://www.home-assistant.io/integrations/philips_js/) | `remote.send_command` (`CursorUp`/`Confirm`/…) | Untested |
| VIZIO | [vizio](https://www.home-assistant.io/integrations/vizio/) | `remote.send_command` (`up`/`ok`/`smartcast`…) | Untested |
| LG Netcast | [lg_netcast](https://www.home-assistant.io/integrations/lg_netcast/) | `remote.send_command` (`UP`/`OK`/`HOME_MENU`…) | Untested |
| Anything else | any `media_player` | not available | Volume, mute, power, play/pause, inputs and wake still work |

"Untested" means the key names come from each integration's documentation and have not been tried on real hardware. If one misbehaves, the Home Assistant log names the exact key that failed. Pull requests that fix or add a brand are welcome.

## Troubleshooting

**The TV does not appear on the phone.** Check that the phone and Home Assistant are on the same network, then close and reopen the Remote. Look for a log line like `'Living room TV' advertised on 192.168.x.x` under `custom_components.fake_apple_tv`.

**The Remote shows a spinner.** Look at the integration's log lines. A healthy connection shows the handshake followed by `remote connected: <your phone>`. Idle background connections that iOS opens are closed automatically after about a second; that is expected.

**Pairing asks for the PIN again.** The PIN is on the device page (diagnostic sensor *Pairing PIN*) and at the top of **Configure**.

**Buttons arrive but nothing happens on the TV.** Check the **Control method** sensor. If it says *Basic*, your TV brand has no navigation method yet. If you chose the wrong entity (for example a built-in Chromecast instead of the TV integration's entity), use the integration menu → **Reconfigure** to pick another media player; pairing is kept.

**The TV does not wake.** Enable wake-on-LAN on the TV, then try the broadcast address of your subnet and, if needed, enter the MAC address by hand in **Configure**.

**Verbose logging.** By default the integration logs only start-up and problems. In **Configure**, turn on **Verbose logging** to see every connection, handshake step and button press in the Home Assistant log (at INFO level, no `logger:` change needed); turn it off again afterwards.

**Download diagnostics.** On the device page choose **Download diagnostics** and attach the file to an issue. It lists the integration version, your settings, the control method, the media player's platform, state and attribute *names*, the phones' device models, how many sessions are open and the last handshake steps. The pairing PIN, device, entity and input names, IP and MAC addresses and identifiers are removed.

**More detail.** Add this to `configuration.yaml` and restart to see every protocol message:

```yaml
logger:
  logs:
    custom_components.fake_apple_tv: debug
```

The log contains the names and identifiers of connecting phones; remove them before sharing it.

## How it works

The bridge advertises three Bonjour services (`_companion-link._tcp`, `_mediaremotetv._tcp` and `_airplay._tcp`) so that iOS treats it as an Apple TV. It then speaks the Companion protocol: PIN pairing (HAP/SRP), an encrypted session, and OPACK-encoded messages. Button, touch and media messages are translated into Home Assistant service calls. The protocol notes, including several behaviors of recent iOS versions that are not documented elsewhere, are in [`docs/PROTOCOL.md`](docs/PROTOCOL.md).

## Limitations

- The Companion protocol is undocumented and reverse engineered. An iOS or watchOS update can change behavior.
- Not implemented: Siri/voice, text entry from the phone keyboard, and now-playing artwork. The phone asks for some of these and currently receives an empty answer.
- Only an iPhone and an Apple Watch were tested. iPad and Vision Pro use the same Remote and are expected to work.
- Each TV needs its own port and Bonjour name; the bridge opens random free ports.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

The tests use pyatv's Companion client as a stand-in for an iPhone and do not need Home Assistant. The icon is generated by `tools/make_icon.py`.

## Related projects

- [ha-remote-bridge](https://github.com/jamesb-codes/ha-remote-bridge): a similar idea that exposes presses as Home Assistant events.
- Home Assistant's [HomeKit integration](https://www.home-assistant.io/integrations/homekit/) can expose a TV as a HomeKit television accessory.

## Credits

- [pyatv](https://github.com/postlund/pyatv) provides the Companion pairing and encoding code this project is built on (MIT).
- [atv-core](https://github.com/7ddz8hhpyd-sketch/atv-core) was a useful reference for how recent iOS versions behave: the Mute and Power button codes, background probe connections, and the identifier quirk (MIT).

Apple, Apple TV, Apple Watch, iPhone and iPad are trademarks of Apple Inc. LG, webOS and other brand names belong to their owners. This project uses them only to describe compatibility.

## License

[MIT](LICENSE)
