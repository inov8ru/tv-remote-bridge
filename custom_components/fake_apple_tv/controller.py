"""Glue between the fake Apple TV protocol server and Home Assistant."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import socket
import uuid
import weakref
from collections.abc import Callable

from homeassistant.components import network, zeroconf
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pyatv.protocols.companion.server_auth import generate_keys
from zeroconf.asyncio import AsyncServiceInfo

from .const import (
    CONF_ENTITY,
    CONF_INPUTS,
    CONF_NAME,
    CONF_PIN,
    CONF_POWER_BUTTON,
    CONF_VERBOSE,
    CONF_WAKE_METHOD,
    CONF_WAKE_ON_ANY_BUTTON,
    CONF_WOL_BROADCAST,
    CONF_WOL_MAC,
    DEFAULT_BROADCAST,
    POWER_IGNORE,
    POWER_OFF_ONLY,
    POWER_TOGGLE,
    POWER_WAKE_ONLY,
    WAKE_BOTH,
    WAKE_SERVICE,
    WAKE_WOL,
)
from .backend import async_send_key, platform_of
from .protocol import AirPlayStub, CompanionProtocol, MrpProbe

try:
    from homeassistant.helpers.event import async_track_state_change_event
except ImportError:  # standalone testing: conftest.py stubs Home Assistant without helpers.event
    async_track_state_change_event = None

_LOGGER = logging.getLogger(__name__)

NAV = {  # Apple HID name -> canonical navigation key
    "Up": "UP", "Down": "DOWN", "Left": "LEFT", "Right": "RIGHT", "Select": "SELECT",
    "Menu": "BACK", "Home": "HOME", "Guide": "MENU",
}
SERVICES = {  # Apple HID name -> (domain, service): standard for every media_player
    "PlayPause": ("media_player", "media_play_pause"),
    "ChannelIncrement": ("media_player", "media_next_track"),
    "ChannelDecrement": ("media_player", "media_previous_track"),
    "Sleep": ("media_player", "turn_off"),
}
VOLUME_STEP = 0.05  # used when a player has volume_set but no volume_up/down
OFF_STATES = ("off", "unavailable", "standby")


def send_wol(mac: str, broadcast: str = DEFAULT_BROADCAST) -> None:
    """Send a wake-on-LAN magic packet."""
    packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "").replace("-", "")) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for port in (9, 7):
            sock.sendto(packet, (broadcast, port))


class RemoteController:
    """Runs one fake Apple TV for one media_player and forwards its buttons."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.entity_id: str = entry.data[CONF_ENTITY]
        self._servers: list[asyncio.Server] = []
        self._infos: list[AsyncServiceInfo] = []
        self._unsub_state = None  # cancels the entity state subscription from async_start
        self._lock = asyncio.Lock()
        self._zc = None
        self.clients: weakref.WeakSet[CompanionProtocol] = weakref.WeakSet()  # live phone connections

    # --- lifecycle ---------------------------------------------------------
    async def async_start(self) -> None:
        name = self.entry.data[CONF_NAME]
        seed = hashlib.sha256(f"fake-apple-tv:{self.entry.entry_id}".encode()).digest()
        uid = str(uuid.UUID(bytes=seed[:16])).upper()
        mac = ":".join(f"{b:02X}" for b in (seed[16] & 0xFE | 0x02, *seed[17:22]))
        keys = generate_keys(seed)
        loop = self.hass.loop

        def factory() -> CompanionProtocol:
            return self._new_client(name, uid, seed)

        try:
            companion = await loop.create_server(factory, "0.0.0.0", 0)
            airplay = await loop.create_server(AirPlayStub, "0.0.0.0", 0)
            mrp = await loop.create_server(MrpProbe, "0.0.0.0", 0)
        except OSError as err:
            await self.async_stop()
            raise ConfigEntryNotReady(f"cannot open ports: {err}") from err
        self._servers = [companion, airplay, mrp]
        port = lambda srv: srv.sockets[0].getsockname()[1]  # noqa: E731

        ip = await network.async_get_source_ip(self.hass)
        addr = [socket.inet_aton(ip)]
        host = f"fake-atv-{self.entry.entry_id[:8].lower()}.local."
        hx = seed.hex().upper()
        self._infos = [
            AsyncServiceInfo(
                "_companion-link._tcp.local.", f"{name}._companion-link._tcp.local.",
                addresses=addr, port=port(companion), server=host,
                properties={"rpMac": "1", "rpHA": mac.replace(":", ""), "rpHN": hx[:12],
                            "rpVr": "715.2", "rpMd": "AppleTV14,1", "rpFl": "0x36782", "rpBA": mac,
                            "rpAD": hx[12:24], "rpHI": hx[24:36]},
            ),
            AsyncServiceInfo(
                "_mediaremotetv._tcp.local.", f"{name}._mediaremotetv._tcp.local.",
                addresses=addr, port=port(mrp), server=host,
                properties={"Name": name, "UniqueIdentifier": uid.replace("-", ""),
                            "SystemBuildVersion": "22K160", "ModelName": "Apple TV",
                            "AllowPairing": "YES", "LocalAirPlayReceiverPairingIdentity": hx[36:52]},
            ),
            AsyncServiceInfo(
                "_airplay._tcp.local.", f"{name}._airplay._tcp.local.",
                addresses=addr, port=port(airplay), server=host,
                properties={"deviceid": mac, "features": "0x5A7FFFF7,0x1E", "flags": "0x44",
                            "model": "AppleTV14,1", "srcvers": "715.2", "vv": "2", "name": name,
                            "pi": uid.lower(), "pk": keys.auth_pub.hex()},
            ),
        ]
        self._zc = await zeroconf.async_get_async_instance(self.hass)
        try:
            for info in self._infos:
                await self._zc.async_register_service(info)
        except Exception as err:  # noqa: BLE001
            await self.async_stop()
            raise ConfigEntryNotReady(f"cannot advertise '{name}': {err}") from err
        if async_track_state_change_event is not None:
            self._unsub_state = async_track_state_change_event(self.hass, self.entity_id, self._on_state_event)
        _LOGGER.info("'%s' advertised on %s:%d for %s", name, ip, port(companion), self.entity_id)

    def _new_client(self, name: str, uid: str, seed: bytes) -> CompanionProtocol:
        """The protocol object for one phone connection."""
        client = CompanionProtocol(name, self.entry.data[CONF_PIN], uid, seed, self.on_button)
        client.level_fn = self.log_level
        self.clients.add(client)
        return client

    async def async_stop(self) -> None:
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        if self._zc is not None:
            for info in self._infos:
                try:
                    await self._zc.async_unregister_service(info)
                except Exception:  # noqa: BLE001
                    _LOGGER.debug("unregister failed", exc_info=True)
        self._infos = []
        for srv in self._servers:
            srv.close()
            if hasattr(srv, "close_clients"):  # py3.13+: drop open phone connections
                srv.close_clients()
        for srv in self._servers:
            try:
                async with asyncio.timeout(5):
                    await srv.wait_closed()
            except TimeoutError:
                _LOGGER.debug("server close timed out")
        self._servers = []

    def log_level(self) -> int:
        """INFO when this TV's Verbose logging switch is on, else DEBUG. Read at each line, so it applies at once."""
        return logging.INFO if self.entry.options.get(CONF_VERBOSE, False) else logging.DEBUG

    # --- pushing the TV's real state ---------------------------------------
    def _push_live(self, notify: Callable[[CompanionProtocol], None]) -> None:
        """Call notify on every connected client and drop the closed ones from the list."""
        for client in list(self.clients):
            if getattr(client, "alive", False):
                notify(client)
            else:
                self.clients.discard(client)

    def _on_state_event(self, event) -> None:
        """The media_player changed: tell every connected phone what the TV is really doing."""
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if new is None:  # entity removed, not a state change
            return
        old_attrs = old.attributes if old is not None else {}
        was_on = old is not None and old.state not in OFF_STATES
        is_on = new.state not in OFF_STATES
        if is_on != was_on:
            _LOGGER.log(self.log_level(), "%s: pushing power state to the phones (%s)",
                        self.entry.title, "awake" if is_on else "asleep")
            self._push_live(lambda client: client.notify_power(is_on))
        if (new.attributes.get("volume_level") != old_attrs.get("volume_level")
                or new.attributes.get("is_volume_muted") != old_attrs.get("is_volume_muted")):
            _LOGGER.log(self.log_level(), "%s: pushing media control status to the phones", self.entry.title)
            self._push_live(lambda client: client.notify_media_control())

    # --- button handling ---------------------------------------------------
    def on_button(self, name: str) -> None:
        _LOGGER.log(self.log_level(), "%s: button %s", self.entry.title, name)
        self.entry.async_create_background_task(self.hass, self._press(name), f"fake_atv_press_{name}")

    async def _call(self, domain: str, service: str, data: dict) -> None:
        await self.hass.services.async_call(domain, service, data, blocking=True)

    async def _press(self, name: str) -> None:
        async with self._lock:
            try:
                await self._press_locked(name)
            except HomeAssistantError as err:
                _LOGGER.warning("%s failed: %s", name, err)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("%s failed", name)

    def _opt(self, key: str, default):
        return self.entry.options.get(key, default)

    async def _press_locked(self, name: str) -> None:
        data = {"entity_id": self.entity_id}
        state = self.hass.states.get(self.entity_id)
        is_off = state is None or state.state in OFF_STATES

        if name == "Wake":
            await self._wake()
            return
        if name == "PageDown":  # current iOS Remote: Power button
            await self._power_button(is_off, data)
            return
        if is_off:  # any other button while the TV is off
            if self._opt(CONF_WAKE_ON_ANY_BUTTON, True):
                _LOGGER.log(self.log_level(), "TV is off: waking it (press again once it has booted)")
                await self._wake()
            else:
                _LOGGER.log(self.log_level(), "TV is off: ignoring '%s'", name)
            return

        if name == "HomeLong":  # hold the TV/Home button: next input
            await self._cycle_source(state)
        elif name in ("PageUp", "Siri"):  # current iOS Remote: Mute
            muted = bool(state.attributes.get("is_volume_muted"))
            await self._call("media_player", "volume_mute", {**data, "is_volume_muted": not muted})
        elif name in ("VolumeUp", "VolumeDown"):
            await self._volume(state, up=name == "VolumeUp")
        elif name in NAV:
            if not await async_send_key(self.hass, self.entity_id, NAV[name]):
                _LOGGER.warning("%s: no way to send '%s' to a '%s' TV", self.entry.title, NAV[name],
                                platform_of(self.hass, self.entity_id))
        elif name in SERVICES:
            await self._call(*SERVICES[name], data)
        else:
            _LOGGER.debug("no mapping for %s", name)

    async def _power_button(self, is_off: bool, data: dict) -> None:
        action = self._opt(CONF_POWER_BUTTON, POWER_TOGGLE)
        if action == POWER_IGNORE:
            return
        if is_off:
            if action in (POWER_TOGGLE, POWER_WAKE_ONLY):
                await self._wake()
        elif action in (POWER_TOGGLE, POWER_OFF_ONLY):
            await self._call("media_player", "turn_off", data)

    async def _volume(self, state, up: bool) -> None:
        data = {"entity_id": self.entity_id}
        try:
            await self._call("media_player", "volume_up" if up else "volume_down", data)
        except HomeAssistantError:
            level = state.attributes.get("volume_level")  # player only supports an absolute level
            if level is None:
                raise
            new = min(1.0, max(0.0, level + (VOLUME_STEP if up else -VOLUME_STEP)))
            await self._call("media_player", "volume_set", {**data, "volume_level": new})

    async def _cycle_source(self, state) -> None:
        sources = list(state.attributes.get("source_list") or [])
        current = state.attributes.get("source")
        wanted = set(self.entry.options.get(CONF_INPUTS, []))
        cycle = [s for s in sources if s in wanted] if wanted else sources
        if not cycle:
            _LOGGER.warning("no usable inputs (selected: %s, TV has: %s)", sorted(wanted), sources)
            return
        nxt = cycle[(cycle.index(current) + 1) % len(cycle)] if current in cycle else cycle[0]
        _LOGGER.log(self.log_level(), "input %s -> %s (cycling %s)", current, nxt, cycle)
        await self._call("media_player", "select_source", {"entity_id": self.entity_id, "source": nxt})

    def _macs(self) -> list[str]:
        custom = [m for m in re.split(r"[,\s]+", self._opt(CONF_WOL_MAC, "")) if m]
        if custom:
            return custom
        ent = er.async_get(self.hass).async_get(self.entity_id)
        if ent is None or ent.device_id is None:
            return []
        dev = dr.async_get(self.hass).async_get(ent.device_id)
        if dev is None:
            return []
        return [m for kind, m in dev.connections if kind == dr.CONNECTION_NETWORK_MAC]

    async def _wake(self) -> None:
        method = self._opt(CONF_WAKE_METHOD, WAKE_BOTH)
        if method in (WAKE_BOTH, WAKE_WOL):
            macs = self._macs()
            broadcast = self._opt(CONF_WOL_BROADCAST, "") or DEFAULT_BROADCAST
            for mac in macs:
                send_wol(mac, broadcast)
            _LOGGER.log(self.log_level(), "wake-on-LAN sent to %s via %s", macs or "(no MAC known)", broadcast)
        if method in (WAKE_BOTH, WAKE_SERVICE):
            try:
                await self._call("media_player", "turn_on", {"entity_id": self.entity_id})
            except HomeAssistantError as err:
                _LOGGER.debug("turn_on: %s", err)
