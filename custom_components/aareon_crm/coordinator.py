"""Data coordinator: fetch consumption and import it as external statistics.

Requests and news are fetched in the same refresh but are optional: if they fail,
the consumption import goes on and their last known data stays.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import claims as claims_mod
from . import news as news_mod
from .api import AareonAuthError, AareonClient, AareonError
from .claims import PortalEvent
from .const import (
    CONF_CONTRACTS,
    CONF_NAMES,
    CONF_PORTAL_URL,
    CONF_PREFIX,
    DOMAIN,
    HISTORY_START,
    STORAGE_VERSION,
    UPDATE_INTERVAL,
    storage_key,
)
from .naming import device_name
from .statistics import Months, build_statistics, parse_consumption

_LOGGER = logging.getLogger(__name__)

type AareonConfigEntry = ConfigEntry[AareonCoordinator]


@dataclass
class ContractData:
    """Everything the entities need for one contract."""

    reference: str
    number: str
    name: str
    months: Months = field(default_factory=dict)
    # Rent account balance exactly as the portal reports it (sign meaning unknown).
    balance: float | None = None


@dataclass
class AareonData:
    """Coordinator payload."""

    contracts: dict[str, ContractData]
    last_update: datetime
    # None until the portal answered once (or if it has no request module).
    claims: list[dict[str, Any]] | None = None
    news: list[dict[str, Any]] | None = None
    # Changes found in this refresh; the event entities take them out when they fire.
    claim_events: list[PortalEvent] = field(default_factory=list)
    news_events: list[PortalEvent] = field(default_factory=list)


def _balance(contract: dict[str, Any]) -> float | None:
    """The contract's `balance`, or None if the portal does not report one."""
    try:
        return float(contract["balance"])
    except (KeyError, TypeError, ValueError):
        return None


class AareonCoordinator(DataUpdateCoordinator[AareonData]):
    """Poll the portal every few hours."""

    config_entry: AareonConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AareonConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self._client = AareonClient(
            async_create_clientsession(hass),
            entry.data[CONF_PORTAL_URL],
            entry.data[CONF_USERNAME],
            entry.data[CONF_PASSWORD],
        )
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, storage_key(entry.entry_id)
        )
        self._seen: dict[str, Any] | None = None
        self._failing: set[str] = set()

    async def _async_update_data(self) -> AareonData:
        selected: list[str] = self.config_entry.options.get(
            CONF_CONTRACTS, self.config_entry.data.get(CONF_CONTRACTS, [])
        )
        today = dt_util.now().date()
        try:
            await self._client.async_login()
            try:
                portal_contracts = {
                    c["reference"]: c for c in await self._client.async_get_contracts()
                }
                data: dict[str, ContractData] = {}
                for reference in selected:
                    contract = portal_contracts.get(reference)
                    self._set_missing_issue(reference, contract is None)
                    if contract is None:
                        continue
                    results = await self._client.async_get_consumption(
                        reference, date.fromisoformat(HISTORY_START), today
                    )
                    data[reference] = ContractData(
                        reference=reference,
                        number=str(contract["number"]),
                        name=self._contract_name(contract),
                        months=parse_consumption(results),
                        balance=_balance(contract),
                    )
                claims = await self._fetch_optional("requests", self._client.async_get_claims)
                news = await self._fetch_optional("news", self._client.async_get_news)
            finally:
                await self._client.async_logout()
        except AareonAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AareonError as err:
            raise UpdateFailed(f"Portal request failed: {err}") from err

        for contract in data.values():
            self._import_statistics(contract)
        result = AareonData(contracts=data, last_update=dt_util.utcnow())
        if claims is None:
            result.claims = self.data.claims if self.data else None
        else:
            result.claims = claims
            result.claim_events = await self._track(
                "claims", claims_mod.snapshot(claims), lambda prev: claims_mod.diff(prev, claims)
            )
        if news is None:
            result.news = self.data.news if self.data else None
        else:
            result.news = news_mod.published(news)
            result.news_events = await self._track(
                "news", news_mod.snapshot(news), lambda prev: news_mod.diff(prev, news)
            )
        if claims is not None or news is not None:
            await self._store.async_save(self._seen)
        return result

    async def _fetch_optional[T](self, what: str, fetch: Callable[[], Awaitable[T]]) -> T | None:
        """Fetch an optional part; a failure is logged once and yields None.

        Auth errors are caught too: a portal without the module may answer 403,
        which must not start a reauthentication for a working login.
        """
        try:
            result = await fetch()
        except AareonError as err:
            if what not in self._failing:
                self._failing.add(what)
                _LOGGER.warning("Could not fetch %s, keeping the last data: %s", what, err)
            else:
                _LOGGER.debug("Fetching %s still fails: %s", what, err)
            return None
        if what in self._failing:
            self._failing.discard(what)
            _LOGGER.info("Fetching %s works again", what)
        return result

    async def _track(
        self,
        key: str,
        snapshot: Any,
        changes: Callable[[Any], list[PortalEvent]],
    ) -> list[PortalEvent]:
        """Diff against the persisted snapshot; the first snapshot is only a baseline.

        A failed fetch never gets here, so the snapshot does not move and the
        next successful fetch still reports what changed in between.
        """
        if self._seen is None:
            self._seen = await self._store.async_load() or {}
        previous = self._seen.get(key)
        self._seen[key] = snapshot
        return [] if previous is None else changes(previous)

    def _contract_name(self, contract: dict[str, Any]) -> str:
        """Device name: '<prefix> <name>' if configured, else the portal's label."""
        options = self.config_entry.options
        name = options.get(CONF_NAMES, {}).get(contract["reference"])
        if name:
            return device_name(options.get(CONF_PREFIX, ""), name)
        return contract.get("subLabel") or contract.get("label") or str(contract["number"])

    def _set_missing_issue(self, reference: str, missing: bool) -> None:
        issue_id = f"contract_missing_{self.config_entry.entry_id}_{reference}"
        if missing:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="contract_missing",
                translation_placeholders={"reference": reference},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    def _import_statistics(self, contract: ContractData) -> None:
        """Re-import the full history; rows are upserted by start time."""
        series: dict[str, Any] = build_statistics(contract.months, dt_util.get_default_time_zone())
        for suffix, rows in series.items():
            # Contract numbers like "1234/5678.000012.34" (LEG) contain characters a
            # statistic ID rejects; slugify keeps plain numeric numbers unchanged.
            statistic_id = f"{DOMAIN}:{slugify(contract.number)}_{suffix}"
            metadata = StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=f"Aareon {contract.number} {suffix.replace('_', ' ')}",
                source=DOMAIN,
                statistic_id=statistic_id,
                unit_class="energy",
                unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            )
            async_add_external_statistics(self.hass, metadata, rows)
