from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_API_KEY
from .coordinator import SpotloConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SpotloConfigEntry
) -> dict[str, Any]:
    c = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), {CONF_API_KEY}),
        "intervals": len(c.data.intervals),
        "first": c.data.intervals[0].start.isoformat() if c.data.intervals else None,
        "last": c.data.intervals[-1].end.isoformat() if c.data.intervals else None,
        "fetched_at": c.fetched_at.isoformat() if c.fetched_at else None,
        "forecast_days": [{"day": f.day.isoformat(), "status": f.status, "hours": len(f.hours)} for f in c.forecast],
        "forecast_fetched_at": c.forecast_fetched_at.isoformat() if c.forecast_fetched_at else None,
        "retry_after": c.retry_after.isoformat() if c.retry_after else None,
    }
