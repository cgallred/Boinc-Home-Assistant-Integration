from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from xml.etree.ElementTree import fromstring

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from spuelmett_boinc.boinc_control import BoincControl
from spuelmett_boinc.const import (
    AVERAGE_PROGRESS_RATE,
    GPU_MODE,
    GPU_SUSPEND_REASON,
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
        self.rpc = RPCClient("boinc.example")
        self.rpc.authorize = AsyncMock(return_value=True)
        self.rpc.get_results = AsyncMock(
            return_value=[
                {"active_task": {"active_task_state": 9, "progress_rate": 0.25}},
                {},
            ]
        )
        self.rpc._request = AsyncMock()
        self.set_status_reply("""
            <task_mode>2</task_mode>
            <task_suspend_reason>2</task_suspend_reason>
            <gpu_mode>1</gpu_mode>
            <gpu_mode_perm>3</gpu_mode_perm>
            <gpu_suspend_reason>0</gpu_suspend_reason>
        """)
        self.init_rpc = self.enterContext(
            patch("spuelmett_boinc.boinc_control.init_rpc_client", return_value=self.rpc)
        )
        self.coordinator = BoincCoordinator(hass, entry, boinc)
        self.sensors = {
            description.key: BoincSensor(self.coordinator, description)
            for description in SENSORS
        }

    def set_status_reply(self, fields):
        self.rpc._request.return_value = fromstring(f"<cc_status>{fields}</cc_status>")

    def test_suggested_object_ids_preserve_unique_ids(self):
        for key, unique_id, suggested_object_id in (
            (TOTAL_TASK_COUNT, "Test_total_task", "boinc_Test_total_task"),
            (GPU_MODE, "Test_gpu_mode", "boinc_Test_gpu_mode"),
        ):
            with self.subTest(key=key):
                sensor = self.sensors[key]
                self.assertEqual(sensor.unique_id, unique_id)
                self.assertEqual(sensor.suggested_object_id, suggested_object_id)

    async def test_auto_and_suspension_are_reported_separately(self):
        await self.coordinator.async_refresh()

        self.init_rpc.assert_awaited_once()
        self.rpc.authorize.assert_awaited_once()
        self.rpc.get_results.assert_awaited_once()
        self.rpc._request.assert_awaited_once()
        self.assertEqual(self.rpc._request.await_args.args[0].tag, "get_cc_status")
        self.assertEqual(self.sensors[TASK_MODE].native_value, "auto")
        self.assertEqual(self.sensors[TASK_SUSPEND_REASON].native_value, "user_active")
        self.assertEqual(self.sensors[TASK_MODE].device_class, SensorDeviceClass.ENUM)
        self.assertIsNone(self.sensors[TASK_MODE].state_class)
        self.assertEqual(self.sensors[GPU_MODE].native_value, "always")
        self.assertEqual(self.sensors[GPU_SUSPEND_REASON].native_value, "none")
        for key in (GPU_MODE, GPU_SUSPEND_REASON):
            self.assertTrue(self.sensors[key].available)
            self.assertEqual(self.sensors[key].device_class, SensorDeviceClass.ENUM)
            self.assertIsNone(self.sensors[key].state_class)
        self.assertEqual(self.sensors[TOTAL_TASK_COUNT].native_value, 2)
        self.assertEqual(
            self.sensors[TOTAL_TASK_COUNT].state_class, SensorStateClass.MEASUREMENT
        )
        self.assertEqual(self.sensors[RUNNING_TASK_COUNT].native_value, 0)
        self.assertEqual(self.sensors[AVERAGE_PROGRESS_RATE].native_value, 0.25)

        self.rpc.get_results.return_value = "\n"
        self.set_status_reply("""
            <task_mode>3</task_mode>
            <task_suspend_reason>0</task_suspend_reason>
            <gpu_mode>99999</gpu_mode>
            <gpu_suspend_reason>99999</gpu_suspend_reason>
        """)
        await self.coordinator.async_refresh()

        self.assertEqual(self.sensors[TASK_MODE].native_value, "never")
        self.assertEqual(self.sensors[TASK_SUSPEND_REASON].native_value, "none")
        self.assertEqual(self.sensors[TOTAL_TASK_COUNT].native_value, 0)
        for key in (GPU_MODE, GPU_SUSPEND_REASON):
            self.assertTrue(self.sensors[key].available)
            self.assertEqual(self.sensors[key].native_value, "unrecognized")

    async def test_unrecognized_code_and_invalid_field(self):
        self.set_status_reply("""
            <task_mode/>
            <task_suspend_reason>99999</task_suspend_reason>
            <gpu_mode>1</gpu_mode>
            <gpu_suspend_reason>0</gpu_suspend_reason>
        """)
        with self.assertLogs("spuelmett_boinc.boinc_control", "WARNING"):
            await self.coordinator.async_refresh()

        self.assertFalse(self.sensors[TASK_MODE].available)
        reason = self.sensors[TASK_SUSPEND_REASON]
        self.assertTrue(reason.available)
        self.assertEqual(reason.native_value, "unrecognized")

    async def test_gpu_fields_are_independently_available(self):
        for gpu_fields, expected_mode, expected_reason in (
            ("<gpu_suspend_reason>4</gpu_suspend_reason>", None, "user_req"),
            ("<gpu_mode>1</gpu_mode>", "always", None),
            (
                "<gpu_mode>invalid</gpu_mode><gpu_suspend_reason>4</gpu_suspend_reason>",
                None,
                "user_req",
            ),
        ):
            with self.subTest(gpu_fields=gpu_fields):
                self.set_status_reply(f"""
                    <task_mode>2</task_mode>
                    <task_suspend_reason>2</task_suspend_reason>
                    <gpu_mode_perm>3</gpu_mode_perm>
                    {gpu_fields}
                """)
                with self.assertLogs("spuelmett_boinc.boinc_control", "WARNING"):
                    await self.coordinator.async_refresh()

                for key, state in (
                    (GPU_MODE, expected_mode),
                    (GPU_SUSPEND_REASON, expected_reason),
                ):
                    self.assertEqual(self.sensors[key].available, state is not None, key)
                    self.assertEqual(self.sensors[key].native_value, state, key)
                self.assertEqual(self.sensors[TASK_MODE].native_value, "auto")
                self.assertEqual(
                    self.sensors[TASK_SUSPEND_REASON].native_value, "user_active"
                )
                self.assertEqual(self.sensors[TOTAL_TASK_COUNT].native_value, 2)

    async def test_status_failure_keeps_task_sensors_updating(self):
        await self.coordinator.async_refresh()
        self.rpc.get_results.return_value = [{}]
        self.rpc._request.side_effect = ConnectionResetError("Connection closed")

        with self.assertLogs("spuelmett_boinc.boinc_control", "WARNING"):
            await self.coordinator.async_refresh()

        self.assertFalse(self.sensors[TASK_MODE].available)
        self.assertFalse(self.sensors[TASK_SUSPEND_REASON].available)
        self.assertFalse(self.sensors[GPU_MODE].available)
        self.assertFalse(self.sensors[GPU_SUSPEND_REASON].available)
        self.assertEqual(self.sensors[TOTAL_TASK_COUNT].native_value, 1)
