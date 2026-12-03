"""Read Govee segment colours over Bluetooth LE.

The LAN API can set segment colours but not read them back; BLE can. Reads
are short sessions (connect, query, disconnect) so the Govee app, which also
needs the light's single BLE connection, is never locked out for long.

bleak comes from the optional ``ble`` extra and is only imported inside
:func:`create_reader` and :func:`read_segments`, so this module (and the
package) imports fine without it.

Frames are 20 bytes: ``aa <query>`` zero padded to 19 bytes, then the XOR of
those 19. The light answers with a frame echoing the query's first bytes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
from math import ceil
from typing import TYPE_CHECKING

from .message import PtRealMessage

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice

    from .device import GoveeDevice

WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"

FRAME_LENGTH = 20
SEGMENT_MODE = 0x15
"""Mode the light reports while showing static (per-segment) colours."""
SEGMENTS_PER_PAGE = 3
"""Segments in one ``aa a5 <page>`` reply, as ``brightness r g b`` (H619A)."""

REPLY_TIMEOUT = 2.0
SCAN_TIMEOUT = 10.0
DEFAULT_INTERVAL = 60.0

SegmentState = tuple[int, tuple[int, int, int]]
"""One segment: ``(brightness 0-100, (r, g, b))``."""

SegmentReader = Callable[[str, int], Awaitable["list[SegmentState] | None"]]
"""``(ble_address, segments_count)`` -> segments, or ``None`` when the light
isn't in segment mode. Raises when the light can't be reached."""

BleDeviceResolver = Callable[[str], Awaitable["BLEDevice | None"]]
"""Finds the bleak ``BLEDevice`` for an address (``None``: not in range).
Home Assistant passes one backed by its Bluetooth stack."""


# --- Frames -----------------------------------------------------------------


def ble_address(fingerprint: str) -> str:
    """BLE address of a light: the last 6 bytes of its LAN ``device`` id."""
    parts = fingerprint.upper().split(":")
    if len(parts) < 6 or any(len(part) != 2 for part in parts):
        raise ValueError(f"Not a Govee device id: {fingerprint!r}")
    return ":".join(parts[-6:])


def build_query(*payload: int) -> bytes:
    """The read query ``aa <payload>`` as a complete 20-byte frame."""
    body = bytes([0xAA, *payload]).ljust(FRAME_LENGTH - 1, b"\x00")
    return PtRealMessage._with_checksum(body)


def is_reply(frame: bytes, request: bytes, match: int) -> bool:
    """True when ``frame`` is a valid reply echoing ``request``'s first
    ``match`` bytes (the light also sends unrelated notifications)."""
    return (
        len(frame) == FRAME_LENGTH
        and PtRealMessage._with_checksum(frame[:-1]) == frame
        and frame[:match] == request[:match]
    )


def decode_segments(pages: list[bytes], segments_count: int) -> list[SegmentState]:
    """Decode ``aa a5`` pages (page 1 first) into ``segments_count`` segments."""
    segments: list[SegmentState] = []
    for page in pages:
        for slot in range(SEGMENTS_PER_PAGE):
            brightness, red, green, blue = page[3 + slot * 4 : 7 + slot * 4]
            segments.append((brightness, (red, green, blue)))
    if len(segments) < segments_count:
        raise ValueError(f"{len(segments)} segments read, {segments_count} expected")
    return segments[:segments_count]


# --- Transport (needs the ble extra) ----------------------------------------


async def read_segments(
    device: BLEDevice, segments_count: int
) -> list[SegmentState] | None:
    """Connect, read the mode and, in segment mode, the segment pages."""
    from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

    replies: asyncio.Queue[bytes] = asyncio.Queue()
    client = await establish_connection(
        BleakClientWithServiceCache, device, device.name or device.address
    )
    try:
        await client.start_notify(
            NOTIFY_UUID, lambda _, data: replies.put_nowait(bytes(data))
        )

        async def query(*payload: int, match: int) -> bytes:
            request = build_query(*payload)
            await client.write_gatt_char(WRITE_UUID, request, response=False)
            async with asyncio.timeout(REPLY_TIMEOUT):
                while not is_reply(frame := await replies.get(), request, match):
                    pass
            return frame

        mode = (await query(0x05, 0x01, match=2))[2]
        if mode != SEGMENT_MODE:
            return None
        pages = [
            await query(0xA5, page, match=3)
            for page in range(1, ceil(segments_count / SEGMENTS_PER_PAGE) + 1)
        ]
        return decode_segments(pages, segments_count)
    finally:
        await client.disconnect()


def create_reader(resolver: BleDeviceResolver | None = None) -> SegmentReader:
    """The reader the controller uses. Raises ``ImportError`` without the
    ``ble`` extra. ``resolver`` defaults to a scan with the local adapter."""
    import bleak_retry_connector  # noqa: F401  # fail now, not on first read
    from bleak import BleakScanner

    async def scan(address: str) -> BLEDevice | None:
        return await BleakScanner.find_device_by_address(address, timeout=SCAN_TIMEOUT)

    resolve = resolver or scan

    async def read(address: str, segments_count: int) -> list[SegmentState] | None:
        device = await resolve(address)
        if device is None:
            raise LookupError("not found over Bluetooth")
        return await read_segments(device, segments_count)

    return read


# --- Scheduling -------------------------------------------------------------


class SegmentRefresher:
    """Decides when to read a light's segments.

    The controller calls :meth:`poll` on every ``devStatus`` reply. A light is
    read when it has segments, this controller is polling it and it answers,
    it reports on, and ``interval`` seconds have passed since its last read
    (failed reads included). :meth:`refresh` makes the light due again, so the
    next status reply reads it (used after segment and scene commands).
    """

    def __init__(
        self,
        reader: SegmentReader,
        loop: asyncio.AbstractEventLoop,
        logger: logging.Logger,
        interval: float = DEFAULT_INTERVAL,
    ) -> None:
        self._reader = reader
        self._loop = loop
        self._logger = logger
        self._interval = interval
        self._next_due: dict[str, float] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._failing: set[str] = set()
        # A light takes one connection and adapters hold few: one at a time.
        self._lock = asyncio.Lock()

    def poll(self, device: GoveeDevice) -> None:
        fingerprint = device.fingerprint
        if (
            device.capabilities is None
            or device.capabilities.segments_count == 0
            or not device.on
            or not device.has_current_status
            or fingerprint in self._tasks
            or self._next_due.get(fingerprint, 0.0) > self._loop.time()
        ):
            return
        task = self._loop.create_task(self._read(device))
        self._tasks[fingerprint] = task
        task.add_done_callback(lambda _: self._tasks.pop(fingerprint, None))

    def refresh(self, device: GoveeDevice) -> None:
        """Read ``device`` on its next status reply, even within the interval."""
        self._next_due.pop(device.fingerprint, None)

    def forget(self, fingerprint: str) -> None:
        self._next_due.pop(fingerprint, None)
        self._failing.discard(fingerprint)
        if task := self._tasks.pop(fingerprint, None):
            task.cancel()

    def close(self) -> None:
        for fingerprint in list(self._tasks):
            self.forget(fingerprint)
        self._next_due.clear()
        self._failing.clear()

    async def _read(self, device: GoveeDevice) -> None:
        fingerprint = device.fingerprint
        # Set before reading, so a refresh() during the read still re-reads.
        self._next_due[fingerprint] = self._loop.time() + self._interval
        try:
            async with self._lock:
                segments = await self._reader(
                    device.ble_address, device.capabilities.segments_count
                )
        except asyncio.CancelledError:
            raise
        except Exception as ex:  # noqa: BLE001 - bleak raises many error types
            first_failure = fingerprint not in self._failing
            self._failing.add(fingerprint)
            log = self._logger.warning if first_failure else self._logger.debug
            log("Reading segments of %s over BLE failed: %r", device, ex)
            return
        self._failing.discard(fingerprint)
        device._apply_segments(segments)
