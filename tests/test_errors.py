"""Tests for failed commands: library exceptions and untouched cached state."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from govee_local_api import GoveeError, GoveeNotConnectedError
from govee_local_api.controller import GoveeController, _Endpoint
from govee_local_api.device import GoveeDevice
from govee_local_api.light_capabilities import BASIC_CAPABILITIES


def _controller() -> GoveeController:
    return GoveeController(loop=Mock(), listening_addresses=["192.168.1.100"])


def _transport(closing: bool = False) -> Mock:
    transport = Mock()
    transport.is_closing.return_value = closing
    return transport


def _attach(controller: GoveeController, transport: Mock) -> None:
    controller._endpoints = [
        _Endpoint("192.168.1.100", None, transport, Mock())  # type: ignore[arg-type]
    ]


def _device(controller: GoveeController) -> GoveeDevice:
    return GoveeDevice(controller, "192.168.1.50", "AA:BB", "H6001", BASIC_CAPABILITIES)


def test_hierarchy() -> None:
    assert issubclass(GoveeNotConnectedError, GoveeError)


def test_no_endpoints_raises_not_connected() -> None:
    device = _device(_controller())
    with pytest.raises(GoveeNotConnectedError):
        asyncio.run(device.turn_on())
    assert device.on is False


def test_closed_transport_raises_not_connected() -> None:
    controller = _controller()
    _attach(controller, _transport(closing=True))
    device = _device(controller)
    with pytest.raises(GoveeNotConnectedError):
        asyncio.run(device.set_brightness(50))
    assert device.brightness == 0


def test_oserror_is_wrapped_and_state_untouched() -> None:
    controller = _controller()
    transport = _transport()
    transport.sendto.side_effect = OSError("network unreachable")
    _attach(controller, transport)
    device = _device(controller)
    with pytest.raises(GoveeError) as exc_info:
        asyncio.run(device.turn_on())
    assert isinstance(exc_info.value.__cause__, OSError)
    assert device.on is False


@pytest.mark.parametrize(
    "call",
    [
        lambda d: d.turn_on(),
        lambda d: d.turn_off(),
        lambda d: d.set_brightness(10),
        lambda d: d.set_rgb_color(1, 2, 3),
        lambda d: d.set_temperature(4000),
        lambda d: d.send_raw_command("3301"),
    ],
)
def test_every_command_raises_without_transport(call) -> None:
    device = _device(_controller())
    with pytest.raises(GoveeError):
        asyncio.run(call(device))
    assert device.rgb_color == (0, 0, 0)
    assert device.temperature_color == 0


def test_state_updates_after_successful_send() -> None:
    controller = _controller()
    _attach(controller, _transport())
    device = _device(controller)
    asyncio.run(device.turn_on())
    assert device.on is True


def test_send_update_message_to_sends_one_status_request_without_timer() -> None:
    controller = _controller()
    transport = _transport()
    _attach(controller, transport)
    device = _device(controller)
    controller._update_enabled = True

    device.request_status()
    controller.send_update_message_to(device)

    assert transport.sendto.call_count == 2
    data, addr = transport.sendto.call_args.args
    assert b"devStatus" in data
    assert addr == ("192.168.1.50", controller._device_command_port)
    assert controller._update_handle is None
    controller._loop.call_later.assert_not_called()  # type: ignore[attr-defined]


def test_send_update_message_to_raises_without_transport() -> None:
    controller = _controller()
    with pytest.raises(GoveeNotConnectedError):
        controller.send_update_message_to(_device(controller))
