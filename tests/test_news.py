"""Landlord news: latest-news sensor, `published` events with baseline and Store."""

from __future__ import annotations

import copy
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.aareon_crm import news
from custom_components.aareon_crm.const import storage_key

from .conftest import BASE, load, mock_portal

STATS = "custom_components.aareon_crm.coordinator.async_add_external_statistics"
SENSOR_ID = "sensor.portal_example_com_latest_news"
EVENT_ID = "event.portal_example_com_news"


def _with_new_item(title: str = "Construction work in the yard"):
    doc = copy.deepcopy(load("news.json"))
    doc["data"].append(
        {
            "type": "node--news",
            "id": "44444444-4444-4444-8444-444444444444",
            "attributes": {
                "title": title,
                "created": "2026-12-12T07:00:00+00:00",
                "changed": "2026-12-12T07:00:00+00:00",
                "status": True,
                "sticky": False,
                "body": {"value": "<p>" + "Long text. " * 40 + "</p>", "summary": ""},
                "path": {"alias": "/construction"},
            },
        }
    )
    return doc


def test_only_published_items_count():
    # Drafts (status false) must neither show up as latest news nor fire an event
    # before the landlord actually publishes them.
    items = news.published(load("news.json")["data"])
    assert [i["attributes"]["title"] for i in items] == [
        "Water shut-off in Example St.",
        "Welcome to the new portal",
    ]
    assert "33333333-3333-4333-8333-333333333333" not in news.snapshot(load("news.json")["data"])


def test_summary_is_short_plain_text():
    # Notifications show plain text: no tags, entities decoded, bounded length.
    item = load("news.json")["data"][0]
    assert news.summary(item) == "On Monday the water is off from 8 to 12 & the heating too."
    long = _with_new_item()["data"][-1]
    text = news.summary(long)
    assert len(text) == news.SUMMARY_LENGTH and text.endswith("…")
    assert "<" not in text


async def _setup(hass, entry):
    entry.add_to_hass(hass)
    with patch(STATS):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


def _published(events):
    seen: dict[str, str] = {}
    for e in events:
        new = e.data["new_state"]
        if e.data["entity_id"] != EVENT_ID or new is None or "title" not in new.attributes:
            continue
        seen.setdefault(new.state, new.attributes["title"])
    return list(seen.values())


async def test_latest_news_sensor(hass, aioclient_mock, mock_entry: MockConfigEntry):
    mock_portal(aioclient_mock)
    await _setup(hass, mock_entry)
    state = hass.states.get(SENSOR_ID)
    # Newest by creation date, not the sticky welcome item and not the draft.
    assert state.state == "Water shut-off in Example St."
    assert state.attributes["published"] == "2026-11-28T09:00:00+00:00"
    assert state.attributes["url"] == (
        f"{BASE}/app/de/news-detail/11111111-1111-4111-8111-111111111111"
    )


async def test_long_title_fits_into_a_state(hass, aioclient_mock, mock_entry: MockConfigEntry):
    # A state longer than 255 characters is rejected by Home Assistant.
    mock_portal(aioclient_mock, news=_with_new_item("A" * 400))
    await _setup(hass, mock_entry)
    assert len(hass.states.get(SENSOR_ID).state) == 255


async def test_baseline_then_new_item_fires_once(
    hass, aioclient_mock, mock_entry: MockConfigEntry, hass_storage
):
    # Installing must not announce years of old news; a new item fires exactly once.
    mock_portal(aioclient_mock)
    captured = async_capture_events(hass, EVENT_STATE_CHANGED)
    await _setup(hass, mock_entry)
    assert hass.states.get(EVENT_ID).state == "unknown"
    assert _published(captured) == []
    assert len(hass_storage[storage_key(mock_entry.entry_id)]["data"]["news"]) == 2

    for _ in range(2):
        aioclient_mock.clear_requests()
        mock_portal(aioclient_mock, news=_with_new_item())
        await mock_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert _published(captured) == ["Construction work in the yard"]
    attrs = hass.states.get(EVENT_ID).attributes
    assert attrs["event_type"] == "published"
    assert attrs["date"] == "2026-12-12T07:00:00+00:00"
    assert attrs["summary"].startswith("Long text.")
    assert hass.states.get(SENSOR_ID).state == "Construction work in the yard"


async def test_news_published_during_restart_is_reported(
    hass, aioclient_mock, mock_entry: MockConfigEntry, hass_storage
):
    hass_storage[storage_key(mock_entry.entry_id)] = {
        "version": 1,
        "key": storage_key(mock_entry.entry_id),
        "data": {"news": news.snapshot(load("news.json")["data"])},
    }
    mock_portal(aioclient_mock, news=_with_new_item())
    captured = async_capture_events(hass, EVENT_STATE_CHANGED)
    await _setup(hass, mock_entry)
    assert _published(captured) == ["Construction work in the yard"]


async def test_news_failure_keeps_import_and_last_news(
    hass, aioclient_mock, mock_entry: MockConfigEntry
):
    # News is optional: the consumption import must go on and the sensor keeps the
    # last known title; after the failure, items published meanwhile still fire.
    mock_portal(aioclient_mock)
    captured = async_capture_events(hass, EVENT_STATE_CHANGED)
    await _setup(hass, mock_entry)
    aioclient_mock.clear_requests()
    mock_portal(aioclient_mock, news=500)
    with patch(STATS) as add_stats:
        await mock_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert add_stats.call_count == 6
    assert mock_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(SENSOR_ID).state == "Water shut-off in Example St."
    # Requests were fetched fine in the same refresh and are unaffected.
    assert hass.states.get("sensor.portal_example_com_open_requests").state == "1"

    aioclient_mock.clear_requests()
    mock_portal(aioclient_mock, news=_with_new_item())
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _published(captured) == ["Construction work in the yard"]


async def test_news_unavailable_from_start(hass, aioclient_mock, mock_entry: MockConfigEntry):
    mock_portal(aioclient_mock, news=404)
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(SENSOR_ID).state == "unavailable"


async def test_diagnostics_count_news(
    hass, hass_client, aioclient_mock, mock_entry: MockConfigEntry
):
    mock_portal(aioclient_mock)
    await _setup(hass, mock_entry)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, mock_entry)
    assert diag["news"] == {"published": 2}


async def test_news_snapshot_saved_while_requests_fail(
    hass, aioclient_mock, mock_entry: MockConfigEntry, hass_storage
):
    # Each part is persisted on its own: failing requests must not keep the news
    # snapshot from being stored, or a restart would announce the same item again.
    mock_portal(aioclient_mock, claims=500)
    await _setup(hass, mock_entry)
    stored = hass_storage[storage_key(mock_entry.entry_id)]["data"]
    assert len(stored["news"]) == 2
    assert "claims" not in stored
