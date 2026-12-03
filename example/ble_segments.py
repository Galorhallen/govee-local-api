"""Print a light's segment state as the controller reads it over BLE.

Runs the controller with ``ble_segments_enabled=True`` against one light,
added by IP, and prints every update callback. Change a segment colour in
the Govee app while it runs: the change shows up within the poll interval,
or sooner when it also changes the LAN status (power, brightness, colour).

    uv sync --extra ble     # or: pip install 'govee-local-api[ble]'
    uv run example/ble_segments.py 10.0.0.110 --interval 20
"""

import argparse
import asyncio
from datetime import datetime
import logging

from govee_local_api import GoveeController, GoveeDevice


def print_device(device: GoveeDevice) -> None:
    now = datetime.now().strftime("%H:%M:%S")
    print(f"{now}  {device.sku} on={device.on} brightness={device.brightness}")
    if device.segments is None:
        print("    segments: unknown (not read yet, or not in segment mode)")
        return
    for index, segment in enumerate(device.segments, start=1):
        print(f"    segment {index:2d}: {segment.brightness:3d}%  rgb{segment.color}")


def discovered(device: GoveeDevice, is_new: bool) -> bool:
    if is_new:
        print(
            f"discovered {device.sku} {device.fingerprint} (BLE {device.ble_address})"
        )
        device.set_update_callback(print_device)
    return True


async def main(ip: str, interval: float, duration: float | None) -> None:
    controller = GoveeController(
        discovered_callback=discovered,
        ble_segments_enabled=True,
        ble_segments_interval=interval,
    )
    if not controller.ble_segments_enabled:
        raise SystemExit("bleak is not installed: run `uv sync --extra ble`")
    await controller.start()
    controller.add_device_to_discovery_queue(ip)
    try:
        await asyncio.sleep(duration if duration is not None else float("inf"))
    finally:
        await controller.cleanup().wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ip", help="IP address of the light")
    parser.add_argument(
        "--interval", type=float, default=60, help="seconds between segment reads"
    )
    parser.add_argument("--duration", type=float, help="stop after this many seconds")
    parser.add_argument("--debug", action="store_true", help="log the controller")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING)
    try:
        asyncio.run(main(args.ip, args.interval, args.duration))
    except KeyboardInterrupt:
        pass
