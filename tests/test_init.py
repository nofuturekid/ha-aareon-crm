"""Setup, coordinator, sensors, statistics import, diagnostics."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.components.diagnostics import REDACTED
from homeassistant.components.recorder.statistics import valid_statistic_id
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.aareon_crm.const import (
    CONF_CONTRACTS,
    CONF_NAMES,
    CONF_PREFIX,
    DOMAIN,
)

from .conftest import FLAT_REF, load, mock_portal

STATS = "custom_components.aareon_crm.coordinator.async_add_external_statistics"


async def test_setup_imports_statistics_and_creates_sensors(
    hass, aioclient_mock, mock_entry: MockConfigEntry, freezer
):
    freezer.move_to("2026-10-20 12:00:00+02:00")
    mock_portal(aioclient_mock)
    mock_entry.add_to_hass(hass)
    with patch(STATS) as add_stats:
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED

    imported = {c.args[1]["statistic_id"]: c for c in add_stats.call_args_list}
    assert set(imported) == {
        "aareon_crm:10001_heating",
        "aareon_crm:10001_heating_standardized",
        "aareon_crm:10001_hot_water",
        "aareon_crm:10001_hot_water_standardized",
        "aareon_crm:10002_heating",
        "aareon_crm:10002_heating_standardized",
    }
    meta = imported["aareon_crm:10001_heating"].args[1]
    assert meta["source"] == DOMAIN and meta["has_sum"] and meta["unit_of_measurement"] == "kWh"
    assert len(imported["aareon_crm:10001_heating"].args[2]) >= 55

    heating = hass.states.get("sensor.example_st_1_12345_town_flat_heating")
    assert heating is not None
    assert heating.attributes["period"] == "2026-09"
    assert hass.states.get("sensor.example_st_2_12345_town_workshop_hot_water") is None
    assert hass.states.get("sensor.example_st_2_12345_town_workshop_heating") is not None
    last = hass.states.get("sensor.portal_example_com_last_successful_update")
    assert last is not None and last.state.startswith("2026-10-20")


async def test_statistic_ids_are_valid_for_contract_numbers_with_separators(
    hass, aioclient_mock, mock_entry: MockConfigEntry, freezer
):
    # LEG Wohnen contract numbers look like "1234/5678.000012.34" (issue #3). The
    # recorder rejects "/" and "." in a statistic ID and the import failed on every
    # update. Plain numeric numbers must keep their ID, or existing installations
    # would lose the link to their imported history.
    freezer.move_to("2026-10-20 12:00:00+02:00")
    contracts = load("contracts.json")
    contracts[0]["number"] = "1234/5678.000012.34"
    mock_portal(aioclient_mock, contracts=contracts)
    mock_entry.add_to_hass(hass)
    with patch(STATS) as add_stats:
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

    ids = {c.args[1]["statistic_id"] for c in add_stats.call_args_list}
    assert "aareon_crm:1234_5678_000012_34_heating" in ids
    assert "aareon_crm:10002_heating" in ids
    assert all(valid_statistic_id(i) for i in ids)


async def test_consumption_sensors_have_no_state_class(
    hass, aioclient_mock, mock_entry: MockConfigEntry, freezer, caplog
):
    # A consumption sensor shows ONE month's amount: it is neither a meter reading
    # (total/total_increasing) nor a measurement to average. Long-term data comes
    # only from the external aareon_crm:* statistics. A state class would make the
    # recorder keep a second, wrong statistic per sensor, and energy + measurement
    # is rejected by Home Assistant with a warning on every start.
    freezer.move_to("2026-10-20 12:00:00+02:00")
    mock_portal(aioclient_mock)
    mock_entry.add_to_hass(hass)
    with patch(STATS):
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

    consumption = [
        s
        for s in hass.states.async_all("sensor")
        if s.attributes.get("unit_of_measurement") == "kWh"
    ]
    assert len(consumption) == 6
    for state in consumption:
        assert "state_class" not in state.attributes, state.entity_id
    assert "state class" not in caplog.text


async def test_second_run_reimports_same_rows(hass, aioclient_mock, mock_entry):
    """Idempotency: the second update sends the identical full history again."""
    mock_portal(aioclient_mock)
    mock_entry.add_to_hass(hass)
    with patch(STATS) as add_stats:
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
        first = [c.args[2] for c in add_stats.call_args_list]
        add_stats.reset_mock()
        await mock_entry.runtime_data.async_refresh()
        second = [c.args[2] for c in add_stats.call_args_list]
    assert first == second


async def test_login_failure_starts_reauth(hass, aioclient_mock, mock_entry):
    mock_portal(aioclient_mock, password_ok=False)
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    assert any(
        f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress()
    )


async def test_unreachable_portal_retries_setup(hass, aioclient_mock, mock_entry):
    import aiohttp

    aioclient_mock.get("https://portal.example.com/api/auth-info", exc=aiohttp.ClientError)
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY


async def test_missing_contract_raises_repair(hass, aioclient_mock):
    mock_portal(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="x",
        data={"portal_url": "https://portal.example.com", "username": "u", "password": "p"},
        options={CONF_CONTRACTS: [FLAT_REF, "9|9|9"]},
    )
    entry.add_to_hass(hass)
    with patch(STATS):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"contract_missing_{entry.entry_id}_9|9|9")


async def test_diagnostics_are_redacted(hass, hass_client, aioclient_mock, mock_entry):
    mock_portal(aioclient_mock)
    mock_entry.add_to_hass(hass)
    with patch(STATS):
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    diag = await get_diagnostics_for_config_entry(hass, hass_client, mock_entry)
    assert diag["entry"]["password"] == REDACTED
    assert diag["entry"]["username"] == REDACTED
    dumped = str(diag)
    for secret in ("user@example.com", "10001", "Example St", "pw'", "12.5"):
        assert secret not in dumped
    assert diag["contracts"][0]["heating"]["first"] == "2022-02"


async def test_diagnostics_hide_prefix_names_and_contract_numbers(
    hass, hass_client, aioclient_mock, mock_entry
):
    """A shared diagnostics file must not reveal the landlord, contracts or login."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        options={
            CONF_CONTRACTS: [FLAT_REF],
            CONF_PREFIX: "Acmeprefix",
            CONF_NAMES: {FLAT_REF: "Flatname", "10001": "Flatname"},
        },
    )
    mock_portal(aioclient_mock)
    with patch(STATS):
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    diag = await get_diagnostics_for_config_entry(hass, hass_client, mock_entry)
    assert diag["options"][CONF_PREFIX] == REDACTED
    assert diag["options"][CONF_NAMES] == REDACTED
    dumped = str(diag)
    for secret in (
        "Acmeprefix",
        "Flatname",
        "10001",
        "1000001",
        "portal.example.com",
        "user@example.com",
        "pw'",
    ):
        assert secret not in dumped


async def test_balance_sensor_is_disabled_by_default(
    hass, aioclient_mock, mock_entry: MockConfigEntry
):
    # The balance is financial data: it must not show up on dashboards or in the
    # recorder unless the user enables it. A contract without `balance` gets no
    # sensor at all instead of a permanently unavailable one.
    mock_portal(aioclient_mock)
    mock_entry.add_to_hass(hass)
    with patch(STATS):
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, "10001_balance")
    assert entity_id is not None
    assert registry.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(entity_id) is None
    assert registry.async_get_entity_id("sensor", DOMAIN, "10002_balance") is None

    registry.async_update_entity(entity_id, disabled_by=None)
    with patch(STATS):
        await hass.config_entries.async_reload(mock_entry.entry_id)
        await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    # Reported value unchanged, sign included ("as shown by the portal").
    assert state.state == "-12.5"
    assert state.attributes["unit_of_measurement"] == "EUR"
    assert state.attributes["device_class"] == "monetary"
    device = dr.async_get(hass).async_get(registry.async_get(entity_id).device_id)
    assert (DOMAIN, "10001") in device.identifiers
