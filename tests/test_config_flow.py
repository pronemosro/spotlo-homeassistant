import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

BASE = "https://api.test/api/v1/integration"
SITES = {"sites": [{"id": "dum", "name": "Dům"}, {"id": "chata", "name": "Chata"}]}
EMPTY_DAY = {"intervals": [], "cheapest_window": None}
USER = {"url": "https://api.test", "api_key": "sk_1"}
FAILURES = [
    ({"status": 401}, "invalid_auth"),
    ({"status": 429, "headers": {"Retry-After": "60"}}, "rate_limited"),
    ({"status": 500}, "cannot_connect"),
    ({"exc": TimeoutError()}, "cannot_connect"),
]


@pytest.fixture(autouse=True)
def server(aioclient_mock, enable_custom_integrations):
    aioclient_mock.get(f"{BASE}/prices", json={"today": EMPTY_DAY, "tomorrow": EMPTY_DAY})
    return aioclient_mock


def set_sites(mock, **kw):
    mock.clear_requests()
    mock.get(f"{BASE}/sites", **kw)
    mock.get(f"{BASE}/prices", json={"today": EMPTY_DAY, "tomorrow": EMPTY_DAY})


async def start(hass):
    return await hass.config_entries.flow.async_init("spotlo", context={"source": SOURCE_USER})


async def submit(hass, flow, data):
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_key_then_site_creates_the_entry(hass, server):
    set_sites(server, json=SITES)
    flow = await start(hass)
    assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "user"
    flow = await submit(hass, flow, USER)
    assert flow["step_id"] == "site"
    assert server.mock_calls[0][3] == {"Authorization": "Bearer sk_1"}
    result = await submit(hass, flow, {"site": "chata"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Chata"
    assert result["data"] == {**USER, "site": "chata"}


@pytest.mark.parametrize(("response", "error"), [*FAILURES, ({"json": {"sites": []}}, "no_sites")])
async def test_failure_is_shown_and_can_be_retried(hass, server, response, error):
    set_sites(server, **response)
    flow = await submit(hass, await start(hass), USER)
    assert flow["step_id"] == "user"
    assert flow["errors"] == {"base": error}
    set_sites(server, json=SITES)
    assert (await submit(hass, flow, USER))["step_id"] == "site"


async def test_same_site_twice_is_refused_another_site_is_not(hass, server):
    MockConfigEntry(
        domain="spotlo", unique_id="https://api.test|dum", data={**USER, "site": "dum"}
    ).add_to_hass(hass)
    set_sites(server, json=SITES)
    flow = await submit(hass, await start(hass), USER)
    result = await submit(hass, flow, {"site": "dum"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"
    flow = await submit(hass, await start(hass), USER)
    assert (await submit(hass, flow, {"site": "chata"}))["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(("response", "error"), FAILURES)
async def test_reauth_keeps_the_old_key_until_the_new_one_works(hass, server, response, error):
    entry = MockConfigEntry(domain="spotlo", title="Dům", data={**USER, "site": "dum"})
    entry.add_to_hass(hass)
    flow = await entry.start_reauth_flow(hass)
    set_sites(server, **response)
    flow = await submit(hass, flow, {"api_key": "sk_2"})
    assert flow["errors"] == {"base": error}
    assert entry.data["api_key"] == "sk_1"
    set_sites(server, json=SITES)
    result = await submit(hass, flow, {"api_key": "sk_2"})
    assert result["reason"] == "reauth_successful"
    assert entry.data["api_key"] == "sk_2"
