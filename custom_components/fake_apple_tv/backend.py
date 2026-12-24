"""How to send navigation keys to a TV, per Home Assistant integration (brand).

Everything that is not navigation (volume, mute, power, play/pause, inputs, wake-on-LAN) uses the
standard media_player services and works for any brand. Only the D-pad/OK/Back/Home keys need a
brand-specific service, listed here. Add a brand by adding one entry to BACKENDS.
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

# Canonical keys the Apple remote can produce.
NAV_KEYS = ("UP", "DOWN", "LEFT", "RIGHT", "SELECT", "BACK", "HOME", "MENU", "INFO")


@dataclass(frozen=True)
class Backend:
    """One brand's way of receiving a navigation key."""

    label: str
    domain: str
    service: str
    keys: dict[str, str]  # canonical key -> the brand's name for it
    field: str = "command"  # service field that carries the key
    via_remote: bool = False  # send to the device's remote.* entity instead of the media_player
    as_list: bool = False  # remote.send_command wants a list


BACKENDS: dict[str, Backend] = {
    "webostv": Backend(
        "LG webOS", "webostv", "button",
        {"UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT", "SELECT": "ENTER",
         "BACK": "BACK", "HOME": "HOME", "MENU": "MENU", "INFO": "INFO"},
        field="button",
    ),
    "androidtv_remote": Backend(
        "Android TV / Google TV (Remote)", "remote", "send_command",
        {"UP": "DPAD_UP", "DOWN": "DPAD_DOWN", "LEFT": "DPAD_LEFT", "RIGHT": "DPAD_RIGHT",
         "SELECT": "DPAD_CENTER", "BACK": "BACK", "HOME": "HOME", "MENU": "MENU", "INFO": "INFO"},
        via_remote=True, as_list=True,
    ),
    "androidtv": Backend(
        "Android TV (ADB)", "androidtv", "adb_command",
        {"UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT", "SELECT": "ENTER",
         "BACK": "BACK", "HOME": "HOME", "MENU": "MENU"},
    ),
    "samsungtv": Backend(
        "Samsung (Tizen)", "remote", "send_command",
        {"UP": "KEY_UP", "DOWN": "KEY_DOWN", "LEFT": "KEY_LEFT", "RIGHT": "KEY_RIGHT",
         "SELECT": "KEY_ENTER", "BACK": "KEY_RETURN", "HOME": "KEY_HOME", "MENU": "KEY_MENU",
         "INFO": "KEY_INFO"},
        via_remote=True, as_list=True,
    ),
    "bravia": Backend(
        "Sony Bravia", "remote", "send_command",
        {"UP": "Up", "DOWN": "Down", "LEFT": "Left", "RIGHT": "Right", "SELECT": "Confirm",
         "BACK": "Return", "HOME": "Home", "MENU": "Options", "INFO": "Display"},
        via_remote=True, as_list=True,
    ),
    "roku": Backend(
        "Roku", "remote", "send_command",
        {"UP": "up", "DOWN": "down", "LEFT": "left", "RIGHT": "right", "SELECT": "select",
         "BACK": "back", "HOME": "home", "INFO": "info"},
        via_remote=True, as_list=True,
    ),
    # philips_js: remote.send_command принимает имена из протокола Philips InputKey
    # (см. документацию интеграции: CursorUp/CursorDown/CursorLeft/CursorRight/
    # Confirm/Back/Home/Info).
    "philips_js": Backend(
        "Philips TV", "remote", "send_command",
        {"UP": "CursorUp", "DOWN": "CursorDown", "LEFT": "CursorLeft",
         "RIGHT": "CursorRight", "SELECT": "Confirm", "BACK": "Back",
         "HOME": "Home", "INFO": "Info"},
        via_remote=True, as_list=True,
    ),
    # vizio: remote.send_command регистронезависим; принимает нативные имена
    # (up/down/left/right/ok/back/info/menu) и smartcast как пультовую Home
    # (открывает SmartCast Home screen).
    "vizio": Backend(
        "VIZIO SmartCast", "remote", "send_command",
        {"UP": "up", "DOWN": "down", "LEFT": "left", "RIGHT": "right", "SELECT": "ok",
         "BACK": "back", "HOME": "smartcast", "MENU": "menu", "INFO": "info"},
        via_remote=True, as_list=True,
    ),
    # lg_netcast: remote.send_command принимает имена атрибутов LG_COMMAND
    # (pylgnetcast): UP/DOWN/LEFT/RIGHT/OK/HOME_MENU/BACK/QUICK_MENU/
    # PROGRAM_INFORMATION.
    "lg_netcast": Backend(
        "LG Netcast", "remote", "send_command",
        {"UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT", "SELECT": "OK",
         "BACK": "BACK", "HOME": "HOME_MENU", "MENU": "QUICK_MENU",
         "INFO": "PROGRAM_INFORMATION"},
        via_remote=True, as_list=True,
    ),
}


def platform_of(hass: HomeAssistant, entity_id: str) -> str | None:
    """The integration (platform) an entity belongs to."""
    ent = er.async_get(hass).async_get(entity_id)
    return ent.platform if ent else None


def backend_for(hass: HomeAssistant, entity_id: str) -> Backend | None:
    """The key-sending backend for this entity, or None if navigation keys are unsupported."""
    platform = platform_of(hass, entity_id)
    return BACKENDS.get(platform) if platform else None


def remote_entity(hass: HomeAssistant, entity_id: str) -> str | None:
    """The remote.* entity belonging to the same device as this media_player."""
    reg = er.async_get(hass)
    ent = reg.async_get(entity_id)
    if ent is None or ent.device_id is None:
        return None
    for other in er.async_entries_for_device(reg, ent.device_id):
        if other.domain == "remote" and not other.disabled:
            return other.entity_id
    return None


def describe(hass: HomeAssistant, entity_id: str) -> str:
    """Human-readable control method for the diagnostic sensor."""
    backend = backend_for(hass, entity_id)
    if backend is None:
        return f"Basic: volume, power, inputs (no navigation for '{platform_of(hass, entity_id)}')"
    return backend.label


async def async_send_key(hass: HomeAssistant, entity_id: str, key: str) -> bool:
    """Send a canonical navigation key. Returns False if this brand has no way to do it."""
    backend = backend_for(hass, entity_id)
    if backend is None or key not in backend.keys:
        return False
    target = entity_id
    if backend.via_remote:
        target = remote_entity(hass, entity_id)
        if target is None:
            return False
    name = backend.keys[key]
    payload = {"entity_id": target, backend.field: [name] if backend.as_list else name}
    await hass.services.async_call(backend.domain, backend.service, payload, blocking=True)
    return True
