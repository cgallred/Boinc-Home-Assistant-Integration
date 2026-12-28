from dataclasses import dataclass
import logging

from .const import (
    AVERAGE_PROGRESS_RATE,
    GPU_MODE,
    GPU_SUSPEND_REASON,
    RUNNING_TASK_COUNT,
    TASK_MODE,
    TASK_SUSPEND_REASON,
    TOTAL_TASK_COUNT,
)
from .coordinator import BoincCoordinator
from .pyboinc.pyboinc._constants import Constants, SUSPEND_REASON
from .pyboinc.pyboinc.rpc_client import Mode
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.components.sensor.const import SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

_LOGGER = logging.getLogger(__name__)

TASK_MODES = {
    Constants.RUN_MODE_ALWAYS: Mode.ALWAYS.value,
    Constants.RUN_MODE_AUTO: Mode.AUTO.value,
    Constants.RUN_MODE_NEVER: Mode.NEVER.value,
}
TASK_SUSPEND_REASONS = {
    0: "none",
    **{
        reason.value: reason.name.removeprefix("SUSPEND_REASON_").lower()
        for reason in SUSPEND_REASON
    },
}
UNRECOGNIZED = "unrecognized"


@dataclass
class RunningTaskEntityDescription(SensorEntityDescription):
    """Provide a description of the sensor."""

    # For backwards compat, allow description to override unique ID key to use
    unique_id: str | None = None
    state_by_code: dict[int, str] | None = None


SENSORS = (
    RunningTaskEntityDescription(
        key=RUNNING_TASK_COUNT,
        translation_key="task_running",
        unique_id="taskrunning",
        # No unit, it's extracted from response.
    ),
    RunningTaskEntityDescription(
        key=TOTAL_TASK_COUNT,
        translation_key="task_total",
        unique_id="tasktotal",
        # No unit, it's extracted from response.
    ),
    RunningTaskEntityDescription(
        key=AVERAGE_PROGRESS_RATE,
        translation_key="average_progress_rate",
        unique_id="average_progress_rate",
        # No unit, it's extracted from response.
    ),
    RunningTaskEntityDescription(
        key=TASK_MODE,
        translation_key=TASK_MODE,
        options=[*TASK_MODES.values(), UNRECOGNIZED],
        state_by_code=TASK_MODES,
    ),
    RunningTaskEntityDescription(
        key=TASK_SUSPEND_REASON,
        translation_key=TASK_SUSPEND_REASON,
        options=[*TASK_SUSPEND_REASONS.values(), UNRECOGNIZED],
        state_by_code=TASK_SUSPEND_REASONS,
    ),
    RunningTaskEntityDescription(
        key=GPU_MODE,
        translation_key=GPU_MODE,
        options=[*TASK_MODES.values(), UNRECOGNIZED],
        state_by_code=TASK_MODES,
    ),
    RunningTaskEntityDescription(
        key=GPU_SUSPEND_REASON,
        translation_key=GPU_SUSPEND_REASON,
        options=[*TASK_SUSPEND_REASONS.values(), UNRECOGNIZED],
        state_by_code=TASK_SUSPEND_REASONS,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensor."""
    coordinator = entry.runtime_data

    async_add_entities(
        [BoincSensor(coordinator, description) for description in SENSORS], False
    )


class BoincSensor(CoordinatorEntity[BoincCoordinator], SensorEntity):
    """Implementation of the sensor."""

    entity_description: RunningTaskEntityDescription
    _attr_has_entity_name = True
    _attr_icon = "mdi:numeric"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = None
    _attr_device_class = None

    def __init__(
        self, coordinator: BoincCoordinator, description: RunningTaskEntityDescription
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        client_name = coordinator.get_entry_name()
        self._attr_unique_id = f"{client_name}_{description.key}"
        if description.state_by_code is not None:
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_state_class = None
            self._attr_translation_placeholders = {"client": client_name}

    @property
    def suggested_object_id(self) -> str:
        return f"boinc_{self.unique_id}"

    @property
    def available(self) -> bool:
        if self.entity_description.state_by_code is None:
            return True
        return super().available and self.entity_description.key in self.coordinator.data

    @property
    def native_value(self) -> int | float | str | None:
        """Return sensor state."""
        value = self.coordinator.data.get(self.entity_description.key)
        if (state_by_code := self.entity_description.state_by_code) is None:
            return value
        if isinstance(value, int):
            return state_by_code.get(value, UNRECOGNIZED)
        return None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
