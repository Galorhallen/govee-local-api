import asyncio
import base64
import logging
from unittest.mock import Mock

import pytest

from govee_local_api.controller import GoveeController
from govee_local_api.device import GoveeDevice
from govee_local_api.light_capabilities import (
    GOVEE_LIGHT_CAPABILITIES,
    GoveeLightFeatures,
)
from govee_local_api.music import MUSIC_EFFECTS


def _sent_messages(sku, effect, sensitivity):
    """Start a music mode on a device; return the frames of each message sent."""
    controller = GoveeController.__new__(GoveeController)
    controller._logger = logging.getLogger(__name__)
    controller._send_message = Mock()
    device = GoveeDevice(
        controller, "192.0.2.1", "test-device", sku, GOVEE_LIGHT_CAPABILITIES[sku]
    )
    asyncio.run(device.set_music_mode(effect, sensitivity))
    return [
        [base64.b64decode(frame).hex(" ") for frame in call.args[0].data["command"]]
        for call in controller._send_message.call_args_list
    ]


@pytest.mark.parametrize(
    "effect,frames",
    [
        (
            "music_rhythm",
            ["33 05 0f 04 63 01 00 00 00 00 00 00 00 00 00 00 00 00 00 5f"],
        ),
        (
            "music_energetic",
            ["33 05 0f 00 63 01 ff 00 00 00 00 00 00 00 00 00 00 00 00 a4"],
        ),
        (
            "music_separation",
            [
                "a3 00 01 02 41 32 07 ff 00 00 ff 7f 00 ff ff 00 00 ff 00 54",
                "a3 ff 00 00 ff 00 ff ff 8b 00 ff 02 00 61 00 00 00 00 00 b4",
                "33 05 0f 32 63 00 00 00 00 00 00 00 00 00 00 00 00 00 00 68",
            ],
        ),
    ],
)
def test_mode_is_sent_as_one_message(effect, frames):
    assert _sent_messages("H6076", effect, 99) == [frames]


@pytest.mark.parametrize("sensitivity,sent", [(-1, 0), (0, 0), (99, 99), (100, 99)])
def test_sensitivity_is_clamped(sensitivity, sent):
    ((frame,),) = _sent_messages("H6076", "music_beat", sensitivity)
    assert bytes.fromhex(frame)[4] == sent


def test_only_the_h6076_has_music_modes():
    for sku, capabilities in GOVEE_LIGHT_CAPABILITIES.items():
        expected = MUSIC_EFFECTS if sku == "H6076" else {}
        assert capabilities.music_effects == expected, sku
        has_flag = bool(capabilities.features & GoveeLightFeatures.MUSIC)
        assert has_flag == bool(expected), sku


@pytest.mark.parametrize("sku,effect", [("H6076", "unknown"), ("H6008", "music_beat")])
def test_unavailable_mode_is_logged_and_not_sent(sku, effect, caplog):
    assert _sent_messages(sku, effect, 50) == []
    assert f"Music mode {effect} is not available" in caplog.text
