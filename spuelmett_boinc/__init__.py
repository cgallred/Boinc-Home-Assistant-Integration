"""The Boinc Control integration."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.event import async_track_time_interval

from .boinc_control import BoincControl
from .const import BOINC_IP, CHECKPOINTING, DOMAIN, NAME, PASSWORD
from .coordinator import BoincCoordinator

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # create object to manage boinc
    name = entry.data.get(
        NAME, "default"
    )  # use default value, when upgrading from a version with no name in the input
    ip = entry.data[BOINC_IP]
    password = entry.data[PASSWORD]
    checkpoint_time = entry.options["checkpoint_time"]

    boinc = BoincControl(ip, password, checkpoint_time)
    coordinator = BoincCoordinator(hass, entry, boinc)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    platform_ready = False
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        sensor_platform = next(
            (
                platform
                for platform in reversed(async_get_platforms(hass, DOMAIN))
                if platform.config_entry is entry and platform.domain == Platform.SENSOR
            ),
            None,
        )
        # Home Assistant logs forwarded setup failures without returning a result.
        platform_ready = sensor_platform is not None and sensor_platform._setup_complete
        if not platform_ready:
            if sensor_platform is not None:
                await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
            raise ConfigEntryError("BOINC sensor platform failed to set up")
    finally:
        if not platform_ready:
            del entry.runtime_data

    entry.async_on_unload(entry.add_update_listener(async_update_options))

    # Register Services that can be called from automations or scripts
    async def start_boinc(call: ServiceCall) -> None:
        await boinc.start_boinc()

    async def stop_boinc(call: ServiceCall) -> None:
        await boinc.stop_boinc()

    async def soft_stop_boinc(call: ServiceCall) -> None:
        await boinc.soft_stop_boinc()

    async def soft_stop_check(call: ServiceCall) -> None:
        await boinc.update()

    async def start_gpu(call: ServiceCall) -> None:
        await boinc.start_gpu()

    async def stop_gpu(call: ServiceCall) -> None:
        await boinc.stop_gpu()

    service_name_suffix = str(name).replace("-", "_").lower()
    services = {
        f"start_boinc_{service_name_suffix}": start_boinc,
        f"stop_boinc_{service_name_suffix}": stop_boinc,
        f"soft_stop_boinc_{service_name_suffix}": soft_stop_boinc,
        f"soft_stop_check_{service_name_suffix}": soft_stop_check,
        f"start_gpu_{service_name_suffix}": start_gpu,
        f"stop_gpu_{service_name_suffix}": stop_gpu,
    }

    @callback
    def remove_services() -> None:
        registered_services = hass.services.async_services().get(DOMAIN, {})
        for service_name, handler in services.items():
            registered_service = registered_services.get(service_name)
            # A later entry may have registered the same name.
            if (
                registered_service is not None
                and registered_service.job.target is handler
            ):
                hass.services.async_remove(DOMAIN, service_name)

    entry.async_on_unload(remove_services)
    for service_name, handler in services.items():
        hass.services.async_register(DOMAIN, service_name, handler)

    async def update_check(_now: datetime) -> None:
        await boinc.update()

    entry.async_on_unload(
        async_track_time_interval(
            hass, update_check, timedelta(minutes=1), cancel_on_shutdown=True
        )
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Update options."""
    checkpoint_time = entry.options[CHECKPOINTING]
    entry.runtime_data.boinc.set_checkpoint_time(checkpoint_time)
