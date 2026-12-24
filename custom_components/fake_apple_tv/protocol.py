"""Apple TV Companion protocol server (no Home Assistant imports, so it is testable alone)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from pyatv.protocols.companion import HidCommand, SystemStatus
from pyatv.protocols.companion.connection import FrameType
from pyatv.protocols.companion.server_auth import (
    CompanionServerAuth,
    generate_keys,
    new_server_session,
)
from pyatv.auth.hap_tlv8 import read_tlv
from pyatv.support import chacha20, opack

try:
    from . import opack_flex
except ImportError:  # standalone testing
    import opack_flex

_LOGGER = logging.getLogger(__name__)

AUTH_FRAMES = {FrameType.PS_Start, FrameType.PS_Next, FrameType.PV_Start, FrameType.PV_Next}
QUIET_REQUESTS = {
    "_touchStop", "_tiStop", "_sessionStop", "_hidT", "TVRCSessionStop", "FetchSiriStatus",
    "FetchSiriRemoteInfo", "FetchSupportedActionsEvent", "FetchCurrentNowPlayingInfoEvent",
    "FetchCurrentTopShelfItemsEvent", "PublishPresenceEvent", "SwitchActiveUserAccountEvent",
}


class CompanionProtocol(CompanionServerAuth, asyncio.Protocol):
    """One client connection to the fake Apple TV."""

    MEDIA_FLAGS = 0x0100  # volume capability
    AWAKE = SystemStatus.Awake.value
    ASLEEP = SystemStatus.Asleep.value
    SWIPE_STEP = 140  # pad units (0-1000) of travel per arrow press
    TAP_MAX_MOVE = 40  # below this total travel a short touch is a tap
    TAP_MAX_SECS = 0.5

    def __init__(self, name: str, pin: str, uid: str, seed: bytes, on_button: Callable[[str], None]) -> None:
        super().__init__(name, unique_id=uid)
        # Per-device identity so several fake TVs do not collide on the phone.
        self.keys = generate_keys(seed)
        self.session, self.salt = new_server_session(self.keys, pin)
        self.on_button = on_button
        self.device_name = name
        self.uid = uid
        self.mac = bytes((seed[16] & 0xFE | 0x02, *seed[17:22]))
        self.buffer = b""
        self.chacha = None
        self.transport = None
        self.down: dict[HidCommand, float] = {}
        self.touch: dict | None = None
        self.peer = "?"
        self.seen: list[str] = []
        self.session_started = False
        self.alive = False  # True from connection_made until connection_lost
        self.model: str | None = None  # the phone's device model, from its system info
        self.level_fn: Callable[[], int] = lambda: logging.DEBUG  # the controller swaps in the per-TV switch
        self._kick = None

    def _log(self, msg: str, *args) -> None:
        """Connection and handshake lines: DEBUG normally, INFO when the TV's verbose switch is on."""
        level_fn = getattr(self, "level_fn", None)  # absent when a test builds the object without __init__
        _LOGGER.log(level_fn() if level_fn else logging.DEBUG, msg, *args)

    # --- transport ---------------------------------------------------------
    def connection_made(self, transport) -> None:
        self.transport = transport
        self.alive = True
        peer = transport.get_extra_info("peername")
        self.peer = peer[0] if peer else "?"
        self.seen: list[str] = []
        self._log("[%s] connected", self.peer)

    KICK_AFTER_VERIFY = 3.0  # a real remote sends _sessionStart within milliseconds
    KICK_AFTER_PROBE = 1.0  # background probes (xid has the high bit) never start a session

    def _schedule_kick(self, delay: float) -> None:
        if self._kick is not None:
            self._kick.cancel()
        self._kick = asyncio.get_running_loop().call_later(delay, self._kick_if_idle)

    def _kick_if_idle(self) -> None:
        if not self.session_started and self.transport is not None:
            self._log("[%s] closing idle connection (no session started)", self.peer)
            self.transport.close()

    def connection_lost(self, exc) -> None:
        self.alive = False
        if self._kick is not None:
            self._kick.cancel()
        self._log("[%s] disconnected (%s); handshake: %s", getattr(self, "peer", "?"),
                     exc or "closed", " > ".join(s.split(" ")[0] for s in self.seen[-14:]))

    def _note(self, label: str) -> None:
        """Remember the last few handshake steps; log the first ones so a failing client is visible."""
        self.seen.append(label)
        if len(self.seen) <= 24:
            self._log("[%s] %s", self.peer, label)

    def enable_encryption(self, output_key, input_key) -> None:
        self._note("encryption on")
        self._schedule_kick(self.KICK_AFTER_VERIFY)
        self.chacha = chacha20.Chacha20Cipher(output_key, input_key, nonce_length=12)

    def has_paired(self) -> None:
        _LOGGER.info("a device completed pairing")

    def send_to_client(self, frame_type, data) -> None:
        if frame_type in AUTH_FRAMES:
            self._note(f"-> {frame_type.name}")
        elif len(self.seen) < 14 and isinstance(data, dict):
            self._note(f"-> {data.get('_i')} t={data.get('_t')} x={data.get('_x')}")
        payload = opack_flex.pack(data)
        header = bytes([frame_type.value]) + (len(payload) + (16 if self.chacha else 0)).to_bytes(3, "big")
        if self.chacha:
            payload = self.chacha.encrypt(payload, aad=header)
        if self.transport:
            self.transport.write(header + payload)

    def data_received(self, data) -> None:
        self.buffer += data
        while len(self.buffer) >= 4:
            total = 4 + int.from_bytes(self.buffer[1:4], "big")
            if len(self.buffer) < total:
                return
            header, body, self.buffer = self.buffer[:4], self.buffer[4:total], self.buffer[total:]
            try:
                frame_type = FrameType(header[0])
                if frame_type == FrameType.NoOp:
                    continue  # keepalive: not encrypted
                if self.chacha and frame_type == FrameType.E_OPACK:  # only E_OPACK is encrypted
                    body = self.chacha.decrypt(body, aad=header)
                try:
                    if body:
                        msg, rule = opack_flex.decode(body)
                        if rule != "containers+dedupe":
                            self._note(f"opack rule {rule}")
                    else:
                        msg = {}
                except ValueError as err:
                    self._note(f"undecodable frame 0x{header[0]:02x} ({err}) {body[:300].hex()}")
                    continue
                if frame_type in AUTH_FRAMES:
                    try:
                        tlv = read_tlv(msg["_pd"])
                        tags = ",".join(f"{getattr(k, 'name', k)}" + (f"={v.hex()}" if len(v) <= 2 else f"[{len(v)}]")
                                        for k, v in tlv.items())
                    except Exception:  # noqa: BLE001
                        tags = "?"
                    extra = {k: v for k, v in msg.items() if k != "_pd"}
                    self._note(f"{frame_type.name} <{tags}> {extra}")
                    self.handle_auth_frame(frame_type, msg)
                else:
                    self.handle_message(msg)
            except Exception:  # noqa: BLE001 - a bad frame must not kill the connection
                _LOGGER.exception("failed handling frame type 0x%02x", header[0])

    # --- application messages ---------------------------------------------
    def system_info(self) -> dict:
        """What this Apple TV says about itself in answer to the phone's _systemInfo."""
        mac = ":".join(f"{b:02X}" for b in self.mac)
        return {
            "_sv": "715.2", "_bf": 0, "_cf": 512, "_clFl": 128, "_sf": 256,
            "_i": self.mac.hex(), "_idsID": self.uid.lower().encode(), "_pubID": mac,
            "model": "AppleTV14,1", "name": self.device_name,
        }

    def reply(self, req, content=None) -> None:
        self.send_to_client(FrameType.E_OPACK, {"_c": content or {}, "_rT": 0, "_t": 3,
                                                "_i": req["_i"], "_x": req.get("_x")})

    def event(self, ident, xid, content=None) -> None:
        msg = {"_i": ident, "_t": 1, "_c": content or {}}
        if xid is not None:
            msg["_x"] = xid
        self.send_to_client(FrameType.E_OPACK, msg)

    def push_state(self, xid, names=("MediaControlStatus", "SystemStatus", "TVSystemStatus", "NowPlayingInfo")) -> None:
        for n in names:
            if n == "MediaControlStatus":
                self.event(n, xid, {"MediaControlFlags": self.MEDIA_FLAGS})
            elif n in ("SystemStatus", "TVSystemStatus"):
                self.event(n, xid, {"state": self.AWAKE})
            elif n == "NowPlayingInfo":
                self.event(n, xid)

    def notify_power(self, on: bool) -> None:
        """The player turned on or off: push the TV's real power state to this client."""
        state = self.AWAKE if on else self.ASLEEP
        for name in ("SystemStatus", "TVSystemStatus"):
            self.event(name, None, {"state": state})  # events carry no _x

    def notify_media_control(self) -> None:
        """Volume or mute changed on the TV: refresh the phone's volume HUD."""
        self.event("MediaControlStatus", None, {"MediaControlFlags": self.MEDIA_FLAGS})

    def handle_message(self, msg) -> None:
        if not isinstance(msg, dict):
            return
        if "_i" not in msg and isinstance(msg.get("model"), str):
            # Newer iOS puts the message identifier in "model" instead of "_i".
            msg = {**msg, "_i": msg["model"]}
        if "_i" not in msg:
            self._note(f"unidentified frame, keys={sorted(msg)}")
            return
        ident, content, xid = msg["_i"], msg.get("_c", {}), msg.get("_x")
        if ident not in ("_hidT", "_hidC", "_interest"):
            self._note(f"{ident} t={msg.get('_t')} x={xid} keys={sorted(k for k in msg if isinstance(k, str))}")
        _LOGGER.debug("rx %s t=%s c=%r", ident, msg.get("_t"), content)

        if ident == "_interest":
            for n in content.get("_regEvents", []):
                self.push_state(xid, [n])
            return
        if ident == "_hidT":
            self.handle_touch(content)
            return
        if msg.get("_t") != 2:  # only requests get answers
            return

        if ident == "_hidC":
            self.session_started = True
            self.handle_hid(content)
            self.reply(msg)
        elif ident == "_sessionStart":
            self.session_started = True
            self.reply(msg, {"_sid": 5555})
        elif ident == "TVRCSessionStart":
            self.session_started = True
            self.reply(msg, {"ProtocolVersionKey": content.get("ProtocolVersionKey", "1.2")})
            self.event("MediaControlStatus", xid, {"MediaControlFlags": self.MEDIA_FLAGS})
            self.event("_iMC", xid, {"_mcF": self.MEDIA_FLAGS})
        elif ident in ("_systemInfo", "SystemInfo"):
            peer = (content.get("_siriInfo") or {}).get("peerData", {})
            self.model = str(content.get("model") or peer.get("productType") or "") or None
            self._log("remote connected: %s (%s) from %s", content.get("name") or "?",
                         content.get("model") or peer.get("productType") or "?",
                         self.transport.get_extra_info("peername") if self.transport else "?")
            self._note(f"systemInfo content keys={sorted(k for k in content if isinstance(k, str))}"
                       if isinstance(content, dict) else "systemInfo content?")
            self.reply(msg, self.system_info())
            self.push_state(None, ("SystemStatus", "TVSystemStatus"))
            if isinstance(xid, int) and xid & 0x80000000:
                self._schedule_kick(self.KICK_AFTER_PROBE)
        elif ident == "_touchStart":
            self.reply(msg, {"_i": 1})
        elif ident == "_tiStart":
            self.reply(msg, {"_tiE": False})
        elif ident == "FetchAttentionState":
            self.reply(msg, {"state": self.AWAKE})
        elif ident == "FetchMediaControlStatus":
            self.reply(msg, {"MediaControlFlags": self.MEDIA_FLAGS})
        elif ident == "_mcc":
            if content.get("_mcc") == 5:  # GetVolume
                self.reply(msg, {"_vol": 0.5})
            else:
                self.on_button(f"mediacontrol:{content.get('_mcc')}")
                self.reply(msg)
        elif ident == "_launchApp":
            self.on_button(f"launch:{content.get('_bundleID') or content.get('_urlS')}")
            self.reply(msg)
        else:
            if ident not in QUIET_REQUESTS:
                _LOGGER.debug("unhandled request %s: %r", ident, content)
            self.reply(msg)

    def handle_touch(self, c) -> None:
        phase, x, y = c.get("_tPh"), c.get("_cx", 0), c.get("_cy", 0)
        now = time.monotonic()
        if phase == 1 or self.touch is None:  # begin
            self.touch = {"x": x, "y": y, "ax": 0.0, "ay": 0.0, "t0": now, "travel": 0.0, "fired": False}
            return
        t = self.touch
        dx, dy = x - t["x"], y - t["y"]
        t["x"], t["y"] = x, y
        t["ax"] += dx
        t["ay"] += dy
        t["travel"] += abs(dx) + abs(dy)
        if phase == 4:  # end
            if not t["fired"] and t["travel"] < self.TAP_MAX_MOVE and now - t["t0"] < self.TAP_MAX_SECS:
                self.on_button("Select")
            return
        while max(abs(t["ax"]), abs(t["ay"])) >= self.SWIPE_STEP:
            if abs(t["ax"]) >= abs(t["ay"]):
                name, t["ax"] = ("Right", t["ax"] - self.SWIPE_STEP) if t["ax"] > 0 else ("Left", t["ax"] + self.SWIPE_STEP)
                t["ay"] = 0.0
            else:
                name, t["ay"] = ("Down", t["ay"] - self.SWIPE_STEP) if t["ay"] > 0 else ("Up", t["ay"] + self.SWIPE_STEP)
                t["ax"] = 0.0
            t["fired"] = True
            self.on_button(name)

    LONG_PRESS_SECS = 0.6

    def handle_hid(self, content) -> None:
        code = content.get("_hidC")
        try:
            cmd = HidCommand(code)
        except ValueError:
            self._log("unknown HID code %r (state %r)", code, content.get("_hBtS"))
            return
        state = content.get("_hBtS")
        now = time.monotonic()
        if state == 1:
            self.down[cmd] = now
        elif state in (0, 2):  # 0 = click (or release), 2 = release
            started = self.down.pop(cmd, None)
            long = started is not None and now - started >= self.LONG_PRESS_SECS
            self.on_button(cmd.name + ("Long" if long else ""))


class AirPlayStub(asyncio.Protocol):
    """Answers AirPlay probes with a minimal /info so the phone does not hang."""

    def connection_made(self, transport) -> None:
        self.t = transport

    def data_received(self, data) -> None:
        body = (b'<?xml version="1.0"?><plist version="1.0"><dict><key>model</key>'
                b"<string>AppleTV14,1</string></dict></plist>")
        self.t.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/x-apple-plist+xml\r\nContent-Length: "
                     + str(len(body)).encode() + b"\r\n\r\n" + body)


class MrpProbe(asyncio.Protocol):
    """The MRP advert is needed for discovery; the port itself only logs."""

    def connection_made(self, transport) -> None:
        _LOGGER.debug("MRP connection from %s", transport.get_extra_info("peername"))
