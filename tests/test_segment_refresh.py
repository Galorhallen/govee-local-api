import asyncio
from datetime import timedelta
import logging
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import AsyncMock, Mock

from govee_local_api.ble import SegmentRefresher
from govee_local_api.controller import GoveeController
from govee_local_api.device import GoveeDevice, GoveeSegment
from govee_local_api.light_capabilities import (
    BASIC_CAPABILITIES,
    create_with_capabilities,
)
from govee_local_api.message import DevStatusResponse, ScanResponse

FINGERPRINT = "CE:96:D4:AD:FC:C2:65:8B"
LOGGER = logging.getLogger("test_segment_refresh")
ON = {"onOff": 1, "brightness": 100, "color": {"r": 255, "g": 255, "b": 255}}
OFF = {**ON, "onOff": 0}
SEGMENTS = [(100, (255, 255, 0))] * 9 + [(0, (0, 0, 0))]


def make_device(capabilities=None, controller=None):
    """A device on a mock controller that has never sent it a status request."""
    if controller is None:
        controller = Mock(spec=GoveeController)
        controller.evict_interval = 30
    return GoveeDevice(
        controller,
        "10.0.0.110",
        FINGERPRINT,
        "H619A",
        capabilities or create_with_capabilities(True, True, True, 10),
    )


class FakeReader:
    """Records reads; returns ``result`` (raised when it is an exception)."""

    def __init__(self, result=SEGMENTS, delay=0.0):
        self.calls = []
        self.result = result
        self.delay = delay

    async def __call__(self, address, segments_count):
        self.calls.append((address, segments_count))
        await asyncio.sleep(self.delay)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Rig:
    """A real controller and refresher; ``reply()`` delivers one devStatus
    reply to a light the controller is polling, as on the network."""

    def __init__(self, loop, reader, capabilities=None, interval=60):
        self.loop = loop
        self.reader = reader
        self.controller = GoveeController(loop=loop)
        self.refresher = SegmentRefresher(reader, loop, LOGGER, interval)
        self.controller._segment_refresher = self.refresher
        self.controller._send_message = Mock()
        self.device = make_device(capabilities, controller=self.controller)
        self.controller.get_device_by_ip = Mock(return_value=self.device)

    async def reply(self, status=ON, polled=True):
        if polled:
            self.controller._send_update_message(self.device)
        await self.controller._handle_status_update_response(
            DevStatusResponse(status), ("10.0.0.110", 4003), Mock(transport=None)
        )
        await asyncio.sleep(0.01)  # let a started read finish

    def make_due(self):
        self.refresher._next_due[FINGERPRINT] = self.loop.time() - 1


def run(scenario, **rig_args):
    """Run ``scenario(rig)`` in a fresh event loop."""

    async def main():
        rig = Rig(
            asyncio.get_running_loop(), rig_args.pop("reader", FakeReader()), **rig_args
        )
        await scenario(rig)

    asyncio.run(main())


class TestWhenToRead(unittest.TestCase):
    def test_first_on_reply_reads_with_registry_segment_count(self):
        async def scenario(rig):
            await rig.reply()
            assert rig.reader.calls == [("D4:AD:FC:C2:65:8B", 10)]
            assert rig.device.segments[0] == GoveeSegment(True, (255, 255, 0), 100)
            assert rig.device.segments_updated is not None

        run(scenario)

    def test_identical_replies_read_again_only_once_due(self):
        async def scenario(rig):
            await rig.reply()
            await rig.reply()
            assert len(rig.reader.calls) == 1  # within the interval
            rig.make_due()
            await rig.reply()
            assert len(rig.reader.calls) == 2  # nothing changed, still read

        run(scenario)

    def test_off_light_is_not_read(self):
        async def scenario(rig):
            await rig.reply(OFF)
            assert rig.reader.calls == []

        run(scenario)

    def test_light_without_segments_is_not_read(self):
        async def scenario(rig):
            await rig.reply()
            assert rig.reader.calls == []

        run(scenario, capabilities=BASIC_CAPABILITIES)

    def test_reply_to_another_clients_poll_is_not_read(self):
        async def scenario(rig):
            await rig.reply(polled=False)  # multicast reply, never polled
            assert rig.reader.calls == []

        run(scenario)

    def test_stale_poll_is_not_read(self):
        async def scenario(rig):
            rig.controller._send_update_message(rig.device)
            rig.device._status_requested -= timedelta(seconds=31)
            await rig.reply(polled=False)
            assert rig.reader.calls == []

        run(scenario)

    def test_refresh_reads_on_next_reply_within_interval(self):
        async def scenario(rig):
            await rig.reply()
            rig.controller.refresh_segments(rig.device)
            await rig.reply()
            assert len(rig.reader.calls) == 2

        run(scenario)

    def test_refresh_during_a_read_reads_again(self):
        async def scenario(rig):
            rig.reader.delay = 0.05
            await rig.reply()  # read still running
            rig.controller.refresh_segments(rig.device)
            await rig.reply()  # skipped: a read is running
            await asyncio.sleep(0.1)
            assert len(rig.reader.calls) == 1
            await rig.reply()
            assert len(rig.reader.calls) == 2

        run(scenario)

    def test_segment_and_scene_commands_refresh(self):
        async def scenario(rig):
            await rig.reply()
            await rig.controller.set_segment_rgb_color(rig.device, 1, (255, 0, 0))
            await rig.reply()
            assert len(rig.reader.calls) == 2

        run(scenario)

    def test_discovery_alone_does_not_read(self):
        async def scenario(rig):
            rig.controller.get_device_by_ip = GoveeController.get_device_by_ip.__get__(
                rig.controller
            )
            scan = ScanResponse(
                {"ip": "10.0.0.110", "device": FINGERPRINT, "sku": "H619A"}
            )
            await rig.controller._handle_scan_response(
                scan, ("10.0.0.110", 4001), Mock(transport=None)
            )
            await asyncio.sleep(0.01)
            assert len(rig.controller.devices) == 1
            assert rig.reader.calls == []

        run(scenario)


