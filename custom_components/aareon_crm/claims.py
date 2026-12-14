"""Pure helpers for requests (claims): closed rule, snapshot and change detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# The portal's web app treats status id 3 as closed (1 = new, 2 = in process). The
# labels are a fallback for portals that send a label without the usual id.
CLOSED_STATUS_ID = 3
CLOSED_LABELS = {"closed", "erledigt", "abgeschlossen"}

EVENT_CREATED = "created"
EVENT_STATUS_CHANGED = "status_changed"
EVENT_LANDLORD_RESPONSE = "landlord_response"
EVENT_TYPES = [EVENT_CREATED, EVENT_STATUS_CHANGED, EVENT_LANDLORD_RESPONSE]

# claim id (str, JSON keys) -> {"status_id", "status", "landlord_responses"}
Snapshot = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class PortalEvent:
    """One change to report on an event entity."""

    event_type: str
    data: dict[str, Any]


def _status(claim: dict[str, Any]) -> tuple[Any, str | None]:
    status = claim.get("status")
    if not isinstance(status, dict):
        return None, None
    return status.get("id"), status.get("label")


def is_closed(claim: dict[str, Any]) -> bool:
    """Closed if status id 3 or a closed label; anything unknown counts as open.

    Unknown means "needs a look": an open count that is too high is noticed, one
    that silently drops requests is not.
    """
    status_id, label = _status(claim)
    if status_id == CLOSED_STATUS_ID:
        return True
    return isinstance(label, str) and label.strip().lower() in CLOSED_LABELS


def _landlord_responses(claim: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        r
        for r in claim.get("responses") or []
        if isinstance(r, dict) and r.get("isResponseFromERP") is True
    ]


def _last_activity(claim: dict[str, Any]) -> str | None:
    times = [claim.get("creationTime")] + [
        r.get("responseTime") for r in claim.get("responses") or [] if isinstance(r, dict)
    ]
    return max((t for t in times if isinstance(t, str)), default=None)


def snapshot(claims: list[dict[str, Any]]) -> Snapshot:
    """What is remembered per claim to detect changes (no free text)."""
    snap: Snapshot = {}
    for claim in claims:
        if claim.get("id") is None:
            continue
        status_id, label = _status(claim)
        snap[str(claim["id"])] = {
            "status_id": status_id,
            "status": label,
            "landlord_responses": len(_landlord_responses(claim)),
        }
    return snap


def diff(previous: Snapshot, claims: list[dict[str, Any]]) -> list[PortalEvent]:
    """Events for claims that are new, changed status or got a landlord response."""
    events: list[PortalEvent] = []
    for claim in claims:
        if claim.get("id") is None:
            continue
        status_id, label = _status(claim)
        data = {
            "claim_id": claim["id"],
            "subject": claim.get("subject"),
            "status": label,
        }
        before = previous.get(str(claim["id"]))
        if before is None:
            events.append(PortalEvent(EVENT_CREATED, data | {"time": claim.get("creationTime")}))
            continue
        if (before.get("status_id"), before.get("status")) != (status_id, label):
            events.append(PortalEvent(EVENT_STATUS_CHANGED, data | {"time": _last_activity(claim)}))
        responses = _landlord_responses(claim)
        if len(responses) > before.get("landlord_responses", 0):
            times = [t for r in responses if isinstance(t := r.get("responseTime"), str)]
            events.append(
                PortalEvent(EVENT_LANDLORD_RESPONSE, data | {"time": max(times, default=None)})
            )
    return events


def summary(claims: list[dict[str, Any]]) -> dict[str, Any]:
    """Sensor attributes: counts, date and subject of the latest request (no content)."""
    latest = max(claims, key=lambda c: str(c.get("creationTime") or ""), default=None)
    responses = [
        r.get("responseTime")
        for c in claims
        for r in _landlord_responses(c)
        if isinstance(r.get("responseTime"), str)
    ]
    return {
        "total_requests": len(claims),
        "latest_request_created": latest.get("creationTime") if latest else None,
        "latest_request_subject": latest.get("subject") if latest else None,
        "latest_landlord_response": max(responses, default=None),
    }
