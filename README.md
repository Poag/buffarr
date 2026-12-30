<div align="center">
  <img src="assets/icon.svg" width="140" alt="buffarr icon" />
  <h1>buffarr</h1>
</div>

**buffarr** combines [prefetcharr](https://github.com/p-hueber/prefetcharr) and
[unmonitarr](https://github.com/unmonitarr/unmonitarr) into a single service
with full feature parity with both:

- **prefetch** -- watches what's playing on Jellyfin, Emby, Plex, or Tautulli
  and asks Sonarr to grab the next episodes of the show before you catch up
  to them.
- **unmonitor** -- keeps Sonarr/Radarr from grabbing fake pre-release files
  by unmonitoring content until its air/release date (plus a configurable
  delay) has actually passed, then re-monitoring it automatically.

Both features share a single Sonarr connection (`SONARR_URL` /
`SONARR_API_KEY`) and run in one process, one container, one config.

## Why combine them?

If you run Sonarr/Radarr behind public indexers, unmonitor keeps you from
grabbing fake pre-release junk. If you also stream from Jellyfin/Emby/Plex,
prefetch keeps the next few episodes of whatever you're watching ready to go
before you get there. They're complementary and commonly run side by side --
buffarr just runs them as one service instead of two.

## Quick start

```bash
cp .env.example .env
# edit .env with your Sonarr/Radarr/media-server details
docker compose up -d
```

Or run locally:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # edit it
./run_local.sh
```

### Unraid

Add it in the Unraid Docker tab as a standard container using the
`ghcr.io/poag/buffarr:latest` image (or `docker compose up -d` from this
repo over SSH):

1. Fill in `SONARR_URL` / `SONARR_API_KEY` and, if you want prefetch too,
   `ENABLE_PREFETCH` + the `MEDIA_SERVER_*` fields. Everything else has a
   working default (Radarr, delay/retention windows, tags, prefetch tuning).
2. Map `/config` to a single appdata folder containing `conf/config.toml`
   (optional -- see [`config.example.toml`](config.example.toml), an
   alternative to filling in every field individually) and `logs/`
   (rotating log files, written automatically).

The image defaults to `PUID=99` / `PGID=100`, matching Unraid's own
`nobody:users` convention, so a freshly created appdata folder is writable
without any permission fixing. Set `PUID`/`PGID` env vars to override if
your appdata share is owned by a different user.

## How it works

### unmonitor

Runs on a schedule (`SLEEP_MINUTES`) and on webhook triggers from Sonarr/
Radarr (`POST /trigger/sonarr`, `POST /trigger/radarr`). For each tracked
item:

1. Before its air/release date + `DELAY_MINUTES`, it's **unmonitored** and
   tagged with `AUTO_TAG_NAME` -- Sonarr/Radarr won't search for it.
2. After the threshold passes, it's **re-monitored** (only if buffarr itself
   unmonitored it, and only within `SONARR_REMONITOR_WINDOW_DAYS` /
   `RADARR_REMONITOR_WINDOW_DAYS` of the air/release date) and the tag is
   removed.
3. Items tagged `IGNORE_TAG_NAME` are never touched.
4. A per-item `delayby_<N>` tag (e.g. `delayby_-60`) overrides
   `DELAY_MINUTES` for that series/movie.
5. Sonarr's `SEASON_PACK_MODE` re-monitors an entire season at once (for
   shows tagged `SEASON_PACK_MODE_TAG`) once the first episode's threshold
   passes, instead of episode-by-episode.
6. `DRY_RUN=1` (the default) logs every action without writing anything.

Configure Sonarr/Radarr webhooks to `POST http://buffarr:5099/trigger/sonarr`
and `.../trigger/radarr` on "On Series/Movie Add" for instant processing
instead of waiting for the next scheduled pass.

### prefetch

Polls your media server every `PREFETCH_INTERVAL` seconds for active
playback sessions. For each TV episode being watched:

1. Checks whether the next `PREFETCH_NUM` episodes are available in Sonarr.
2. If any are missing, searches for them -- as a season pack
   (`PREFETCH_REQUEST_SEASONS=1`, the default) when the season has fully
   aired, otherwise episode-by-episode.
3. If fewer than `PREFETCH_NUM` episodes are announced at all, monitors the
   series for new seasons/episodes instead of searching.
4. `PREFETCH_CHECK_AIRED=1` skips episodes whose Sonarr air date is still in
   the future.
5. `PREFETCH_EXCLUDE_TAG` skips prefetching for series carrying that Sonarr
   tag.
6. `MEDIA_SERVER_USERS` / `MEDIA_SERVER_LIBRARIES` restrict which sessions
   are watched.
7. `PREFETCH_APPEND_TO_QUEUE=1` (Jellyfin/Emby/Plex only, experimental) also
   appends the newly-available episodes to the player's active queue.

### import monitor

Off by default (`ENABLE_IMPORT_MONITOR=1` turns it on) and **usenet only** --
torrents are never touched. Every `IMPORT_MONITOR_INTERVAL` seconds it looks
for Sonarr (every instance) and Radarr queue items stuck in *import blocked*.
It covers whichever of them have a URL and API key, regardless of
`ENABLE_SONARR` / `ENABLE_RADARR` (those switch unmonitor only). After an item has been
blocked for `IMPORT_BLOCKED_GRACE_MINUTES`, it runs an interactive search:

1. A usenet release with a higher custom format score (and no lower quality)
   is grabbed, and the blocked download is removed and blocklisted.
2. Otherwise, if the movie, or every episode in the download, already has a file, the blocked
   download is removed and blocklisted.
3. Otherwise it is left alone and searched again after
   `IMPORT_BLOCKED_SEARCH_COOLDOWN_MINUTES`.

Downloads the app didn't grab itself, and series or movies tagged
`IGNORE_TAG_NAME`, are skipped. A season pack is only replaced by a release
covering all its episodes. A block that isn't the release's fault (e.g. a series title mismatch
you could import by hand) is treated the same way. `DRY_RUN=1` (the default)
searches and logs without grabbing or removing anything.

### Multiple Sonarr instances

Running separate Sonarrs (e.g. one for kids' TV, one for 4K)? Keep the first in
`SONARR_URL` / `SONARR_API_KEY` and list the others in `SONARR_INSTANCES`:

```
SONARR_NAME=main
SONARR_INSTANCES=[{"name":"kids","url":"http://sonarr-kids:8989","api_key":"KEY","libraries":["Kids TV"]}]
```

Each entry takes `name`, `url`, `api_key` and optionally `api_version`
(default: same as `SONARR_API_VERSION`) and `libraries`. In `config.toml`
use an array of tables instead (see `config.example.toml`).

- **unmonitor** processes every instance on each pass (tags, delays and
  windows are per instance); a webhook to `/trigger/sonarr` runs them all.
  One instance failing is logged as `[name] Failed after 3 attempts` and
  does not stop the others.
- **prefetch** looks the playing series up across the instances: those whose
  `libraries` include the session's library are tried first, then the rest,
  and the first instance that has the series (matched by TVDB id) is used. If
  a series exists in several instances, the library mapping decides which.
  `PREFETCH_EXCLUDE_TAG` is resolved separately per instance.
- The Sonarr API version (`v3`/`v5`) is detected per instance.
- `DRY_RUN`, delays and the tag names are global.

## Configuration

Configuration is via environment variables (see `.env.example` for a
complete annotated list) or, as an alternative, a TOML config file (see
`config.example.toml`). Highlights:

### PUID / PGID (Docker only)

| Variable | Default | Description |
|---|---|---|
| `PUID` | `99` | Uid the app runs as inside the container |
| `PGID` | `100` | Gid the app runs as inside the container |

The container starts as root, `chown`s `/config` to `PUID:PGID`, then drops
privileges before running buffarr -- so a bind-mounted `/config` owned by a
different host user is still writable. These aren't read by the app itself
(no `PUID`/`PGID` setting exists outside Docker); the defaults match
Unraid's `nobody:users`.

### Using a config file instead of environment variables

Point buffarr at a TOML file instead of setting each variable individually,
using whichever of these is most convenient:

**A config directory (recommended for Docker).** Mount one volume laid out
as:

```
/config
├── conf/
│   └── config.toml   # or buffarr.toml -- see config.example.toml
└── logs/              # rotating buffarr.log written here automatically
```

```bash
BUFFARR_CONFIG_DIR=/config python src/main.py
# or
python src/main.py --config /config
```

The Docker image already defaults `BUFFARR_CONFIG_DIR` to `/config`, so with
Docker all you need is `-v /host/path:/config` (or the `volumes:` line in
`docker-compose.yml`) -- no environment variable required.

Mounting a whole directory (rather than bind-mounting a single file) means
the file inside it can be added, edited, or renamed on the host without
touching the container's mount config, and Docker won't silently create an
empty directory if a bind-mounted file doesn't exist yet at container-create
time. `conf/config.toml` is optional -- set `BUFFARR_CONFIG_DIR` for the
`logs/` output alone and keep using environment variables for everything
else if you'd rather.

**A single file, or inline TOML text:**

```bash
# a specific file (no logs/ output this way)
python src/main.py --config config.toml
# or equivalently
BUFFARR_CONFIG_FILE=/path/to/config.toml python src/main.py

# or the TOML text inline, handy for docker-compose without a volume mount
BUFFARR_CONFIG='
[prefetch]
ENABLE_PREFETCH = true
MEDIA_SERVER_URL = "http://jellyfin:8096"
' python src/main.py
```

The Docker image ships the sample file too, at `/app/config.example.toml`, so
you can pull a starting point out of it without cloning the repo:

```bash
docker run --rm ghcr.io/poag/buffarr:latest cat /app/config.example.toml > config.toml
```

Keys in the file must match the environment variable names below exactly
(case-insensitive); `[section]` tables are purely for readability and don't
affect anything. A real environment variable that is also set always wins
over the same key in the file, so you can mix both -- e.g. keep most
settings in `conf/config.toml` and pass a secret like `SONARR_API_KEY` as a
regular environment variable.

### General

| Variable | Default | Description |
|---|---|---|
| `TZ` | `UTC` | Timezone for date calculations |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `DRY_RUN` | `1` | unmonitor and import monitor: `1` = log only, `0` = apply changes |
| `WEBHOOK_PORT` | `5099` | Webhook + health-check server port |

### unmonitor

| Variable | Default | Description |
|---|---|---|
| `SLEEP_MINUTES` | `30` | Minutes between scheduled unmonitor passes |
| `DELAY_MINUTES` | `120` | Minutes after air/release before re-monitoring (can be negative) |
| `SKIP_IF_FILE` | `1` | Skip items that already have a file |
| `AUTO_TAG_NAME` | `auto-unmonitored` | Tag applied to items buffarr unmonitored |
| `IGNORE_TAG_NAME` | `ignore` | Tag that excludes an item from unmonitor entirely |
| `ENABLE_RADARR` | `1` | Enable Radarr unmonitor |
| `RADARR_URL` / `RADARR_API_KEY` | | Radarr connection |
| `PREFERRED_RELEASE` | `either` | `either`, `digital`, or `physical` |
| `IGNORE_INCINEMAS` | `0` | Ignore cinema release dates |
| `RADARR_REMONITOR_WINDOW_DAYS` | `30` | Only re-monitor movies released within N days (`0` = unlimited) |
| `ENABLE_SONARR` | `1` | Enable Sonarr unmonitor |
| `SONARR_URL` / `SONARR_API_KEY` | | Primary Sonarr connection (shared with prefetch) |
| `SONARR_NAME` | `sonarr` | Name of the primary instance (shown in logs when several are configured) |
| `SONARR_LIBRARIES` | *(none)* | Comma-separated media-server libraries prefetch should look in this instance for first |
| `SONARR_INSTANCES` | *(none)* | Extra Sonarr backends, JSON list -- see [Multiple Sonarr instances](#multiple-sonarr-instances) |
| `SONARR_API_VERSION` | `auto` | Sonarr API path version (shared with prefetch). `auto` detects `v3` vs `v5` from the connected instance's reported version (via `/api/v3/system/status`, which both still serve) and caches the result; set `v3`/`v5` explicitly to skip detection |
| `SEASON_PACK_MODE` | `0` | Re-monitor whole seasons at once |
| `SEASON_PACK_MODE_TAG` | `season-pack` | Tag marking series that use season-pack mode |
| `SONARR_REMONITOR_WINDOW_DAYS` | `14` | Only re-monitor episodes aired within N days (`0` = unlimited) |

Per-item overrides: tag a series/movie with `delayby_<N>` (e.g.
`delayby_-30`) to override `DELAY_MINUTES` just for that item.

### prefetch

| Variable | Default | Description |
|---|---|---|
| `ENABLE_PREFETCH` | `0` | Enable the prefetch feature |
| `MEDIA_SERVER_TYPE` | `jellyfin` | `jellyfin`, `emby`, `plex`, or `tautulli` |
| `MEDIA_SERVER_URL` / `MEDIA_SERVER_API_KEY` | | Media server connection (Plex: server token; Tautulli: API key) |
| `MEDIA_SERVER_USERS` | *(all)* | Comma-separated user IDs/names to watch |
| `MEDIA_SERVER_LIBRARIES` | *(all)* | Comma-separated library names to watch |
| `PREFETCH_INTERVAL` | `900` | Polling interval in seconds |
| `PREFETCH_NUM` | `2` | Episodes to keep available in advance |
| `PREFETCH_REQUEST_SEASONS` | `1` | Prefer season-pack searches over per-episode |
| `PREFETCH_APPEND_TO_QUEUE` | `0` | Append prefetched episodes to the player's queue (Jellyfin/Emby/Plex only) |
| `PREFETCH_CHECK_AIRED` | `0` | Skip episodes that haven't aired yet |
| `PREFETCH_CONNECTION_RETRIES` | `6` | Retries when initially connecting to Sonarr/media server |
| `PREFETCH_EXCLUDE_TAG` | *(none)* | Sonarr tag that excludes a series from prefetching |

### import monitor

| Variable | Default | Description |
|---|---|---|
| `ENABLE_IMPORT_MONITOR` | `0` | Enable the import-blocked monitor (usenet only) |
| `IMPORT_MONITOR_INTERVAL` | `300` | Seconds between queue checks (minimum 30) |
| `IMPORT_BLOCKED_GRACE_MINUTES` | `15` | How long a download must stay blocked before acting |
| `IMPORT_BLOCKED_SEARCH_COOLDOWN_MINUTES` | `360` | Wait before searching again for one left in place |
| `IMPORT_BLOCKED_MAX_REPLACEMENTS` | `3` | Replacements per episode or movie before no more are searched for |

#### API keys

- **Sonarr / Radarr**: `Settings -> General -> Security`
- **Jellyfin**: `Administration -> Dashboard -> Advanced -> Api Keys`
- **Emby**: gear icon -> `Advanced -> Api Keys`
- **Plex**: [extract the server token](https://www.plexopedia.com/plex-media-server/general/plex-token/#plexservertoken)
- **Tautulli**: `Settings -> Web Interface -> API`

## Migrating from prefetcharr or unmonitarr

- If you only used **unmonitarr**, your existing environment variables work
  unchanged (`SLEEP_MINUTES`, `DELAY_MINUTES`, `RADARR_*`, `SONARR_*`,
  `AUTO_TAG_NAME`, etc. are all identical). Just set `ENABLE_PREFETCH=0`
  (the default) and nothing else changes.
- If you only used **prefetcharr**, set `ENABLE_PREFETCH=1` and translate
  your TOML config to the `MEDIA_SERVER_*` / `PREFETCH_*` environment
  variables above (see `.env.example`). `ENABLE_SONARR`/`ENABLE_RADARR`
  default to `1`, so also set `DRY_RUN=1` (or configure unmonitor's
  thresholds deliberately) if you don't want the unmonitor feature acting on
  your library too.

## Development

```bash
pip install -r requirements-dev.txt
PYTHONPATH=src pytest
```

## License

MIT. See [LICENSE](LICENSE) and [ATTRIBUTION.md](ATTRIBUTION.md).
