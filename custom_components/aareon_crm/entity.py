"""Device info shared by the platforms."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from .const import DOMAIN


def portal_device(entry: ConfigEntry) -> DeviceInfo:
    """The account-level device (last update, requests)."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Aareon",
        model="Mieterportal",
        entry_type=DeviceEntryType.SERVICE,
    )
