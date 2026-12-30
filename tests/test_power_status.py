"""Power commands racing with UDP status replies."""

import unittest
from unittest.mock import Mock

from govee_local_api.controller import GoveeController
from govee_local_api.device import GoveeDevice
from govee_local_api.message import DevStatusResponse


class TestPowerStatus(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.loop = Mock()
        self.controller = GoveeController(loop=self.loop)
        self.controller._send_message = Mock()
        self.device = GoveeDevice(self.controller, "192.0.2.1", "lamp", "H6076")
        self.controller._registry.add_discovered_device(self.device)
        self.changed = Mock()
        self.device.set_update_callback(self.changed)

    async def report(self, power):
        await self.controller._handle_status_update_response(
            DevStatusResponse({"onOff": int(power), "brightness": 80}),
            (self.device.ip, 4002),
            Mock(transport=None),
        )

    def fire_timer(self):
        delay, callback, *args = self.loop.call_later.call_args.args
        self.assertEqual(delay, 0.6)
        callback(*args)

    async def test_poll_overlapping_turn_on(self):
        await self.device.turn_on()
        await self.report(False)
        self.assertTrue(self.device.on)
        self.changed.assert_not_called()
        self.fire_timer()
        message, target = self.controller._send_message.call_args.args
        self.assertEqual(message.command, "devStatus")
        self.assertIs(target, self.device)
        await self.report(True)
        self.changed.assert_called_once_with(self.device)
        await self.report(False)
        self.assertFalse(self.device.on)

    async def test_new_command_supersedes_previous_and_failed_off_is_observed(self):
        await self.device.turn_on()
        timer = self.loop.call_later.return_value
        await self.device.turn_off()
        timer.cancel.assert_called_once()
        await self.report(True)
        self.assertFalse(self.device.on)
        self.fire_timer()
        await self.report(True)
        self.assertTrue(self.device.on)
        self.assertEqual(self.controller._send_message.call_count, 3)

    async def test_removal_cancels_probe(self):
        await self.device.turn_on()
        self.controller.remove_device(self.device)
        self.loop.call_later.return_value.cancel.assert_called_once()

    async def test_cleanup_cancels_probe(self):
        await self.device.turn_on()
        self.controller.cleanup()
        self.loop.call_later.return_value.cancel.assert_called_once()