class TestReadResults(unittest.TestCase):
    def test_non_segment_mode_clears_segments(self):
        async def scenario(rig):
            await rig.reply()
            rig.reader.result = None  # scene mode
            rig.make_due()
            await rig.reply()
            assert rig.device.segments is None

        run(scenario)

    def test_failure_keeps_segments_retries_after_interval_and_warns_once(self):
        async def scenario(rig):
            await rig.reply()
            rig.reader.result = TimeoutError()
            with self.assertLogs(LOGGER, level="DEBUG") as logs:
                for _ in range(2):
                    rig.make_due()
                    await rig.reply()
            assert [record.levelname for record in logs.records] == [
                "WARNING",
                "DEBUG",
            ]
            assert rig.device.segments is not None
            await rig.reply()  # failed just now: not due yet
            assert len(rig.reader.calls) == 3

        run(scenario)

    def test_callback_fires_only_when_segments_change(self):
        async def scenario(rig):
            await rig.reply()
            callback = Mock()
            rig.device.set_update_callback(callback)
            rig.make_due()
            await rig.reply()
            assert callback.call_count == 1  # the status reply, not the read

        run(scenario)

    def test_forget_and_close_cancel_running_reads(self):
        async def scenario(rig):
            rig.reader.delay = 1
            await rig.reply()
            rig.refresher.forget(FINGERPRINT)
            assert rig.refresher._tasks == {}
            rig.make_due()
            await rig.reply()
            rig.refresher.close()
            await asyncio.sleep(0.01)
            assert rig.refresher._tasks == {}
            assert rig.device.segments is None

        run(scenario)


class TestDeviceSegments(unittest.TestCase):
    def test_unknown_by_default(self):
        device = make_device()
        assert device.segments is None
        assert device.as_dict()["segments"] is None
        assert device.ble_address == "D4:AD:FC:C2:65:8B"

    def test_segments_follow_power(self):
        device = make_device()
        device._apply_segments(SEGMENTS)
        device.update(DevStatusResponse(OFF))
        assert not any(segment.is_on for segment in device.segments)
        assert device.segments[0].color == (255, 255, 0)
        assert device.as_dict()["segments"][0]["is_on"] is False
        device.update(DevStatusResponse(ON))
        assert device.segments[0] == GoveeSegment(True, (255, 255, 0), 100)
        assert device.segments[9].is_on is False  # read at 0%

    def test_segment_write_updates_cache_optimistically(self):
        device = make_device()
        device.update(DevStatusResponse(ON))
        device.controller.set_segment_rgb_color = AsyncMock()
        device._apply_segments(SEGMENTS)
        asyncio.run(device.set_segment_rgb_color(2, 0, 0, 255))
        assert device.segments[1] == GoveeSegment(True, (0, 0, 255), 100)
        asyncio.run(device.turn_segment_off(3))
        assert device.segments[2] == GoveeSegment(False, (0, 0, 0), 100)

    def test_has_current_status_needs_our_poll_and_a_reply(self):
        device = make_device()
        device.update_lastseen()  # a scan reply
        device.update(DevStatusResponse(ON))  # a reply to someone else's poll
        assert not device.has_current_status
        device.mark_status_requested()
        assert device.has_current_status
        device._status_updated -= timedelta(seconds=31)
        assert not device.has_current_status


class TestWithoutBleak(unittest.TestCase):
    def _run(self, code, block_bleak=True):
        """Run ``code`` in a fresh interpreter, optionally without bleak."""
        src = Path(__file__).resolve().parent.parent / "src"
        prelude = "import sys; sys.modules['bleak'] = None\n" if block_bleak else ""
        return subprocess.run(
            [sys.executable, "-c", prelude + code],
            env={**os.environ, "PYTHONPATH": str(src)},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_package_import_does_not_load_bleak(self):
        result = self._run(
            "import sys, govee_local_api\nassert 'bleak' not in sys.modules\n",
            block_bleak=False,
        )
        assert result.returncode == 0, result.stderr

    def test_enabled_without_bleak_warns_and_disables(self):
        result = self._run(
            "import asyncio, logging\n"
            "logging.basicConfig(level=logging.WARNING)\n"
            "from govee_local_api import GoveeController\n"
            "controller = GoveeController(\n"
            "    loop=asyncio.new_event_loop(), ble_segments_enabled=True\n"
            ")\n"
            "assert not controller.ble_segments_enabled\n"
        )
        assert result.returncode == 0, result.stderr
        assert "govee-local-api[ble]" in result.stderr

    def test_enabled_with_bleak_installed(self):
        loop = asyncio.new_event_loop()
        try:
            assert GoveeController(
                loop=loop, ble_segments_enabled=True
            ).ble_segments_enabled
            assert not GoveeController(loop=loop).ble_segments_enabled
        finally:
            loop.close()
