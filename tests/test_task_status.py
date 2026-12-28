from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from spuelmett_boinc.boinc_control import BoincControl
from spuelmett_boinc.const import (
    AVERAGE_PROGRESS_RATE,
    NAME,
    RUNNING_TASK_COUNT,
    TASK_MODE,
    TASK_SUSPEND_REASON,
    TOTAL_TASK_COUNT,
)
from spuelmett_boinc.coordinator import BoincCoordinator
from spuelmett_boinc.pyboinc.pyboinc.rpc_client import RPCClient
from spuelmett_boinc.sensor import SENSORS, BoincSensor


class TaskStatusTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        hass = HomeAssistant(config_dir=".")
        entry = Mock(spec=ConfigEntry, data={NAME: "Test"})
        boinc = BoincControl("boinc.example", "password", 120)
        self.rpc = AsyncMock(spec=RPCClient)
        self.rpc.authorize.return_value = True
        self.rpc.get_results.return_value = [
            {"active_task": {"active_task_state": 9, "progress_rate": 0.25}},
            {},
        ]
        self.rpc.get_cc_status.return_value = {
            "task_mode": 2,
            "task_suspend_reason": 2,
        }
        self.init_rpc = self.enterContext(
            patch("spuelmett_boinc.boinc_control.init_rpc_client", return_value=self.rpc)
        )
        self.coordinator = BoincCoordinator(hass, entry, boinc)
        self.sensors = {
            description.key: BoincSensor(self.coordinator, description)
            for description in SENSORS
        }

    async def test_auto_and_suspension_are_reported_separately(self):
        await self.coordinator.async_refresh()

        self.init_rpc.assert_awaited_once()
        self.rpc.authorize.assert_awaited_once()
        self.rpc.get_results.assert_awaited_once()
        self.rpc.get_cc_status.assert_awaited_once()
        self.assertEqual(self.sensors[TASK_MODE].native_value, "auto")
        self.assertEqual(self.sensors[TASK_SUSPEND_REASON].native_value, "user_active")
        self.assertEqual(self.sensors[TASK_MODE].device_class, SensorDeviceClass.ENUM)
        self.assertIsNone(self.sensors[TASK_MODE].state_class)
        self.assertEqual(self.sensors[TOTAL_TASK_COUNT].native_value, 2)
        self.assertEqual(
            self.sensors[TOTAL_TASK_COUNT].state_class, SensorStateClass.MEASUREMENT
        )
        self.assertEqual(self.sensors[RUNNING_TASK_COUNT].native_value, 0)
        self.assertEqual(self.sensors[AVERAGE_PROGRESS_RATE].native_value, 0.25)

        self.rpc.get_results.return_value = "\n"
        self.rpc.get_cc_status.return_value = {"task_mode": 3, "task_suspend_reason": 0}
        await self.coordinator.async_refresh()

        self.assertEqual(self.sensors[TASK_MODE].native_value, "never")
        self.assertEqual(self.sensors[TASK_SUSPEND_REASON].native_value, "none")
        self.assertEqual(self.sensors[TOTAL_TASK_COUNT].native_value, 0)

    async def test_unrecognized_code_and_invalid_field(self):
        self.rpc.get_cc_status.return_value = {
            "task_mode": True,
            "task_suspend_reason": 99999,
        }
        with self.assertLogs("spuelmett_boinc.boinc_control", "WARNING"):
            await self.coordinator.async_refresh()

        self.assertFalse(self.sensors[TASK_MODE].available)
        reason = self.sensors[TASK_SUSPEND_REASON]
        self.assertTrue(reason.available)
        self.assertEqual(reason.native_value, "unrecognized")

    async def test_status_failure_keeps_task_sensors_updating(self):
        await self.coordinator.async_refresh()
        self.rpc.get_results.return_value = [{}]
        self.rpc.get_cc_status.side_effect = ConnectionResetError("Connection closed")

        with self.assertLogs("spuelmett_boinc.boinc_control", "WARNING"):
            await self.coordinator.async_refresh()

        self.assertFalse(self.sensors[TASK_MODE].available)
        self.assertFalse(self.sensors[TASK_SUSPEND_REASON].available)
        self.assertEqual(self.sensors[TOTAL_TASK_COUNT].native_value, 1)
