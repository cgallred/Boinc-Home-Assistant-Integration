from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from homeassistant import loader
from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry, entity_registry, frame
from homeassistant.helpers.update_coordinator import UpdateFailed

import spuelmett_boinc
from spuelmett_boinc import sensor
from spuelmett_boinc.boinc_control import BoincControl
from spuelmett_boinc.const import BOINC_IP, CHECKPOINTING, DOMAIN, NAME, PASSWORD


ACTIONS = {
    "start_boinc": "start_boinc",
    "stop_boinc": "stop_boinc",
    "soft_stop_boinc": "soft_stop_boinc",
    "soft_stop_check": "update",
    "start_gpu": "start_gpu",
    "stop_gpu": "stop_gpu",
}


class EntryLifecycleTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = HomeAssistant(config_dir=self.enterContext(TemporaryDirectory()))
        self.addAsyncCleanup(self.hass.async_block_till_done)
        loader.async_setup(self.hass)
        frame.async_setup(self.hass)
        self.hass.config_entries = ConfigEntries(self.hass, {})
        await self.hass.config_entries.async_initialize()
        if hasattr(device_registry, "async_setup"):
            device_registry.async_setup(self.hass)
        await device_registry.async_load(self.hass)
        await entity_registry.async_load(self.hass)

        # The test imports the integration from the repo rather than custom_components.
        path = Path(spuelmett_boinc.__file__).parent
        integration = loader.Integration(
            self.hass,
            DOMAIN,
            path,
            json.loads((path / "manifest.json").read_text(encoding="utf-8")),
            {item.name for item in path.iterdir()},
        )
        self.hass.data[loader.DATA_INTEGRATIONS][DOMAIN] = integration
        self.hass.config.components.add(DOMAIN)
        self.clients = {}
        self.timers = {}
        self.cancelled_timers = []
        self.enterContext(
            patch.object(
                spuelmett_boinc,
                "BoincControl",
                side_effect=lambda host, _password, _checkpoint: self.clients[host],
            )
        )
        self.enterContext(
            patch.object(
                spuelmett_boinc, "async_track_time_interval", self.track_timer
            )
        )

    def track_timer(self, hass, action, interval, *, cancel_on_shutdown):
        self.timers[action] = (interval, cancel_on_shutdown)

        def cancel():
            del self.timers[action]
            self.cancelled_timers.append(action)

        return cancel

    def make_entry(self, host, name=None):
        boinc = self.clients[host] = Mock(spec=BoincControl)
        boinc.get_results_and_status.return_value = ([], {})
        boinc.get_running_task_count.return_value = 0
        boinc.get_total_task_count.return_value = 0
        boinc.average_progress_rate.return_value = 0
        data = {BOINC_IP: host, PASSWORD: "password"}
        if name is not None:
            data[NAME] = name
        entry = ConfigEntry(
            data=data,
            discovery_keys=MappingProxyType({}),
            domain=DOMAIN,
            minor_version=1,
            options={CHECKPOINTING: 120},
            source="user",
            subentries_data=None,
            title=host,
            unique_id=None,
            version=1,
        )
        return entry, boinc

    async def setup_entry(self, entry):
        entries = self.hass.config_entries
        if entries.async_get_entry(entry.entry_id) is None:
            await entries.async_add(entry)
        else:
            await entries.async_reload(entry.entry_id)

    async def unload_entry(self, entry):
        return await self.hass.config_entries.async_unload(entry.entry_id)

    def assert_actions(self, *suffixes):
        self.assertEqual(
            set(self.hass.services.async_services().get(DOMAIN, ())),
            {f"{action}_{suffix}" for suffix in suffixes for action in ACTIONS},
        )

    def assert_no_registrations(self, entry):
        self.assert_actions()
        self.assertEqual(self.timers, {})
        self.assertEqual(self.cancelled_timers, [])
        self.assertEqual(entry.update_listeners, [])
        self.assertNotIn(DOMAIN, self.hass.data)

    async def assert_loads_once(self, entry, suffix):
        await self.setup_entry(entry)
        self.assertEqual(entry.state, ConfigEntryState.LOADED)
        self.assert_actions(suffix)
        self.assertEqual(list(self.timers.values()), [(timedelta(minutes=1), True)])
        self.assertEqual(len(entry.update_listeners), 1)

    async def test_failed_first_refresh_can_retry_without_leaking_registrations(self):
        entry, boinc = self.make_entry("alpha.example", "Alpha-PC")
        boinc.get_results_and_status.side_effect = [UpdateFailed("offline"), ([], {})]

        await self.setup_entry(entry)

        self.assertEqual(entry.state, ConfigEntryState.SETUP_RETRY)
        self.assert_no_registrations(entry)
        self.assertFalse(hasattr(entry, "runtime_data"))
        await self.assert_loads_once(entry, "alpha_pc")

    async def test_failed_sensor_setup_can_retry_without_leaking_registrations(self):
        other, _ = self.make_entry("beta.example", "Beta-PC")
        await self.assert_loads_once(other, "beta_pc")
        (other_timer,) = self.timers
        other_sensor = self.hass.states.get("sensor.boinc_beta_pc_total_task")
        self.assertIsNotNone(other_sensor)
        entry, boinc = self.make_entry("alpha.example", "Alpha-PC")

        async def fail_setup(hass, sensor_entry, async_add_entities):
            self.assertIs(sensor_entry.runtime_data.boinc, boinc)
            self.assert_actions("beta_pc")
            self.assertEqual(list(self.timers), [other_timer])
            self.assertEqual(sensor_entry.update_listeners, [])
            raise RuntimeError("sensor setup failed")

        with (
            patch.object(sensor, "async_setup_entry", fail_setup),
            self.assertLogs(level="ERROR") as logs,
        ):
            await self.setup_entry(entry)

        self.assertIn("sensor setup failed", "\n".join(logs.output))
        self.assertEqual(entry.state, ConfigEntryState.SETUP_ERROR)
        self.assert_actions("beta_pc")
        self.assertEqual(list(self.timers), [other_timer])
        self.assertEqual(self.cancelled_timers, [])
        self.assertEqual(entry.update_listeners, [])
        self.assertNotIn(DOMAIN, self.hass.data)
        self.assertFalse(hasattr(entry, "runtime_data"))
        self.assertIsNone(self.hass.states.get("sensor.boinc_alpha_pc_total_task"))
        self.assertIs(
            self.hass.states.get("sensor.boinc_beta_pc_total_task"), other_sensor
        )

        await self.setup_entry(entry)
        self.assertEqual(entry.state, ConfigEntryState.LOADED)
        self.assert_actions("alpha_pc", "beta_pc")
        self.assertIsNotNone(self.hass.states.get("sensor.boinc_alpha_pc_total_task"))
        self.assertEqual(list(self.timers.values()), [(timedelta(minutes=1), True)] * 2)
        self.assertEqual(len(entry.update_listeners), 1)

    async def test_failed_unload_keeps_actions_timer_and_options_listener(self):
        entry, boinc = self.make_entry("alpha.example", "Alpha-PC")
        await self.assert_loads_once(entry, "alpha_pc")
        (timer,) = self.timers

        with patch.object(ConfigEntries, "async_unload_platforms", return_value=False):
            self.assertFalse(await self.unload_entry(entry))

        self.assert_actions("alpha_pc")
        self.assertEqual(list(self.timers), [timer])
        self.assertEqual(self.cancelled_timers, [])
        self.assertEqual(len(entry.update_listeners), 1)
        await timer(datetime.now(timezone.utc))
        boinc.update.assert_awaited_once()

    async def test_successful_unload_preserves_other_entry_registrations(self):
        first, first_boinc = self.make_entry("alpha.example", "Alpha-PC")
        second, second_boinc = self.make_entry("beta.example")
        await self.setup_entry(first)
        await self.setup_entry(second)
        first_timer, second_timer = self.timers
        self.assert_actions("alpha_pc", "default")
        for action, method in ACTIONS.items():
            await self.hass.services.async_call(
                DOMAIN, f"{action}_alpha_pc", blocking=True
            )
            getattr(first_boinc, method).assert_awaited_once()
            getattr(second_boinc, method).assert_not_awaited()

        self.assertTrue(await self.unload_entry(first))
        self.assert_actions("default")
        self.assertEqual(list(self.timers), [second_timer])
        self.assertEqual(self.cancelled_timers, [first_timer])
        self.assertEqual(first.update_listeners, [])
        self.hass.config_entries.async_update_entry(second, options={CHECKPOINTING: 45})
        await self.hass.async_block_till_done()
        second_boinc.set_checkpoint_time.assert_called_once_with(45)
        first_boinc.set_checkpoint_time.assert_not_called()

        self.assertTrue(await self.unload_entry(second))
        self.assert_actions()
        self.assertEqual(self.timers, {})
        self.assertEqual(self.cancelled_timers, [first_timer, second_timer])

    async def test_unloading_replaced_action_handlers_keeps_current_handlers(self):
        first, _ = self.make_entry("alpha.example", "Alpha-PC")
        second, second_boinc = self.make_entry("beta.example", "alpha_pc")
        await self.setup_entry(first)
        await self.setup_entry(second)
        first_timer, second_timer = self.timers

        self.assertTrue(await self.unload_entry(first))
        self.assert_actions("alpha_pc")
        self.assertEqual(list(self.timers), [second_timer])
        self.assertEqual(self.cancelled_timers, [first_timer])
        await self.hass.services.async_call(DOMAIN, "start_boinc_alpha_pc", blocking=True)
        second_boinc.start_boinc.assert_awaited_once()

        self.assertTrue(await self.unload_entry(second))
        self.assert_actions()
