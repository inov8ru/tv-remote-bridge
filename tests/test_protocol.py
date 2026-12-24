"""Tests for the Companion protocol server and the OPACK decoder.

pyatv's own Companion client plays the part of an iPhone. No Home Assistant is needed.
"""

import asyncio
import hashlib
import importlib
import random
import string
import sys
import time
import types
import uuid
from pathlib import Path
from types import SimpleNamespace

import opack_flex
import protocol
import pyatv
from pyatv.conf import AppleTV, ManualService
from pyatv.const import Protocol
from pyatv.support import opack

# controller.py is loaded the same way test_controller.py loads it: as a package
# module, with the Home Assistant stubs from conftest.py in place.
_PKG = types.ModuleType("fat_under_test")
_PKG.__path__ = [str(Path(__file__).parent.parent / "custom_components" / "fake_apple_tv")]
sys.modules["fat_under_test"] = _PKG
controller = importlib.import_module("fat_under_test.controller")
const = importlib.import_module("fat_under_test.const")


def _identity(label: str):
    seed = hashlib.sha256(label.encode()).digest()
    return seed, str(uuid.UUID(bytes=seed[:16])).upper()


async def _pair_and_press(label: str, pin: str, presses: list[str]):
    seed, uid = _identity(label)
    pressed: list[str] = []
    loop = asyncio.get_running_loop()
    server = await loop.create_server(
        lambda: protocol.CompanionProtocol(label, pin, uid, seed, pressed.append), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    conf = AppleTV("127.0.0.1", label)
    conf.add_service(ManualService("x", Protocol.Companion, port, {}))
    pairing = await pyatv.pair(conf, Protocol.Companion, loop)
    await pairing.begin()
    pairing.pin(int(pin))
    await pairing.finish()
    assert pairing.has_paired
    conf.set_credentials(Protocol.Companion, pairing.service.credentials)
    atv = await pyatv.connect(conf, loop)
    for press in presses:
        await getattr(atv.remote_control, press)()
    await asyncio.sleep(0.3)
    atv.close()
    server.close()
    return pressed, pairing.service.credentials


def test_pair_and_buttons():
    pressed, _ = asyncio.run(_pair_and_press("tv-one", "2468", ["up", "select", "menu"]))
    assert pressed == ["Up", "Select", "Menu"]


def test_two_tvs_have_different_identities():
    _, creds_a = asyncio.run(_pair_and_press("tv-a", "1111", ["up"]))
    _, creds_b = asyncio.run(_pair_and_press("tv-b", "1111", ["up"]))
    assert creds_a != creds_b


def test_wrong_pin_is_rejected():
    seed, uid = _identity("pin")

    async def run():
        loop = asyncio.get_running_loop()
        server = await loop.create_server(
            lambda: protocol.CompanionProtocol("pin", "1234", uid, seed, lambda n: None), "127.0.0.1", 0)
        conf = AppleTV("127.0.0.1", "pin")
        conf.add_service(ManualService("x", Protocol.Companion, server.sockets[0].getsockname()[1], {}))
        pairing = await pyatv.pair(conf, Protocol.Companion, loop)
        await pairing.begin()
        pairing.pin(9999)
        try:
            await pairing.finish()
        except Exception:  # noqa: BLE001
            pass
        server.close()
        return pairing.has_paired

    assert asyncio.run(run()) is False


def _proto():
    p = protocol.CompanionProtocol.__new__(protocol.CompanionProtocol)
    p.pressed = []
    p.on_button = p.pressed.append
    p.down = {}
    p.touch = None
    p.seen = []
    p.peer = "test"
    return p


def test_short_and_long_home_press():
    p = _proto()
    p.handle_hid({"_hidC": 7, "_hBtS": 1})
    p.handle_hid({"_hidC": 7, "_hBtS": 0})
    p.handle_hid({"_hidC": 7, "_hBtS": 1})
    time.sleep(protocol.CompanionProtocol.LONG_PRESS_SECS + 0.1)
    p.handle_hid({"_hidC": 7, "_hBtS": 0})
    assert p.pressed == ["Home", "HomeLong"]


def test_ios26_mute_and_power_codes():
    p = _proto()
    p.handle_hid({"_hidC": 18, "_hBtS": 0})  # mute
    p.handle_hid({"_hidC": 19, "_hBtS": 1})
    p.handle_hid({"_hidC": 19, "_hBtS": 2})  # power
    assert p.pressed == ["PageUp", "PageDown"]


def _swipe(points):
    p = _proto()
    for i, (x, y) in enumerate(points):
        phase = 1 if i == 0 else (4 if i == len(points) - 1 else 2)
        p.handle_touch({"_tPh": phase, "_cx": x, "_cy": y})
    return p.pressed


def test_swipes_become_arrow_presses():
    assert set(_swipe([(147, 597), (364, 494), (683, 451), (942, 442)])) == {"Right"}
    up = _swipe([(500, 800), (500, 650), (500, 500), (500, 350), (500, 300)])
    assert up and set(up) == {"Up"}
    left = _swipe([(900, 500), (750, 500), (600, 500), (450, 500), (400, 500)])
    assert left and set(left) == {"Left"}


def test_tap_selects_and_tiny_drag_does_nothing():
    assert _swipe([(500, 500), (502, 501), (502, 501)]) == ["Select"]
    assert _swipe([(500, 500), (520, 505), (540, 510)]) == []


def test_idle_probe_connection_is_closed_but_a_session_is_kept():
    class Transport:
        closed = False

        def get_extra_info(self, _):
            return ("127.0.0.1", 1)

        def close(self):
            self.closed = True

        def write(self, _):
            pass

    async def run():
        seed, uid = _identity("probe")
        probe = protocol.CompanionProtocol("t", "1234", uid, seed, lambda n: None)
        probe.connection_made(Transport())
        probe.handle_message({"_i": "_systemInfo", "_t": 2, "_x": 3_000_000_000, "_c": {}})
        real = protocol.CompanionProtocol("t", "1234", uid, seed, lambda n: None)
        real.connection_made(Transport())
        real.handle_message({"_i": "_systemInfo", "_t": 2, "_x": 1000, "_c": {}})
        real.handle_message({"_i": "_sessionStart", "_t": 2, "_x": 1001, "_c": {}})
        probe.KICK_AFTER_PROBE = 0.1
        probe._schedule_kick(0.1)
        real._schedule_kick(0.1)
        await asyncio.sleep(0.4)
        return probe.transport.closed, real.transport.closed

    assert asyncio.run(run()) == (True, False)


def test_message_with_identifier_in_model_key_is_still_answered():
    sent = []
    p = _proto()
    p.transport = None
    p.device_name, p.uid, p.mac = "t", "U", bytes(6)
    p.send_to_client = lambda frame, data: sent.append(data)
    p.handle_message({"model": "_systemInfo", "_t": 2, "_x": 7, "_c": {}})
    assert [d["_i"] for d in sent if d["_t"] == 3] == ["_systemInfo"]


def _random_message(rng, depth=0):
    kind = rng.random()
    if depth > 2 or kind < 0.35:
        return rng.choice([rng.randint(0, 100000), "".join(rng.choices(string.ascii_lowercase[:6], k=rng.randint(1, 4))), True, None, b"\x01\x02"])
    if kind < 0.7:
        return {rng.choice(["_i", "_c", "a", "bb", "name"]): _random_message(rng, depth + 1) for _ in range(rng.randint(1, 4))}
    return [_random_message(rng, depth + 1) for _ in range(rng.randint(1, 4))]


def test_opack_encoder_without_back_references_round_trips_everywhere():
    rng = random.Random(1)
    for _ in range(300):
        msg = {"_i": "x", "_c": _random_message(rng), "_x": rng.randint(0, 9)}
        raw = opack_flex.pack(msg)
        assert opack.unpack(raw)[0] == msg  # pyatv's decoder
        assert opack_flex.decode(raw)[0] == msg  # ours, whatever rule it tries first


def test_opack_decoder_understands_pyatv_style_back_references():
    rng = random.Random(2)
    for _ in range(300):
        msg = {"_i": "x", "_c": _random_message(rng), "_x": rng.randint(0, 9)}
        raw = opack.pack(msg)  # uses back-references
        assert opack_flex.unpack_with(raw, "containers+dedupe")[0] == msg


# --- pushing the TV's real state to the phones ---------------------------
#
# controller.RemoteController._on_state_event turns a media_player state change
# into SystemStatus/TVSystemStatus/MediaControlStatus events for every connected
# client and drops the closed ones from its list of live connections.


class _RecordingTransport:
    def __init__(self, sink: list) -> None:
        self.sink = sink

    def get_extra_info(self, _):
        return ("127.0.0.1", 1)

    def write(self, data) -> None:
        self.sink.append(data)


def _recording_client(label: str, sink: list) -> protocol.CompanionProtocol:
    """A full protocol object whose transport collects the written frames."""
    seed, uid = _identity(label)
    client = protocol.CompanionProtocol(label, "1234", uid, seed, lambda n: None)
    client.connection_made(_RecordingTransport(sink))
    return client


def _events(sink: list) -> list[dict]:
    """Decode the event frames (E_OPACK, _t=1) a client wrote."""
    found = []
    for chunk in sink:
        if chunk[0] != protocol.FrameType.E_OPACK.value:
            continue
        msg, _ = opack_flex.decode(chunk[4:])
        if msg.get("_t") == 1:
            found.append(msg)
    return found


def _controller(clients: list) -> "controller.RemoteController":
    """A RemoteController with fake hass/entry holding the given live clients."""
    entry = SimpleNamespace(data={const.CONF_ENTITY: "media_player.tv"}, options={},
                            title="Living room", entry_id="abc12345")
    ctrl_obj = controller.RemoteController(None, entry)
    for client in clients:
        ctrl_obj.clients.add(client)
    return ctrl_obj


def _state(state: str, **attributes) -> SimpleNamespace:
    return SimpleNamespace(state=state, attributes=attributes)


def _state_event(old, new) -> SimpleNamespace:
    return SimpleNamespace(data={"old_state": old, "new_state": new})


def test_power_change_pushes_status_events_to_every_connected_client():
    sink_a, sink_b = [], []
    a = _recording_client("push-a", sink_a)  # strong refs: the WeakSet alone does not keep clients alive
    b = _recording_client("push-b", sink_b)
    ctrl = _controller([a, b])

    ctrl._on_state_event(_state_event(_state("off"), _state("on")))

    for sink in (sink_a, sink_b):
        events = _events(sink)
        assert [e["_i"] for e in events] == ["SystemStatus", "TVSystemStatus"]
        assert all(e["_c"] == {"state": protocol.CompanionProtocol.AWAKE} for e in events)
        assert all("_x" not in e for e in events)  # events carry no _x


def test_turning_off_pushes_the_asleep_state():
    sink = []
    client = _recording_client("push-off", sink)  # strong ref: see test above
    ctrl = _controller([client])

    ctrl._on_state_event(_state_event(_state("on"), _state("off")))

    events = _events(sink)
    assert [e["_i"] for e in events] == ["SystemStatus", "TVSystemStatus"]
    assert all(e["_c"] == {"state": protocol.CompanionProtocol.ASLEEP} for e in events)


def test_volume_and_mute_changes_push_media_control_status():
    sink = []
    client = _recording_client("push-vol", sink)  # strong ref: see test above
    ctrl = _controller([client])
    old = _state("on", volume_level=0.2, is_volume_muted=False)

    ctrl._on_state_event(_state_event(old, _state("on", volume_level=0.7, is_volume_muted=False)))
    ctrl._on_state_event(_state_event(_state("on", volume_level=0.7, is_volume_muted=False),
                                      _state("on", volume_level=0.7, is_volume_muted=True)))

    events = _events(sink)
    assert [e["_i"] for e in events] == ["MediaControlStatus", "MediaControlStatus"]
    assert all(e["_c"] == {"MediaControlFlags": protocol.CompanionProtocol.MEDIA_FLAGS} for e in events)
    assert all("_x" not in e for e in events)


def test_changes_that_do_not_affect_the_phone_push_nothing():
    sink = []
    client = _recording_client("push-none", sink)  # strong ref: see test above
    ctrl = _controller([client])
    same = _state("on", volume_level=0.4, is_volume_muted=False)

    ctrl._on_state_event(_state_event(same, _state("on", volume_level=0.4, is_volume_muted=False, source="HDMI")))
    ctrl._on_state_event(_state_event(same, same))

    assert _events(sink) == []


def test_disconnected_client_is_dropped_and_receives_nothing():
    sink_a, sink_b = [], []
    a = _recording_client("push-drop-a", sink_a)
    b = _recording_client("push-drop-b", sink_b)
    ctrl = _controller([a, b])
    a.connection_lost(None)  # the phone closed its connection
    old = _state("on", volume_level=0.1)
    new = _state("on", volume_level=0.9)

    ctrl._on_state_event(_state_event(old, new))

    assert _events(sink_a) == []
    assert [e["_i"] for e in _events(sink_b)] == ["MediaControlStatus"]
    assert a not in ctrl.clients
    assert b in ctrl.clients
