import asyncio
import base64
import re
from unittest.mock import Mock

import pytest

from govee_local_api.controller import GoveeController
from govee_local_api.device import GoveeDevice
from govee_local_api.light_capabilities import (
    GOVEE_LIGHT_CAPABILITIES,
    GoveeLightCapabilities,
    GoveeLightFeatures,
    GoveeParameterizedScene,
    create_with_capabilities,
)
from govee_local_api.message import (
    H6093SceneMessage,
    PtRealMessage,
    SceneMessages,
)


EMERALD_AURORA_CODE = 8641
EMERALD_AURORA_PARAM = base64.b64decode("SAEbAAEBAgFkAigBAP8AAWQBNwEA/wABHgEyATIyAA==")
EMERALD_AURORA_FRAMES = [
    bytes.fromhex(frame)
    for frame in (
        "a300010258011b00010102016402280100ff0051",
        "a3ff016401370100ff00011e01320132320000dc",
        "330504c1210000000000000000000000000000d2",
    )
]


def _frames(message: PtRealMessage) -> list[bytes]:
    return [
        base64.b64decode(frame) for frame in message.as_dict()["msg"]["data"]["command"]
    ]


def test_h6093_scene_message_matches_hardware_verified_emerald_aurora() -> None:
    message = H6093SceneMessage(EMERALD_AURORA_CODE, EMERALD_AURORA_PARAM)

    assert message.as_dict()["msg"]["cmd"] == "ptReal"
    assert _frames(message) == EMERALD_AURORA_FRAMES


def test_h6093_scene_message_frames_are_20_bytes_with_xor_checksum() -> None:
    for frame in _frames(H6093SceneMessage(8641, EMERALD_AURORA_PARAM)):
        assert len(frame) == 20
        checksum = 0
        for byte in frame[:19]:
            checksum ^= byte
        assert frame[19] == checksum


def test_h6093_scene_message_one_chunk_uses_terminator_index() -> None:
    frames = _frames(H6093SceneMessage(1, b"\x48" + bytes(range(14))))

    assert len(frames) == 2
    assert frames[0][:5] == b"\xa3\xff\x01\x01\x58"
    assert frames[0][5:19] == bytes(range(14))
    assert frames[1][:5] == b"\x33\x05\x04\x01\x00"


@pytest.mark.parametrize(
    ("param_size", "frame_count", "indices"),
    [
        (15, 2, [0x00, 0xFF]),
        (31, 2, [0x00, 0xFF]),
        (32, 3, [0x00, 0x01, 0xFF]),
    ],
)
def test_h6093_scene_message_multi_chunk_boundaries(
    param_size: int, frame_count: int, indices: list[int]
) -> None:
    param = bytes(range(param_size))
    frames = _frames(H6093SceneMessage(0x2B96, b"\x48" + param))

    assert len(frames) == frame_count + 1
    assert [frame[1] for frame in frames[:-1]] == indices
    assert frames[0][2:5] == bytes([1, frame_count, 0x58])
    uploaded = frames[0][5:19] + b"".join(frame[2:19] for frame in frames[1:-1])
    assert uploaded[:param_size] == param
    assert uploaded[param_size:] == bytes(len(uploaded) - param_size)
    assert frames[-1][:5] == b"\x33\x05\x04\x96\x2b"


@pytest.mark.parametrize("scene_code", [-1, 0x10000])
def test_h6093_scene_message_rejects_out_of_range_code(scene_code: int) -> None:
    with pytest.raises(ValueError):
        H6093SceneMessage(scene_code, b"\x48\x01")


@pytest.mark.parametrize("param", [b"", b"\x48", b"\x00\x01"])
def test_h6093_scene_message_rejects_invalid_param(param: bytes) -> None:
    with pytest.raises(ValueError):
        H6093SceneMessage(1, param)


