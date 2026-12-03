from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from .ble import SegmentState, ble_address
from .light_capabilities import (
    DEFAULT_TEMPERATURE_RANGE,
    GoveeLightCapabilities,
    GoveeTemperatureRange,
    ON_OFF_CAPABILITIES,
)
from .message import DevStatusResponse

if TYPE_CHECKING:
    from .controller import GoveeController


class GoveeSegment:
    def __init__(
        self, is_on: bool, color: tuple[int, int, int], brightness: int = 100
    ) -> None:
        self.is_on = is_on
        self.color = color
        self.brightness = brightness

    def as_dict(self) -> dict[str, Any]:
        return {"is_on": self.is_on, "color": self.color, "brightness": self.brightness}

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, GoveeSegment):
            return NotImplemented
        return (self.is_on, self.color, self.brightness) == (
            other.is_on,
            other.color,
            other.brightness,
        )

    __hash__ = None  # type: ignore[assignment]  # mutable, compared by value

    def __str__(self) -> str:
        return (
            f"<GoveeSegment is_on={self.is_on}, color={self.color}, "
            f"brightness={self.brightness}>"
        )


class GoveeDevice:
    def __init__(
        self,
        controller: GoveeController,
        ip: str,
        fingerprint: str,
        sku: str,
        capabilities: GoveeLightCapabilities = ON_OFF_CAPABILITIES,
    ) -> None:
        self._controller = controller
        self._fingerprint = fingerprint
        self._sku = sku
        self._ip = ip
        self._lastseen: datetime = datetime.now(timezone.utc)
        self._capabilities: GoveeLightCapabilities = capabilities

        self._is_on: bool = False
        self._rgb_color = (0, 0, 0)
        self._temperature_color = 0
        self._brightness = 0
        self._transport: asyncio.DatagramTransport | None = None
        self._update_callback: Callable[[GoveeDevice], None] | None = None
        self.is_manual: bool = False
        # Read over BLE (``ble`` extra); None until read, or while the
        # light is in a mode where per-segment colours don't apply.
        self._segments: list[GoveeSegment] | None = None
        self._segments_updated: datetime | None = None
        # Last devStatus request sent by this controller and last reply:
        # BLE reads only target lights this controller is polling and that
        # answer. Replies alone aren't enough: other LAN clients' polls
        # produce replies every listener receives.
        self._status_requested: datetime | None = None
        self._status_updated: datetime | None = None

    @property
    def controller(self) -> GoveeController:
        return self._controller

    @property
    def transport(self) -> asyncio.DatagramTransport | None:
        return self._transport

    def update_transport(self, transport: asyncio.DatagramTransport) -> None:
        self._transport = transport

    @property
    def capabilities(self) -> GoveeLightCapabilities:
        return self._capabilities

    @property
    def ip(self) -> str:
        return self._ip

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    @property
    def sku(self) -> str:
        return self._sku

    @property
    def lastseen(self) -> datetime:
        return self._lastseen

    @property
    def on(self) -> bool:
        return self._is_on

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        return self._rgb_color

    @property
    def brightness(self) -> int:
        return self._brightness

    @property
    def temperature_color(self) -> int:
        return self._temperature_color

    @property
    def temperature_range(self) -> GoveeTemperatureRange:
        """Kelvin range this device model accepts for white light."""
        if self._capabilities is None:
            return DEFAULT_TEMPERATURE_RANGE
        return self._capabilities.temperature_range

    @property
    def ble_address(self) -> str:
        """Bluetooth address, derived from the fingerprint (its last 6 bytes)."""
        return ble_address(self._fingerprint)

    @property
    def segments(self) -> list[GoveeSegment] | None:
        """Per-segment state read over BLE, ordered like the segment indexes
        (segment 1 first).

        ``None`` when unknown: BLE segment reads are off or haven't succeeded
        yet, or the light is in a mode (scene, music, DIY) where segment
        colours don't apply. After a failed read the last value is kept;
        :attr:`segments_updated` tells how fresh it is.

        Segments follow the light's power: while the LAN status reports it
        off, every segment reports ``is_on=False`` (colour and brightness
        keep their last read values) and turns back on with the light.
        """
        if self._segments is None:
            return None
        return [
            GoveeSegment(
                segment.is_on and self._is_on, segment.color, segment.brightness
            )
            for segment in self._segments
        ]

    @property
    def segments_updated(self) -> datetime | None:
        """When :attr:`segments` was last confirmed over BLE."""
        return self._segments_updated

    @property
    def status_updated(self) -> datetime | None:
        """When the last LAN status (``devStatus``) reply arrived."""
        return self._status_updated

    @property
    def has_current_status(self) -> bool:
        """True while this controller polls the light's LAN status and it
        answers: a ``devStatus`` request was sent and a reply arrived, both
        within the controller's evict interval.

        Scan replies don't count (unlike :attr:`is_connected`), and neither
        do replies to another LAN client's polls on their own: Govee lights
        answer on a multicast group every listener receives.
        """
        if self._status_requested is None or self._status_updated is None:
            return False
        threshold = getattr(self._controller, "evict_interval", 30)
        now = datetime.now(timezone.utc)
        return (now - self._status_requested).total_seconds() < threshold and (
            now - self._status_updated
        ).total_seconds() < threshold

    def mark_status_requested(self) -> None:
        """Record that the controller just sent this light a status request."""
        self._status_requested = datetime.now(timezone.utc)

    @property
    def update_callback(self) -> Callable[[GoveeDevice], None] | None:
        return self._update_callback

    @property
    def is_connected(self) -> bool:
        """Return True if the device has been seen within the controller's
        evict interval, so "connected" and "evicted" can't contradict each
        other when a custom interval is configured."""
        threshold = getattr(self._controller, "evict_interval", 30)
        return (datetime.now(timezone.utc) - self._lastseen).total_seconds() < threshold

    def set_update_callback(
        self, callback: Callable[[GoveeDevice], None] | None
    ) -> Callable[[GoveeDevice], None] | None:
        old_callback = self._update_callback
        self._update_callback = callback
        return old_callback

    async def turn_on(self) -> None:
        await self._controller.turn_on_off(self, True)
        self._is_on = True

    async def set_segment_rgb_color(
        self, segment: int, red: int, green: int, blue: int
    ) -> None:
        rgb: tuple[int, int, int] = (red, green, blue)
        await self._controller.set_segment_rgb_color(self, segment, rgb)
        self._set_cached_segment(segment, rgb)

    async def turn_segment_off(self, segment: int) -> None:
        await self._controller.set_segment_rgb_color(self, segment, (0, 0, 0))
        self._set_cached_segment(segment, (0, 0, 0))

    def _set_cached_segment(self, segment: int, rgb: tuple[int, int, int]) -> None:
        """Optimistically apply a segment write; the next BLE read confirms it."""
        if self._segments is not None and 1 <= segment <= len(self._segments):
            current = self._segments[segment - 1]
            self._segments[segment - 1] = GoveeSegment(
                rgb != (0, 0, 0), rgb, current.brightness
            )

    async def turn_off(self) -> None:
        await self._controller.turn_on_off(self, False)
        self._is_on = False

    async def set_brightness(self, value: int) -> None:
        await self._controller.set_brightness(self, value)
        self._brightness = value

    async def set_rgb_color(self, red: int, green: int, blue: int) -> None:
        rgb = (red, green, blue)
        await self._controller.set_color(self, rgb=rgb, temperature=None)
        self._rgb_color = rgb
        self._temperature_color = 0

    async def set_temperature(self, temperature: int) -> None:
        await self._controller.set_color(self, temperature=temperature, rgb=None)
        self._temperature_color = temperature

    async def set_scene(self, scene: str) -> None:
        await self._controller.set_scene(self, scene)

    async def set_scene_code(self, scene_code: int, scene_param: bytes = b"") -> None:
        await self._controller.set_scene_code(self, scene_code, scene_param)

    async def send_raw_command(self, command: str) -> None:
        await self._controller.send_raw_command(self, command)

    def update(self, message: DevStatusResponse) -> None:
        self._is_on = message.is_on
        self._brightness = message.brightness
        self._rgb_color = message.color
        self._temperature_color = message.color_temperature
        self.update_lastseen()
        self._status_updated = self._lastseen
        if self._update_callback and callable(self._update_callback):
            self._update_callback(self)

    def _apply_segments(self, segments: list[SegmentState] | None) -> None:
        """Store a BLE segment read; notify the update callback on change."""
        decoded = (
            None
            if segments is None
            else [
                GoveeSegment(brightness > 0, color, brightness)
                for brightness, color in segments
            ]
        )
        self._segments_updated = datetime.now(timezone.utc)
        if decoded == self._segments:
            return
        self._segments = decoded
        if self._update_callback and callable(self._update_callback):
            self._update_callback(self)

    def update_lastseen(self) -> None:
        self._lastseen = datetime.now(timezone.utc)

    def update_ip(self, ip: str) -> None:
        self._ip = ip

    def as_dict(self) -> dict[str, Any]:
        return {
            "ip": self._ip,
            "fingerprint": self._fingerprint,
            "sku": self._sku,
            "lastseen": self._lastseen,
            "on": self._is_on,
            "brightness": self._brightness,
            "color": self._rgb_color,
            "colorTemperature": self._temperature_color,
            "segments": (
                None
                if (segments := self.segments) is None
                else [segment.as_dict() for segment in segments]
            ),
        }

    def __str__(self) -> str:
        result = f"<GoveeDevice ip={self.ip}, fingerprint={self.fingerprint}, sku={self.sku}, lastseen={self._lastseen}, is_on={self._is_on}"
        return result + (
            f", brightness={self._brightness}, color={self._rgb_color}, temperature={self._temperature_color}>"
            if self._is_on
            else ">"
        )
