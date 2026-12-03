# /// script
# requires-python = ">=3.11"
# dependencies = ["bleak"]
# ///
"""Watch Govee lights' Bluetooth LE advertisements without connecting.

Reports when a light is first heard, when its advertisement payload changes
and when it goes quiet. No connection is opened, so the Govee app keeps
working and any number of lights can be watched at once.
Standalone on purpose: BLE is not part of govee-local-api.

    uv run example/ble_presence.py
    uv run example/ble_presence.py CE:96:D4:AD:FC:C2:65:8B --lost-after 20

Lights can be given as the LAN API ``device`` id (8 bytes) or as the BLE
address (6 bytes): the BLE address is the last 6 bytes of the device id
(confirmed on H619A). Without arguments every Govee-named device is shown.

The scan is active (the adapter asks advertisers for their scan response,
which is where the name usually lives) but it never connects.
"""

import argparse
import asyncio
import time
from dataclasses import dataclass

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

NAME_PREFIXES = ("govee", "ihoment", "gbk")
CHECK_INTERVAL = 1.0


def ble_address(identifier: str) -> str:
    """Return the BLE address for a LAN device id or a BLE address."""
    parts = identifier.upper().split(":")
    if len(parts) not in (6, 8) or any(len(part) != 2 for part in parts):
        raise argparse.ArgumentTypeError(
            f"expected 6 or 8 colon-separated bytes: {identifier}"
        )
    return ":".join(parts[-6:])


def name_suffix(address: str) -> str:
    """Last two address bytes, as they end the advertised name (``_658B``)."""
    return "_" + address.replace(":", "")[-4:]


def payload_text(advertisement: AdvertisementData) -> str:
    return (
        ", ".join(
            f"{company:04x}: {data.hex(' ')}"
            for company, data in sorted(advertisement.manufacturer_data.items())
        )
        or "none"
    )


@dataclass
class Sighting:
    name: str
    payload: str
    rssi: int
    last_seen: float
    present: bool = True


class PresenceWatcher:
    def __init__(self, targets: list[str], lost_after: float) -> None:
        self._targets = targets
        self._lost_after = lost_after
        self._sightings: dict[str, Sighting] = {}

    def _is_wanted(self, device: BLEDevice, name: str) -> bool:
        if device.address in self._sightings:
            # Later advertisements may omit the name; the address is enough.
            return True
        if not self._targets:
            return name.lower().startswith(NAME_PREFIXES)
        # macOS reports a UUID instead of the address: fall back to the name.
        return device.address.upper() in self._targets or (
            name.lower().startswith(NAME_PREFIXES)
            and any(name.upper().endswith(name_suffix(t)) for t in self._targets)
        )

    def on_advertisement(
        self, device: BLEDevice, advertisement: AdvertisementData
    ) -> None:
        name = advertisement.local_name or device.name or ""
        if not self._is_wanted(device, name):
            return
        payload = payload_text(advertisement)
        sighting = self._sightings.get(device.address)
        if sighting is None:
            self._sightings[device.address] = Sighting(
                name, payload, advertisement.rssi, time.monotonic()
            )
            self._log(device.address, "seen", f"data [{payload}]")
            return
        sighting.name = name or sighting.name
        sighting.rssi = advertisement.rssi
        sighting.last_seen = time.monotonic()
        if not sighting.present:
            sighting.present = True
            self._log(device.address, "back", f"data [{payload}]")
        if payload != sighting.payload:
            sighting.payload = payload
            self._log(device.address, "data", f"[{payload}]")

    def check_lost(self) -> None:
        now = time.monotonic()
        for address, sighting in self._sightings.items():
            quiet = now - sighting.last_seen
            if sighting.present and quiet > self._lost_after:
                sighting.present = False
                self._log(address, "lost", f"quiet for {quiet:.0f}s")

    def report_never_seen(self) -> None:
        seen_suffixes = {
            name_suffix(address) if ":" in address else sighting.name[-5:].upper()
            for address, sighting in self._sightings.items()
        }
        for target in self._targets:
            if name_suffix(target) not in seen_suffixes:
                print(f"{target}  never heard")

    def _log(self, address: str, event: str, detail: str) -> None:
        sighting = self._sightings[address]
        print(
            f"{time.strftime('%H:%M:%S')}  {event:<4}  {address}  "
            f"{sighting.name or '?':<22} {sighting.rssi:4d} dBm  {detail}",
            flush=True,
        )


async def watch(targets: list[str], lost_after: float, duration: float | None) -> None:
    watcher = PresenceWatcher(targets, lost_after)
    deadline = None if duration is None else time.monotonic() + duration
    async with BleakScanner(detection_callback=watcher.on_advertisement):
        while deadline is None or time.monotonic() < deadline:
            await asyncio.sleep(CHECK_INTERVAL)
            watcher.check_lost()
    watcher.report_never_seen()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "lights",
        nargs="*",
        type=ble_address,
        help="LAN device ids or BLE addresses (default: every Govee light)",
    )
    parser.add_argument(
        "--lost-after",
        type=float,
        default=30.0,
        help="seconds without an advertisement before a light counts as lost",
    )
    parser.add_argument(
        "--duration", type=float, help="stop after this many seconds (default: never)"
    )
    args = parser.parse_args()
    try:
        asyncio.run(watch(args.lights, args.lost_after, args.duration))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
