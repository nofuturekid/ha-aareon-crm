"""Shared fixtures: a fake portal built from recorded, anonymised JSON."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.aareon_crm.const import CONF_CONTRACTS, CONF_PORTAL_URL, DOMAIN

BASE = "https://portal.example.com"
FIXTURES = Path(__file__).parent / "fixtures"
FLAT_REF = "1000001|1|-1"
WORKSHOP_REF = "1000001|1|-2"
KC = f"{BASE}/realms/tenant/protocol/openid-connect"
CONTRACTS_URL = f"{BASE}/api/tenant/erp-data-provider/v3/me/contracts?apply-crm-config-filter=1"
CONSUMPTION_PATH = "/api/tenant/eed/v3/me/consumption/from/"
CLAIMS_URL = f"{BASE}/api/tenant/claim-management/v3/me/claims?apply-crm-config-filter=1"
NEWS_URL = f"{BASE}/api/cms/content/node/news?sort=-created"
LOGIN_FORM = (
    '<html><form id="kc-form-login" action="'
    f"{BASE}/realms/tenant/login-actions/authenticate?session_code=a&amp;tab_id=b"
    '" method="post"></form></html>'
)


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(autouse=True)
def integration_env(recorder_mock, enable_custom_integrations):
    """Real in-memory recorder (a dependency) and custom_components loading.

    `recorder_mock` must come first: the recorder DB is prepared before `hass`.
    """


def mock_portal(
    mocker: AiohttpClientMocker,
    *,
    password_ok: bool = True,
    contracts: list | None = None,
    claims: list | int | None = None,
    news: dict | int | None = None,
) -> None:
    """Register the whole Keycloak + API conversation.

    `claims` (list) and `news` (JSON:API document) replace the fixtures; an int is
    an HTTP status that makes the endpoint fail.
    """
    mocker.get(f"{BASE}/", status=301, headers={"Location": f"{BASE}/app/"})
    mocker.get(f"{BASE}/api/auth-info", json={"realm": "tenant", "client-id": "crm-frontend-app"})
    mocker.get(re.compile(rf"{re.escape(KC)}/auth\?"), text=LOGIN_FORM)
    if password_ok:
        mocker.post(
            re.compile(r".*login-actions/authenticate.*"),
            status=302,
            headers={"Location": f"{BASE}/realms/tenant/login-actions/required-action?execution=x"},
        )
        mocker.get(
            re.compile(r".*login-actions/required-action.*"),
            status=302,
            headers={"Location": f"{BASE}/app/de/?state=s&code=the-code"},
        )
    else:
        mocker.post(re.compile(r".*login-actions/authenticate.*"), text=LOGIN_FORM)
    mocker.post(
        f"{KC}/token", json={"access_token": "at", "refresh_token": "rt", "expires_in": 300}
    )
    mocker.post(f"{KC}/logout", status=204)
    mocker.get(
        CONTRACTS_URL,
        json=contracts if contracts is not None else load("contracts.json"),
    )
    if isinstance(claims, int):
        mocker.get(CLAIMS_URL, status=claims)
    else:
        mocker.get(CLAIMS_URL, json=claims if claims is not None else load("claims.json"))
    if isinstance(news, int):
        mocker.get(NEWS_URL, status=news)
    else:
        mocker.get(NEWS_URL, json=news if news is not None else load("news.json"))
    for ref, fixture in (
        (FLAT_REF, "consumption_flat.json"),
        (WORKSHOP_REF, "consumption_workshop.json"),
    ):
        mocker.get(
            re.compile(
                rf"{re.escape(BASE + CONSUMPTION_PATH)}.*/contract/"
                rf"{re.escape(quote(ref, safe=''))}$"
            ),
            json={"results": load(fixture)},
        )


@pytest.fixture
def portal(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    mock_portal(aioclient_mock)
    return aioclient_mock


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="portal.example.com",
        unique_id="portal.example.com_user@example.com",
        data={CONF_PORTAL_URL: BASE, CONF_USERNAME: "user@example.com", CONF_PASSWORD: "pw"},
        options={CONF_CONTRACTS: [FLAT_REF, WORKSHOP_REF]},
    )