def test_h6093_exposes_48_valid_parameterized_scenes_plus_white_light() -> None:
    capabilities = GOVEE_LIGHT_CAPABILITIES["H6093"]

    assert capabilities.scenes["white_light"] == b"\x63"
    assert len(capabilities.scenes) == 49
    assert len(capabilities.parameterized_scenes) == 48
    assert capabilities.available_scenes == list(capabilities.scenes)
    assert set(capabilities.scenes) == {
        "white_light",
        *capabilities.parameterized_scenes,
    }
    assert capabilities.scenes["emerald_aurora"] == b"\xc1\x21"
    for name, scene in capabilities.parameterized_scenes.items():
        assert capabilities.scenes[name] == scene.code.to_bytes(2, "little")
    assert all(
        re.fullmatch(r"[a-z0-9_-]+", name) for name in capabilities.parameterized_scenes
    )
    codes = [scene.code for scene in capabilities.parameterized_scenes.values()]
    assert len(codes) == len(set(codes))
    assert all(
        scene.param.startswith(b"\x48") and len(scene.param) > 1
        for scene in capabilities.parameterized_scenes.values()
    )


def test_parameterized_scenes_require_the_scene_feature() -> None:
    capabilities = GoveeLightCapabilities(
        GoveeLightFeatures(0),
        parameterized_scenes={
            "emerald_aurora": GoveeParameterizedScene(
                EMERALD_AURORA_CODE, EMERALD_AURORA_PARAM
            )
        },
    )

    assert capabilities.parameterized_scenes == {}


def test_repr_and_str_report_parameterized_scenes() -> None:
    capabilities = GOVEE_LIGHT_CAPABILITIES["H6093"]

    assert "parameterized_scenes=" in repr(capabilities)
    assert "scenes=49" in str(capabilities)
    assert "parameterized_scenes=48" in str(capabilities)


def test_h6093_emerald_aurora_metadata_matches_catalogue() -> None:
    scene = GOVEE_LIGHT_CAPABILITIES["H6093"].parameterized_scenes["emerald_aurora"]

    assert scene == GoveeParameterizedScene(8641, EMERALD_AURORA_PARAM)


def test_parameterized_scenes_default_empty_and_other_models_unchanged() -> None:
    assert create_with_capabilities(True, True, True, 0).parameterized_scenes == {}
    for sku, capabilities in GOVEE_LIGHT_CAPABILITIES.items():
        if sku != "H6093":
            assert capabilities.parameterized_scenes == {}, sku

    assert GOVEE_LIGHT_CAPABILITIES["H3500"].scenes == {
        "sunset": b"\x01",
        "white_light": b"\x63",
    }
    assert GOVEE_LIGHT_CAPABILITIES["H60A0"].scenes["sunrise"] == b"\x01"
    assert GOVEE_LIGHT_CAPABILITIES["H3A53"].scenes["rainbow"] == b"\x16"


def _device(controller: GoveeController, sku: str) -> GoveeDevice:
    return GoveeDevice(
        controller,
        "192.168.1.100",
        "AA:BB:CC:DD:EE:FF",
        sku,
        GOVEE_LIGHT_CAPABILITIES[sku],
    )


def _controller() -> GoveeController:
    controller = GoveeController.__new__(GoveeController)
    controller._send_message = Mock()
    controller._logger = Mock()
    return controller


def _sent_scene(
    controller: GoveeController, device: GoveeDevice, scene: str
) -> PtRealMessage:
    asyncio.run(controller.set_scene(device, scene))
    return controller._send_message.call_args[0][0]  # type: ignore[no-any-return]


def test_controller_dispatches_h6093_parameterized_scene() -> None:
    controller = _controller()

    message = _sent_scene(controller, _device(controller, "H6093"), "emerald_aurora")

    assert isinstance(message, H6093SceneMessage)
    assert _frames(message) == EMERALD_AURORA_FRAMES


def test_controller_keeps_h6093_white_light_on_existing_message() -> None:
    controller = _controller()

    message = _sent_scene(controller, _device(controller, "H6093"), "white_light")

    assert type(message) is SceneMessages
    assert _frames(message) == _frames(SceneMessages(b"\x63"))


def test_controller_keeps_other_models_on_existing_message() -> None:
    controller = _controller()

    message = _sent_scene(controller, _device(controller, "H3500"), "sunset")

    assert type(message) is SceneMessages
    assert _frames(message) == _frames(SceneMessages(b"\x01"))
