import json
import os
from dataclasses import dataclass


def env_bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: str = "0") -> int:
    try:
        return int(os.environ.get(name, default))
    except Exception:
        return int(default)


def env_list(name: str, default: str = "") -> list:
    raw = os.environ.get(name, default)
    return [v.strip() for v in raw.split(",") if v.strip()]


@dataclass(frozen=True)
class SonarrInstance:
    """One Sonarr backend. `libraries` is a routing hint for prefetch: a
    playback session from one of these media-server libraries looks in this
    instance first (it still falls back to the others)."""

    name: str
    url: str
    api_key: str
    api_version: str = "auto"
    libraries: tuple = ()


def parse_sonarr_instances(raw: str, default_api_version: str = "auto") -> list:
    """Parse SONARR_INSTANCES: a JSON list of objects with keys `name`, `url`,
    `api_key` and optionally `api_version` and `libraries` (list of strings)."""
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise ValueError(f"SONARR_INSTANCES is not valid JSON: {e}") from e
    if not isinstance(data, list):
        raise ValueError("SONARR_INSTANCES must be a JSON list of objects")
    out = []
    for i, item in enumerate(data, 1):
        if not isinstance(item, dict):
            raise ValueError(f"SONARR_INSTANCES entry {i} must be an object")
        name = str(item.get("name") or "").strip()
        url = str(item.get("url") or "").strip().rstrip("/")
        key = str(item.get("api_key") or "").strip()
        if not (name and url and key):
            raise ValueError(f"SONARR_INSTANCES entry {i} needs non-empty name, url and api_key")
        libs = item.get("libraries") or []
        if isinstance(libs, str):
            libs = [v.strip() for v in libs.split(",") if v.strip()]
        out.append(
            SonarrInstance(name, url, key, str(item.get("api_version") or default_api_version), tuple(libs))
        )
    return out


