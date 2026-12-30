"""Import-blocked monitor (usenet only).

Watches each Sonarr and Radarr queue for usenet downloads stuck in `importBlocked`. Once
one has stayed blocked for the grace period, an interactive search looks for a
usenet release with a strictly higher custom format score (and no lower
quality). If there is one it is grabbed and the blocked download removed; if
not, the blocked download is removed only when everything in it already has a
file. Removing also blocklists the release, so it won't be grabbed again.

State (first seen, last search, replacements per episode or movie) is kept in memory and
starts over on restart.
"""

import asyncio
import logging
import time
from typing import Optional

import aiohttp

from core.config import CONFIG
from common.arr import ArrClient
from radarr.client import Client as RadarrClient
from sonarr.client import Client as SonarrClient

log = logging.getLogger("import_monitor")

# Rejections that only say "something is already queued for this" --
# expected here, since the blocked download is what is queued. Quality and
# score are compared directly instead.
# Sonarr and Radarr word the cutoff one differently.
_QUEUE_REJECTION_PREFIXES = ("release in queue", "quality for release in queue")


def find_blocked(queue: list, media_key: str, unit_key: str) -> dict:
    """Group blocked usenet queue records by downloadId -- a season pack has
    one record per episode."""
    out: dict = {}
    for item in queue:
        if str(item.get("protocol", "")).lower() != "usenet":
            continue
        if str(item.get("trackedDownloadState", "")).lower() != "importblocked":
            continue
        if not (item.get("downloadId") and item.get(media_key) and item.get(unit_key)):
            continue
        out.setdefault(item["downloadId"], []).append(item)
    return out


def quality_ranks(profile: dict) -> dict:
    """quality id -> position in the profile (higher is better). Qualities
    grouped together share a rank."""
    ranks: dict = {}

    def walk(item: dict, rank: int) -> None:
        if item.get("quality"):
            ranks[item["quality"]["id"]] = rank
        for child in item.get("items") or []:
            walk(child, rank)

    for i, item in enumerate(profile.get("items") or []):
        walk(item, i)
    return ranks


def _quality_id(resource: dict) -> Optional[int]:
    return ((resource.get("quality") or {}).get("quality") or {}).get("id")


def pick_replacement(
    releases: list,
    covers,
    blocked_score: int,
    blocked_quality: Optional[int],
    ranks: dict,
) -> Optional[dict]:
    """The best usenet release that beats the blocked download, or None.
    `covers(release)` says whether it is for the same episode(s) / movie."""
    blocked_rank = ranks.get(blocked_quality, -1)
    candidates = []
    for r in releases:
        if str(r.get("protocol", "")).lower() != "usenet":
            continue
        if not r.get("downloadAllowed"):
            continue
        if not covers(r):
            continue
        if r.get("customFormatScore", 0) <= blocked_score:
            continue
        rank = ranks.get(_quality_id(r), -1)
        if rank < blocked_rank:
            continue
        if any(
            not str(reason).lower().startswith(_QUEUE_REJECTION_PREFIXES)
            for reason in r.get("rejections") or []
        ):
            continue
        candidates.append((rank, r.get("customFormatScore", 0), -r.get("releaseWeight", 0), r))
    if not candidates:
        return None
    return max(candidates, key=lambda c: c[:3])[3]


