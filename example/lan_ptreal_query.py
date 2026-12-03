# /// script
# requires-python = ">=3.11"
# ///
"""Probe whether a Govee light answers BLE read queries sent over the LAN API.

The LAN ``ptReal`` command tunnels 20-byte BLE frames to the light. This
script tunnels the ``aa`` *read* queries (power, brightness, mode, firmware,
device id, per-segment colours) and prints every datagram the light sends
back, to find out whether segment state can be read without Bluetooth.

    uv run example/lan_ptreal_query.py 192.168.1.50 --pages 4

A ``devStatus`` request is sent first as a control: if that gets no reply the
listening path is broken and silence from the queries proves nothing.

Stop anything else bound to UDP port 4002 on this host (Home Assistant's
Govee integration, example/main.py): replies go to that port and another
listener may consume them. Standalone on purpose: standard library only.
"""

import argparse
import base64
import binascii
import json
import socket
import time
from functools import reduce
from typing import Any

COMMAND_PORT = 4003
LISTEN_PORT = 4002

FRAME_LENGTH = 20
SEGMENTS_PER_PAGE = 4  # confirmed on H6061/H6088 over BLE; other models may differ


def checksum(data: bytes) -> int:
    return reduce(lambda acc, byte: acc ^ byte, data, 0)


def build_query(*payload: int) -> bytes:
    """``aa <payload>``, zero padded to 19 bytes, plus the XOR checksum."""
    body = bytes([0xAA, *payload]).ljust(FRAME_LENGTH - 1, b"\x00")
    return body + bytes([checksum(body)])


def lan_message(command: str, data: dict[str, Any]) -> bytes:
    return json.dumps({"msg": {"cmd": command, "data": data}}).encode()


def ptreal(frames: list[bytes]) -> bytes:
    encoded = [base64.b64encode(frame).decode() for frame in frames]
    return lan_message("ptReal", {"command": encoded})


def find_frames(value: Any) -> list[bytes]:
    """Collect every base64 string in a reply that decodes to a BLE frame."""
    if isinstance(value, dict):
        return [frame for item in value.values() for frame in find_frames(item)]
    if isinstance(value, list):
        return [frame for item in value for frame in find_frames(item)]
    if isinstance(value, str):
        try:
            frame = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            return []
        if len(frame) == FRAME_LENGTH and checksum(frame[:-1]) == frame[-1]:
            return [frame]
    return []


def describe_frame(frame: bytes) -> str:
    text = frame.hex(" ")
    if frame[:2] == b"\xaa\xa5":
        payload = frame[3:-1]
        segments = [
            f"{payload[i]}% rgb({payload[i + 1]}, {payload[i + 2]}, {payload[i + 3]})"
            for i in range(0, SEGMENTS_PER_PAGE * 4, 4)
        ]
        text += f"\n        page {frame[2]}: " + " | ".join(segments)
    return text


def collect(sock: socket.socket, device_ip: str, wait: float) -> list[bytes]:
    """Return the datagrams ``device_ip`` sends within ``wait`` seconds."""
    datagrams = []
    deadline = time.monotonic() + wait
    while (remaining := deadline - time.monotonic()) > 0:
        sock.settimeout(remaining)
        try:
            data, (sender, _) = sock.recvfrom(4096)
        except TimeoutError:
            break
        if sender == device_ip:
            datagrams.append(data)
    return datagrams


def print_replies(datagrams: list[bytes]) -> list[bytes]:
    """Print the datagrams; return the BLE frames found inside them."""
    if not datagrams:
        print("    no reply")
        return []
    frames = []
    for data in datagrams:
        print(f"    reply: {data.decode(errors='replace')}")
        try:
            found = find_frames(json.loads(data))
        except ValueError:
            found = []
        for frame in found:
            print(f"      frame: {describe_frame(frame)}")
        frames.extend(found)
    return frames


def probe(device_ip: str, pages: int, wait: float) -> None:
    queries: list[tuple[str, bytes]] = [
        ("power (aa 01)", build_query(0x01)),
        ("brightness (aa 04)", build_query(0x04)),
        ("mode (aa 05 01)", build_query(0x05, 0x01)),
        ("firmware (aa 06)", build_query(0x06)),
        ("device id (aa 07 02)", build_query(0x07, 0x02)),
        *(
            (f"segments page {page} (aa a5 {page:02x})", build_query(0xA5, page))
            for page in range(1, pages + 1)
        ),
    ]
    dev_status = lan_message("devStatus", {})
    target = (device_ip, COMMAND_PORT)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", LISTEN_PORT))

        print("control: devStatus")
        sock.sendto(dev_status, target)
        control = collect(sock, device_ip, wait)
        print_replies(control)
        if not control:
            print(
                "\nNo devStatus reply: wrong IP, LAN control disabled in the "
                f"Govee app, or another process owns port {LISTEN_PORT}. "
                "Fix that first; the probe would be inconclusive."
            )
            return

        answered = []
        for label, frame in queries:
            print(f"\nquery: {label}  [{frame.hex(' ')}]")
            sock.sendto(ptreal([frame]), target)
            if print_replies(collect(sock, device_ip, wait)):
                answered.append(label)

        print(f"\nquery: all {len(queries)} frames in one ptReal message")
        sock.sendto(ptreal([frame for _, frame in queries]), target)
        batch_frames = print_replies(collect(sock, device_ip, wait))

        # Shows whether the queries left the light in a state where it still
        # answers, and flushes any reply that arrived later than `wait`.
        print("\ncontrol: devStatus (after the queries)")
        sock.sendto(dev_status, target)
        print_replies(collect(sock, device_ip, wait))

    print()
    if answered or batch_frames:
        print(f"RESULT: the light returned BLE frames over LAN for: {answered}")
        if batch_frames:
            print(f"        batched message returned {len(batch_frames)} frame(s)")
    else:
        print(
            "RESULT: no BLE frames came back. On this model ptReal looks "
            "write-only over LAN. Any raw replies printed above are still "
            "worth a look."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ip", help="IP address of the light")
    parser.add_argument("--pages", type=int, default=4, help="segment pages to query")
    parser.add_argument(
        "--wait", type=float, default=2.0, help="seconds to wait for each reply"
    )
    args = parser.parse_args()
    probe(args.ip, args.pages, args.wait)


if __name__ == "__main__":
    main()
