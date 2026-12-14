"""Event entities: changes to the tenant's requests."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .claims import EVENT_TYPES
from .coordinator import AareonConfigEntry, AareonCoordinator
from .entity import portal_device

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AareonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the request event entity on the portal device."""
    async_add_entities([AareonRequestEvent(entry.runtime_data)])


class AareonRequestEvent(CoordinatorEntity[AareonCoordinator], EventEntity):
    """Fires `created`, `status_changed` or `landlord_response` per changed request."""

    _attr_has_entity_name = True
    _attr_translation_key = "request_update"
    _attr_event_types = EVENT_TYPES

    def __init__(self, coordinator: AareonCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_request_update"
        self._attr_device_info = portal_device(entry)

    async def async_added_to_hass(self) -> None:
        """Fire what the first refresh found (for example replies during a restart)."""
        await super().async_added_to_hass()
        # State writes are dropped until the platform marks the entity added, which
        # happens right after this method returns.
        self.hass.loop.call_soon(self._fire_pending)

    @callback
    def _handle_coordinator_update(self) -> None:
        self._fire_pending()
        super()._handle_coordinator_update()

    @callback
    def _fire_pending(self) -> None:
        # Taken out of the list, so a reload of the platform does not fire them again.
        events = self.coordinator.data.claim_events
        while events:
            event = events.pop(0)
            self._trigger_event(event.event_type, event.data)
            self.async_write_ha_state()
