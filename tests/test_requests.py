"""Requests (claims): open count, change events, persisted snapshot, failure isolation."""

from __future__ import annotations

import copy
import logging
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.aareon_crm import claims
from custom_components.aareon_crm.const import storage_key

from .conftest import load, mock_portal

STATS = "custom_components.aareon_crm.coordinator.async_add_external_statistics"


def _claim(status_id, label):
    return {"id": 1, "status": {"id": status_id, "label": label}}


def test_closed_rule():
    # The web app treats status id 3 as closed; labels are the fallback for portals
    # that send a known closed label with another id. Everything else is open, so an
    # unknown status shows up in the count instead of silently vanishing.
    assert claims.is_closed(_claim(3, "Closed"))
    assert claims.is_closed(_claim(3, "Whatever"))
    assert claims.is_closed(_claim(None, " erledigt "))
    assert claims.is_closed(_claim(7, "Abgeschlossen"))
    assert not claims.is_closed(_claim(1, "Unacknowledged"))
    assert not claims.is_closed(_claim(2, "In Process"))
    assert not claims.is_closed(_claim(9, "Unknown new label"))
    assert not claims.is_closed({"id": 1, "status": None})


def test_snapshot_keeps_no_free_text():
    # The snapshot is written to .storage; it must not copy subjects or messages there.
    snap = claims.snapshot(load("claims.json"))
    assert snap == {
        "501": {"status_id": 3, "status": "Closed", "landlord_responses": 1},
        "502": {"status_id": 1, "status": "Unacknowledged", "landlord_responses": 0},
    }


def _changed_claims():
    """502 got a landlord reply and is in process; tenant replied on 501; 503 is new."""
    items = copy.deepcopy(load("claims.json"))
    items[0]["responses"].append(
        {
            "responseTime": "2026-12-01T08:00:00+01:00",
            "message": "SECRET-MESSAGE thanks",
            "isResponseFromERP": False,
        }
    )
    items[1]["status"] = {"id": 2, "label": "In Process"}
    items[1]["responses"].append(
        {
            "responseTime": "2026-12-02T10:00:00+01:00",
            "message": "SECRET-MESSAGE we look into it",
            "isResponseFromERP": True,
        }
    )
    items.append(
        {
            "id": 503,
            "creationTime": "2026-12-03T07:00:00+01:00",
            "status": {"id": 1, "label": "Unacknowledged"},
            "subject": "Broken door",
            "content": "SECRET-CONTENT",
            "responses": [],
        }
    )
    return items


def test_diff_reports_each_kind_once():
    previous = claims.snapshot(load("claims.json"))
    events = claims.diff(previous, _changed_claims())
    assert [(e.event_type, e.data["claim_id"]) for e in events] == [
        ("status_changed", 502),
        ("landlord_response", 502),
        ("created", 503),
    ]
    reply = events[1].data
    assert reply == {
        "claim_id": 502,
        "subject": "Heating noise",
        "status": "In Process",
        "time": "2026-12-02T10:00:00+01:00",
    }
    # A tenant's own reply (isResponseFromERP false) is not a landlord response.
    assert claims.diff(previous, load("claims.json")) == []


async def _setup(hass, entry):
    entry.add_to_hass(hass)
    with patch(STATS):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


EVENT_ID = "event.portal_example_com_request_update"


def _fired(events, entity_id):
    """(event_type, claim_id) per event; each event gets a new timestamp state.

    Restored or unavailable states after a reload repeat an old timestamp or have
    none, so they are not counted.
    """
    seen: dict[str, tuple] = {}
    for e in events:
        new = e.data["new_state"]
        if e.data["entity_id"] != entity_id or new is None or "claim_id" not in new.attributes:
            continue
        seen.setdefault(new.state, (new.attributes["event_type"], new.attributes["claim_id"]))
    return list(seen.values())


async def test_open_requests_sensor(hass, aioclient_mock, mock_entry: MockConfigEntry):
    mock_portal(aioclient_mock)
    await _setup(hass, mock_entry)
    state = hass.states.get("sensor.portal_example_com_open_requests")
    assert state.state == "1"
    assert state.attributes["total_requests"] == 2
    assert state.attributes["latest_request_created"] == "2026-11-20T18:30:00+01:00"
    assert state.attributes["latest_request_subject"] == "Heating noise"
    assert state.attributes["latest_landlord_response"] == "2026-03-04T11:00:00+01:00"
    # Privacy: request texts and messages never end up in state attributes.
    assert "SECRET" not in str(state.attributes)


async def test_malformed_claim_element_is_skipped(
    hass, aioclient_mock, mock_entry: MockConfigEntry
):
    # One odd element in the portal's list must not fail the refresh: the import
    # would have run, but every sensor would go unavailable until the portal is fixed.
    mock_portal(aioclient_mock, claims=[*load("claims.json"), None, "x"])
    await _setup(hass, mock_entry)
    state = hass.states.get("sensor.portal_example_com_open_requests")
    assert state.state == "1"
    assert state.attributes["total_requests"] == 2


