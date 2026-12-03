# /// script
# requires-python = ">=3.11"
# dependencies = ["bleak"]
# ///
"""Read the status of a Govee light over Bluetooth LE.

Sends the ``aa`` read queries (power, brightness, mode, versions, device id,
Wi-Fi info, per-segment colours) and prints the decoded replies.
Standalone on purpose: BLE is not part of govee-local-api.

    uv run example/ble_segment_status.py --scan
    uv run example/ble_segment_status.py AA:BB:CC:DD:EE:FF --pages 4

The Govee app must be closed: a light accepts one BLE connection at a time.
"""

import argparse
import asyncio
from functools import reduce

from bleak import BleakClient, BleakScanner

WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"

FRAME_LENGTH = 20
SEGMENTS_PER_PAGE = 4  # confirmed on H6061/H6088; other models may differ
REPLY_TIMEOUT = 2.0

MODES = {
    0x04: "scene",
    0x0A: "DIY",
    0x0D: "colour (legacy)",
    0x13: "music",
    0x15: "colour / segments",
}


def checksum(data: bytes) -> int:
    return reduce(lambda acc, byte: acc ^ byte, data, 0)


def build_query(*payload: int) -> bytes:
    """``aa <payload>``, zero padded to 19 bytes, plus the XOR checksum."""
    body = bytes([0xAA, *payload]).ljust(FRAME_LENGTH - 1, b"\x00")
    return body + bytes([checksum(body)])


def ascii_field(data: bytes) -> str:
    return data.rstrip(b"\x00").decode("ascii", errors="replace")


def mac(data: bytes) -> str:
    return ":".join(f"{byte:02X}" for byte in data)


def decode_segments(frame: bytes) -> list[tuple[int, tuple[int, int, int]]]:
    """Decode ``aa a5 <page> {brightness r g b} x4 <xor>`` into segments."""
    payload = frame[3:-1]
    return [
        (payload[i], (payload[i + 1], payload[i + 2], payload[i + 3]))
        for i in range(0, SEGMENTS_PER_PAGE * 4, 4)
    ]


class GoveeBle:
    def __init__(self, client: BleakClient) -> None:
        self._client = client
        self._replies: asyncio.Queue[bytes] = asyncio.Queue()

    async def start(self) -> None:
        await self._client.start_notify(
            NOTIFY_UUID, lambda _, data: self._replies.put_nowait(bytes(data))
        )

    async def query(self, *payload: int, match: int = 2) -> bytes | None:
        """Send a read query; return the reply sharing its first ``match`` bytes.

        ``match`` is 2 when the third reply byte is data (power, mode...), 3
        when it echoes a selector or page (``aa 07 <sel>``, ``aa a5 <page>``).
        """
        request = build_query(*payload)
        await self._client.write_gatt_char(WRITE_UUID, request, response=False)
        try:
            async with asyncio.timeout(REPLY_TIMEOUT):
                while True:
                    frame = await self._replies.get()
                    # The light also notifies unrelated frames; skip those.
                    if (
                        len(frame) == FRAME_LENGTH
                        and checksum(frame[:-1]) == frame[-1]
                        and frame[:match] == request[:match]
                    ):
                        return frame
        except TimeoutError:
            return None


async def print_general_status(light: GoveeBle) -> None:
    def show(label: str, frame: bytes | None, value: str) -> None:
        raw = frame.hex(" ") if frame else "no reply"
        print(f"{label:<12} {value if frame else '-':<26} [{raw}]")

    frame = await light.query(0x01)
    show("power", frame, "on" if frame and frame[2] else "off")

    frame = await light.query(0x04)
    # Scale is 0-100 on most models, 0-254 on some older ones.
    show("brightness", frame, str(frame[2]) if frame else "")

    frame = await light.query(0x05, 0x01)
    show("mode", frame, MODES.get(frame[2], f"0x{frame[2]:02x}") if frame else "")

    frame = await light.query(0x06)
    show("firmware", frame, ascii_field(frame[2:-1]) if frame else "")

    frame = await light.query(0x07, 0x03, match=3)
    show("hardware", frame, ascii_field(frame[3:-1]) if frame else "")

    # Sent byte-reversed; reversed back it is the LAN API's `device` id.
    frame = await light.query(0x07, 0x02, match=3)
    show("device id", frame, mac(frame[3:11][::-1]) if frame else "")

    # Wi-Fi MAC only (no SSID). Many firmwares do not answer, or answer zeros.
    frame = await light.query(0x07, 0x11, match=3)
    wifi_mac = frame[3:9] if frame else b""
    show("wifi mac", frame, mac(wifi_mac) if any(wifi_mac) else "not reported")


async def print_segments(light: GoveeBle, pages: int) -> None:
    for page in range(1, pages + 1):
        frame = await light.query(0xA5, page, match=3)
        if frame is None:
            print(f"page {page}: no reply")
            continue
        print(f"page {page}: [{frame.hex(' ')}]")
        first = (page - 1) * SEGMENTS_PER_PAGE
        for offset, (brightness, rgb) in enumerate(decode_segments(frame)):
            print(f"   segment {first + offset:2d}: {brightness:3d}%  rgb{rgb}")


async def scan() -> None:
    devices = await BleakScanner.discover(timeout=5.0)
    for device in devices:
        print(f"{device.address}  {device.name}")


async def read_status(address: str, pages: int) -> None:
    async with BleakClient(address) as client:
        light = GoveeBle(client)
        await light.start()
        await print_general_status(light)
        print()
        await print_segments(light, pages)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("address", nargs="?", help="BLE address of the light")
    parser.add_argument("--scan", action="store_true", help="list nearby lights")
    parser.add_argument("--pages", type=int, default=4, help="segment pages to query")
    args = parser.parse_args()

    if args.scan or not args.address:
        asyncio.run(scan())
    else:
        asyncio.run(read_status(args.address, args.pages))


if __name__ == "__main__":
    main()