class Monitor:
    """Import-blocked handling for one Sonarr or Radarr instance."""

    def __init__(self, arr: ArrClient, prefix: str = "", clock=time.monotonic):
        self.arr = arr
        self.prefix = prefix
        self.clock = clock
        self.first_seen: dict = {}
        self.last_search: dict = {}
        self.grabbed: set = set()
        self.replacements: dict = {}

    async def run_once(self) -> None:
        queue = await self.arr.queue()
        blocked = self._find_blocked(queue)

        now = self.clock()
        for state in (self.first_seen, self.last_search):
            for gone in set(state) - set(blocked):
                del state[gone]
        self.grabbed &= set(blocked)

        for download_id, items in blocked.items():
            first = self.first_seen.setdefault(download_id, now)
            if now - first < CONFIG.IMPORT_BLOCKED_GRACE_MINUTES * 60:
                continue
            last = self.last_search.get(download_id)
            if last is not None and now - last < CONFIG.IMPORT_BLOCKED_SEARCH_COOLDOWN_MINUTES * 60:
                continue
            try:
                await self._handle(download_id, items, queue)
            except Exception as e:
                log.error("%sFailed to handle blocked download %s: %s", self.prefix, items[0].get("title"), e)
            self.last_search[download_id] = self.clock()

    def _find_blocked(self, queue: list) -> dict:
        return find_blocked(queue, self.arr.MEDIA_KEY, self.arr.UNIT_KEY)

    async def _handle(self, download_id: str, items: list, queue: list) -> None:
        title = items[0].get("title", download_id)
        media_id = items[0][self.arr.MEDIA_KEY]
        unit_ids = {i[self.arr.UNIT_KEY] for i in items}

        media = await self.arr.media(media_id)
        if CONFIG.IGNORE_TAG_NAME:
            ignore_id = next(
                (
                    t["id"]
                    for t in await self.arr.tags()
                    if t.get("label", "").lower() == CONFIG.IGNORE_TAG_NAME.lower()
                ),
                None,
            )
            if ignore_id is not None and ignore_id in media.get("tags", []):
                log.debug("%sIgnoring blocked download (tagged %s): %s", self.prefix, CONFIG.IGNORE_TAG_NAME, title)
                return

        history = await self.arr.grab_history(download_id)
        if not history:
            log.info("%sSkipping blocked download that wasn't grabbed by the app: %s", self.prefix, title)
            return

        reasons = "; ".join(
            m for s in items[0].get("statusMessages") or [] for m in (s.get("messages") or [s.get("title", "")])
        )
        log.info("%sImport blocked: %s (%s)", self.prefix, title, reasons or "no reason given")

        score = max(
            [items[0].get("customFormatScore", 0)] + [h.get("customFormatScore", 0) for h in history]
        )
        all_have_files = all(self.arr.has_file(i, media) for i in items)

        # A replacement may already be on its way (grabbed by the app, or by us
        # just before a failed removal) -- don't grab a second one.
        queued_better = {
            q.get(self.arr.UNIT_KEY)
            for q in queue
            if q.get("downloadId") != download_id
            and q.get(self.arr.MEDIA_KEY) == media_id
            and str(q.get("trackedDownloadState", "")).lower() != "importblocked"
            and q.get("customFormatScore", 0) > score
        }
        if download_id in self.grabbed or unit_ids <= queued_better:
            await self._remove(download_id, title, "a replacement is already queued")
            return

        release = None
        capped = any(
            self.replacements.get(e, 0) >= CONFIG.IMPORT_BLOCKED_MAX_REPLACEMENTS for e in unit_ids
        )
        if capped:
            log.warning("%sReplacement limit reached, not searching: %s", self.prefix, title)
        else:
            releases = await self.arr.search(items)
            profile = await self.arr.quality_profile(media["qualityProfileId"])
            release = pick_replacement(
                releases,
                lambda r: self.arr.covers(r, media_id, unit_ids),
                score,
                _quality_id(items[0]),
                quality_ranks(profile),
            )

        if release is not None:
            log.info(
                "%s%sGRAB replacement (score %d > %d): %s",
                "[DRY] " if CONFIG.DRY_RUN else "",
                self.prefix,
                release.get("customFormatScore", 0),
                score,
                release.get("title"),
            )
            if not CONFIG.DRY_RUN:
                await self.arr.grab_release(release["guid"], release["indexerId"])
                self.grabbed.add(download_id)
                for e in unit_ids:
                    self.replacements[e] = self.replacements.get(e, 0) + 1
            await self._remove(download_id, title, "replaced by a higher scoring release")
        elif all_have_files:
            await self._remove(download_id, title, "no higher score available and a file is already on disk")
        else:
            log.warning("%sLeaving blocked download (no replacement, no file on disk): %s", self.prefix, title)

    async def _remove(self, download_id: str, title: str, why: str) -> None:
        if CONFIG.DRY_RUN:
            log.info("[DRY] %sREMOVE blocked download (%s): %s", self.prefix, why, title)
            return
        # The search can take a while: only remove what is still blocked.
        items = self._find_blocked(await self.arr.queue()).get(download_id)
        if not items:
            log.info("%sNo longer blocked, not removing: %s", self.prefix, title)
            return
        log.info("%sREMOVE blocked download (%s): %s", self.prefix, why, title)
        await self.arr.remove_queue_item(items[0]["id"])


def build_clients(session: aiohttp.ClientSession) -> list:
    """Every configured Sonarr instance plus Radarr. Independent of the
    unmonitor toggles (ENABLE_SONARR / ENABLE_RADARR)."""
    try:
        instances = CONFIG.sonarr_instances()
    except ValueError as e:
        log.error("Invalid Sonarr configuration: %s", e)
        instances = []
    # Always /api/v3, which Sonarr v5 still serves: its v5 queue and release
    # resources have different shapes.
    clients = [SonarrClient(i.url, i.api_key, session, "v3", name=i.name) for i in instances]
    if CONFIG.RADARR_URL and CONFIG.RADARR_API_KEY:
        clients.append(RadarrClient(CONFIG.RADARR_URL, CONFIG.RADARR_API_KEY, session))
    return clients


async def run(session: aiohttp.ClientSession) -> None:
    clients = build_clients(session)
    if not clients:
        log.error("ENABLE_IMPORT_MONITOR is set but neither Sonarr nor Radarr URL/API key is configured")
        return

    monitors = [Monitor(c, f"[{c.name}] " if len(clients) > 1 else "") for c in clients]
    log.info(
        "Import monitor started for %s (every %d seconds)",
        ", ".join(c.name for c in clients),
        CONFIG.IMPORT_MONITOR_INTERVAL,
    )
    while True:
        for monitor in monitors:
            try:
                await monitor.run_once()
            except Exception as e:
                log.error("%sImport monitor pass failed: %s", monitor.prefix, e)
        await asyncio.sleep(max(CONFIG.IMPORT_MONITOR_INTERVAL, 30))
