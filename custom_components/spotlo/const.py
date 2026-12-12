from datetime import timedelta

DOMAIN = "spotlo"
DEFAULT_URL = "https://spotlo.pronemosro.cz"
CONF_URL = "url"
CONF_SITE = "site"
CONF_API_KEY = "api_key"

# Below the 15-minute tick, otherwise timer jitter skips every other one.
MIN_REFETCH = timedelta(minutes=14)
FAILURE_REFETCH = timedelta(minutes=5)
IDLE_REFETCH = timedelta(hours=6)
FORECAST_REFETCH = timedelta(hours=3)