class Config:
    # ---- General ----
    TZ = os.environ.get("TZ", "UTC")
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
    DRY_RUN = env_bool("DRY_RUN", "1")
    WEBHOOK_PORT = env_int("WEBHOOK_PORT", "5099")

    # ---- unmonitor: time-delayed monitoring ----
    SLEEP_MINUTES = env_int("SLEEP_MINUTES", "30")
    DELAY_MINUTES = env_int("DELAY_MINUTES", "120")
    SKIP_IF_FILE = env_bool("SKIP_IF_FILE", "1")
    AUTO_TAG_NAME = os.environ.get("AUTO_TAG_NAME", "auto-unmonitored")
    IGNORE_TAG_NAME = os.environ.get("IGNORE_TAG_NAME", "ignore")

    ENABLE_RADARR = env_bool("ENABLE_RADARR", "1")
    RADARR_URL = os.environ.get("RADARR_URL", "").rstrip("/")
    RADARR_API_KEY = os.environ.get("RADARR_API_KEY", "")
    PREFERRED_RELEASE = os.environ.get("PREFERRED_RELEASE", "either").lower()
    IGNORE_INCINEMAS = env_bool("IGNORE_INCINEMAS", "0")
    RADARR_REMONITOR_WINDOW_DAYS = env_int("RADARR_REMONITOR_WINDOW_DAYS", "30")

    ENABLE_SONARR = env_bool("ENABLE_SONARR", "1")
    SONARR_URL = os.environ.get("SONARR_URL", "").rstrip("/")
    SONARR_API_KEY = os.environ.get("SONARR_API_KEY", "")
    # Sonarr v5 adds a parallel /api/v5 surface alongside the existing
    # /api/v3 one. "auto" (the default) detects which one to use from the
    # connected instance's own reported version (see sonarr.client); set
    # this explicitly to "v3" or "v5" to skip detection entirely.
    SONARR_API_VERSION = os.environ.get("SONARR_API_VERSION", "auto")
    # Name / prefetch-routing libraries of the primary instance above (only
    # relevant when more than one Sonarr is configured).
    SONARR_NAME = os.environ.get("SONARR_NAME", "sonarr")
    SONARR_LIBRARIES = env_list("SONARR_LIBRARIES")
    # Additional Sonarr backends (e.g. a separate kids / 4K / anime instance),
    # as a JSON list: [{"name": "kids", "url": "http://...", "api_key": "...",
    # "libraries": ["Kids TV"]}]. Used in addition to SONARR_URL above.
    SONARR_INSTANCES = os.environ.get("SONARR_INSTANCES", "")
    SEASON_PACK_MODE = env_bool("SEASON_PACK_MODE", "0")
    SEASON_PACK_MODE_TAG = os.environ.get("SEASON_PACK_MODE_TAG", "season-pack")
    SONARR_REMONITOR_WINDOW_DAYS = env_int("SONARR_REMONITOR_WINDOW_DAYS", "14")

    # ---- prefetch: predictive episode fetching ----
    # Sonarr connection is shared with the unmonitor feature (SONARR_URL / SONARR_API_KEY
    # above); prefetch only needs its own toggle and behavioural knobs.
    ENABLE_PREFETCH = env_bool("ENABLE_PREFETCH", "0")

    MEDIA_SERVER_TYPE = os.environ.get("MEDIA_SERVER_TYPE", "jellyfin").lower()
    MEDIA_SERVER_URL = os.environ.get("MEDIA_SERVER_URL", "").rstrip("/")
    MEDIA_SERVER_API_KEY = os.environ.get("MEDIA_SERVER_API_KEY", "")
    MEDIA_SERVER_USERS = env_list("MEDIA_SERVER_USERS")
    MEDIA_SERVER_LIBRARIES = env_list("MEDIA_SERVER_LIBRARIES")

    PREFETCH_INTERVAL = env_int("PREFETCH_INTERVAL", "900")
    PREFETCH_NUM = env_int("PREFETCH_NUM", "2")
    PREFETCH_REQUEST_SEASONS = env_bool("PREFETCH_REQUEST_SEASONS", "1")
    PREFETCH_APPEND_TO_QUEUE = env_bool("PREFETCH_APPEND_TO_QUEUE", "0")
    PREFETCH_CHECK_AIRED = env_bool("PREFETCH_CHECK_AIRED", "0")
    PREFETCH_CONNECTION_RETRIES = env_int("PREFETCH_CONNECTION_RETRIES", "6")
    PREFETCH_EXCLUDE_TAG = os.environ.get("PREFETCH_EXCLUDE_TAG", "") or None

    # ---- import monitor: replace or remove import-blocked usenet downloads ----
    ENABLE_IMPORT_MONITOR = env_bool("ENABLE_IMPORT_MONITOR", "0")
    IMPORT_MONITOR_INTERVAL = env_int("IMPORT_MONITOR_INTERVAL", "300")
    IMPORT_BLOCKED_GRACE_MINUTES = env_int("IMPORT_BLOCKED_GRACE_MINUTES", "15")
    IMPORT_BLOCKED_SEARCH_COOLDOWN_MINUTES = env_int("IMPORT_BLOCKED_SEARCH_COOLDOWN_MINUTES", "360")
    IMPORT_BLOCKED_MAX_REPLACEMENTS = env_int("IMPORT_BLOCKED_MAX_REPLACEMENTS", "3")

    def sonarr_instances(self) -> list:
        """All configured Sonarr backends: the primary SONARR_URL one (if
        set) followed by those in SONARR_INSTANCES. Raises ValueError on a
        malformed or duplicate-named configuration."""
        instances = []
        if self.SONARR_URL and self.SONARR_API_KEY:
            instances.append(
                SonarrInstance(
                    self.SONARR_NAME or "sonarr",
                    self.SONARR_URL,
                    self.SONARR_API_KEY,
                    self.SONARR_API_VERSION,
                    tuple(self.SONARR_LIBRARIES),
                )
            )
        instances.extend(parse_sonarr_instances(self.SONARR_INSTANCES, self.SONARR_API_VERSION))
        names = [i.name.lower() for i in instances]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"duplicate Sonarr instance name(s): {', '.join(dupes)}")
        return instances

    def __getitem__(self, key):
        return getattr(self, key)

    def __contains__(self, key):
        return hasattr(self, key)


CONFIG = Config()