async def test_first_run_is_baseline_then_changes_fire(
    hass, aioclient_mock, mock_entry: MockConfigEntry, hass_storage
):
    # A fresh install must not fire an event for every old request, but every later
    # change must fire exactly once.
    mock_portal(aioclient_mock)
    captured = async_capture_events(hass, EVENT_STATE_CHANGED)
    await _setup(hass, mock_entry)
    entity_id = EVENT_ID
    assert hass.states.get(entity_id).state == "unknown"
    assert _fired(captured, entity_id) == []
    assert hass_storage[storage_key(mock_entry.entry_id)]["data"]["claims"]["502"]

    aioclient_mock.clear_requests()
    mock_portal(aioclient_mock, claims=_changed_claims())
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _fired(captured, entity_id) == [
        ("status_changed", 502),
        ("landlord_response", 502),
        ("created", 503),
    ]
    state = hass.states.get(entity_id)
    assert "SECRET" not in str(state.attributes)

    # Same data again: nothing new.
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(_fired(captured, entity_id)) == 3


async def test_reply_during_restart_is_reported(
    hass, aioclient_mock, mock_entry: MockConfigEntry, hass_storage
):
    # The snapshot of the last run is in .storage; a landlord reply that arrived
    # while Home Assistant was down shows up in the first refresh after start.
    hass_storage[storage_key(mock_entry.entry_id)] = {
        "version": 1,
        "key": storage_key(mock_entry.entry_id),
        "data": {"claims": claims.snapshot(load("claims.json"))},
    }
    mock_portal(aioclient_mock, claims=_changed_claims())
    captured = async_capture_events(hass, EVENT_STATE_CHANGED)
    await _setup(hass, mock_entry)
    entity_id = EVENT_ID
    assert ("landlord_response", 502) in _fired(captured, entity_id)

    # A reload of the entry must not fire the same events a second time.
    with patch(STATS):
        await hass.config_entries.async_reload(mock_entry.entry_id)
        await hass.async_block_till_done()
    assert len(_fired(captured, entity_id)) == 3


async def test_claims_failure_keeps_import_and_last_data(
    hass, aioclient_mock, mock_entry: MockConfigEntry, caplog
):
    # Consumption is the core: a broken or missing request module must neither stop
    # the statistics import nor start a reauthentication (403 on a working login).
    mock_portal(aioclient_mock, claims=403)
    mock_entry.add_to_hass(hass)
    with patch(STATS) as add_stats:
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    assert add_stats.call_count == 6
    assert not hass.config_entries.flow.async_progress()
    assert hass.states.get("sensor.portal_example_com_open_requests").state == "unavailable"

    aioclient_mock.clear_requests()
    mock_portal(aioclient_mock)
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.portal_example_com_open_requests").state == "1"

    caplog.clear()
    caplog.set_level(logging.WARNING)
    for _ in range(2):
        aioclient_mock.clear_requests()
        mock_portal(aioclient_mock, claims=500)
        with patch(STATS) as add_stats:
            await mock_entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
        assert add_stats.call_count == 6
    # Last known requests stay; the failure is logged once, not every 6 hours.
    assert hass.states.get("sensor.portal_example_com_open_requests").state == "1"
    assert caplog.text.count("Could not fetch requests") == 1


async def test_failed_fetch_does_not_move_the_snapshot(
    hass, aioclient_mock, mock_entry: MockConfigEntry
):
    # If a failed fetch reset the snapshot, the next successful one would be a new
    # baseline and swallow the changes made in between.
    mock_portal(aioclient_mock)
    captured = async_capture_events(hass, EVENT_STATE_CHANGED)
    await _setup(hass, mock_entry)
    entity_id = EVENT_ID
    for claims_answer in (500, _changed_claims()):
        aioclient_mock.clear_requests()
        mock_portal(aioclient_mock, claims=claims_answer)
        await mock_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert len(_fired(captured, entity_id)) == 3


async def test_remove_entry_deletes_snapshot(
    hass, aioclient_mock, mock_entry: MockConfigEntry, hass_storage
):
    mock_portal(aioclient_mock)
    await _setup(hass, mock_entry)
    assert storage_key(mock_entry.entry_id) in hass_storage
    await hass.config_entries.async_remove(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert storage_key(mock_entry.entry_id) not in hass_storage


async def test_diagnostics_count_requests_without_text(
    hass, hass_client, aioclient_mock, mock_entry: MockConfigEntry
):
    mock_portal(aioclient_mock)
    await _setup(hass, mock_entry)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, mock_entry)
    assert diag["requests"] == {
        "total": 2,
        "open": 1,
        "statuses": {"Closed": 1, "Unacknowledged": 1},
    }
    dumped = str(diag)
    for secret in ("SECRET", "Dripping tap", "Heating noise"):
        assert secret not in dumped
