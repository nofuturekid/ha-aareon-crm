"""Sensors: last complete month per contract and service."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import claims, news
from .const import CONF_PORTAL_URL, DOMAIN, SERVICE_KEYS
from .coordinator import AareonConfigEntry, AareonCoordinator, ContractData
from .entity import portal_device
from .statistics import last_complete_month

PARALLEL_UPDATES = 0

CONSUMPTION_SENSORS = [
    SensorEntityDescription(
        key=f"{service}{suffix}",
        translation_key=f"{service}{suffix}",
        # No state class: the value is one month's amount, not a meter reading or a
        # measurement; long-term data comes from the external aareon_crm:* statistics.
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
    )
    for service in SERVICE_KEYS.values()
    for suffix in ("", "_standardized")
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AareonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create sensors for every service a contract actually has data for."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        AareonLastUpdateSensor(coordinator),
        AareonOpenRequestsSensor(coordinator),
        AareonLatestNewsSensor(coordinator),
    ]
    for reference, contract in coordinator.data.contracts.items():
        for description in CONSUMPTION_SENSORS:
            service = description.key.removesuffix("_standardized")
            if service in contract.months:
                entities.append(AareonConsumptionSensor(coordinator, reference, description))
        if contract.balance is not None:
            entities.append(AareonBalanceSensor(coordinator, reference))
    async_add_entities(entities)


def _contract_device(contract: ContractData) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, contract.number)},
        name=contract.name,
        manufacturer="Aareon",
        model="Mieterportal",
        entry_type=DeviceEntryType.SERVICE,
    )


class AareonConsumptionSensor(CoordinatorEntity[AareonCoordinator], SensorEntity):
    """Consumption of the last complete month."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: AareonCoordinator,
        reference: str,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._reference = reference
        contract = coordinator.data.contracts[reference]
        self._attr_unique_id = f"{contract.number}_{description.key}"
        self._attr_device_info = _contract_device(contract)

    def _last(self):
        contract = self.coordinator.data.contracts.get(self._reference)
        if contract is None:
            return None
        key = self.entity_description.key
        service = key.removesuffix("_standardized")
        return last_complete_month(contract.months.get(service, {}), dt_util.now().date())

    @property
    def available(self) -> bool:
        """Unavailable while the contract is missing or has no data."""
        return super().available and self._last() is not None

    @property
    def native_value(self) -> float | None:
        """Amount of the last complete month."""
        last = self._last()
        if last is None:
            return None
        value = last[1]
        if self.entity_description.key.endswith("_standardized"):
            return value.standardized
        return value.amount

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Month the value belongs to."""
        last = self._last()
        if last is None:
            return None
        return {"period": last[0], "estimated": last[1].estimated}


class AareonBalanceSensor(CoordinatorEntity[AareonCoordinator], SensorEntity):
    """Rent account balance of a contract, as the portal shows it."""

    _attr_has_entity_name = True
    _attr_translation_key = "balance"
    _attr_device_class = SensorDeviceClass.MONETARY
    # ISO 4217 code, as the monetary device class expects.
    _attr_native_unit_of_measurement = "EUR"
    # Financial data: only shown once the user enables it on purpose.
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: AareonCoordinator, reference: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._reference = reference
        contract = coordinator.data.contracts[reference]
        self._attr_unique_id = f"{contract.number}_balance"
        self._attr_device_info = _contract_device(contract)

    @property
    def available(self) -> bool:
        """Unavailable while the contract is missing or reports no balance."""
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        """Balance as reported; the sign is not reinterpreted."""
        contract = self.coordinator.data.contracts.get(self._reference)
        return None if contract is None else contract.balance


class AareonLastUpdateSensor(CoordinatorEntity[AareonCoordinator], SensorEntity):
    """Time of the last successful portal update."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_update"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AareonCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_last_update"
        self._attr_device_info = portal_device(entry)

    @property
    def native_value(self) -> datetime:
        """Timestamp of the last successful update."""
        return self.coordinator.data.last_update


class AareonOpenRequestsSensor(CoordinatorEntity[AareonCoordinator], SensorEntity):
    """Number of requests that are not closed; attributes carry no request content."""

    _attr_has_entity_name = True
    _attr_translation_key = "open_requests"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: AareonCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_open_requests"
        self._attr_device_info = portal_device(entry)

    @property
    def available(self) -> bool:
        """Unavailable until the portal returned the requests once."""
        return super().available and self.coordinator.data.claims is not None

    @property
    def native_value(self) -> int | None:
        """Requests whose status is not closed."""
        items = self.coordinator.data.claims
        if items is None:
            return None
        return sum(not claims.is_closed(c) for c in items)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Counts and the latest request's date and subject."""
        items = self.coordinator.data.claims
        return None if items is None else claims.summary(items)


class AareonLatestNewsSensor(CoordinatorEntity[AareonCoordinator], SensorEntity):
    """Title of the newest published news item."""

    _attr_has_entity_name = True
    _attr_translation_key = "latest_news"

    def __init__(self, coordinator: AareonCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_latest_news"
        self._attr_device_info = portal_device(entry)

    def _latest(self) -> dict[str, Any] | None:
        items = self.coordinator.data.news
        return items[0] if items else None

    @property
    def available(self) -> bool:
        """Unavailable until the portal returned the news once."""
        return super().available and self.coordinator.data.news is not None

    @property
    def native_value(self) -> str | None:
        """Title, cut to the 255 characters a state may have."""
        latest = self._latest()
        if latest is None:
            return None
        return news.plain_text(latest["attributes"].get("title"), news.STATE_LENGTH)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Publication date and link to the item in the portal."""
        latest = self._latest()
        if latest is None:
            return None
        return {
            "published": latest["attributes"].get("created"),
            "url": news.link(self.coordinator.config_entry.data[CONF_PORTAL_URL], latest),
        }
