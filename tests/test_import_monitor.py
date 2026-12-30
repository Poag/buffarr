import pytest

from core.config import CONFIG
from import_monitor.job import Monitor, build_clients, find_blocked, pick_replacement, quality_ranks
from radarr.client import Client as RadarrClient
from sonarr.client import Client as SonarrClient

PROFILE = {
    "items": [
        {"quality": {"id": 4}},
        {"name": "1080p", "items": [{"quality": {"id": 3}}, {"quality": {"id": 15}}]},
    ]
}


def item(id=1, download_id="d1", episode_id=10, score=100, has_file=False, protocol="usenet",
         state="importBlocked"):
    return {
        "id": id, "downloadId": download_id, "seriesId": 1, "episodeId": episode_id,
        "seasonNumber": 1, "title": "Show.S01E01", "protocol": protocol,
        "trackedDownloadState": state, "customFormatScore": score,
        "quality": {"quality": {"id": 3}}, "episodeHasFile": has_file, "statusMessages": [],
    }


def release(score=200, episodes=(10,), quality=3, protocol="usenet", rejections=(), allowed=True):
    return {
        "guid": f"g{score}", "indexerId": 1, "title": f"rel-{score}", "protocol": protocol,
        "downloadAllowed": allowed, "mappedSeriesId": 1,
        "mappedEpisodeInfo": [{"id": e} for e in episodes], "customFormatScore": score,
        "quality": {"quality": {"id": quality}}, "rejections": list(rejections), "releaseWeight": 0,
    }


class FakeApi:
    """Stands in for the HTTP calls; the app-specific logic stays real."""

    def __init__(self, queue, releases=(), history=({"customFormatScore": 100},), tags=(), has_file=False):
        self.queue_items, self.found, self.history = list(queue), list(releases), list(history)
        self.media_tags, self.movie_has_file = list(tags), has_file
        self.grabs, self.removed, self.searches = [], [], 0

    async def queue(self):
        return list(self.queue_items)

    async def _get(self, path, params=None):
        if path == "release":
            self.searches += 1
            return self.found
        return {"qualityProfileId": 1, "tags": self.media_tags, "hasFile": self.movie_has_file}

    async def tags(self):
        return [{"id": 7, "label": "ignore"}]

    async def quality_profile(self, profile_id):
        return PROFILE

    async def grab_history(self, download_id):
        return self.history

    async def grab_release(self, guid, indexer_id):
        self.grabs.append(guid)

    async def remove_queue_item(self, queue_id):
        self.removed.append(queue_id)


class Sonarr(FakeApi, SonarrClient):
    pass


class Radarr(FakeApi, RadarrClient):
    pass


def movie(**kw):
    return {**item(**kw), "seriesId": None, "episodeId": None, "movieId": 5}


def movie_release(score=200, movie_id=5, **kw):
    return {**release(score, **kw), "mappedSeriesId": None, "mappedMovieId": movie_id}


@pytest.fixture(autouse=True)
def config(monkeypatch):
    monkeypatch.setattr(CONFIG, "DRY_RUN", False)
    monkeypatch.setattr(CONFIG, "IMPORT_BLOCKED_GRACE_MINUTES", 0)
    monkeypatch.setattr(CONFIG, "IMPORT_BLOCKED_SEARCH_COOLDOWN_MINUTES", 60)


async def run(sonarr):
    await Monitor(sonarr).run_once()
    return sonarr


def test_only_blocked_usenet_is_considered():
    queue = [item(), item(2, "d2", protocol="torrent"), item(3, "d3", state="importPending")]
    assert list(find_blocked(queue, "seriesId", "episodeId")) == ["d1"]


async def test_higher_score_is_grabbed_and_blocked_removed():
    sonarr = await run(Sonarr([item()], [release(200), release(300)]))
    assert sonarr.grabs == ["g300"] and sonarr.removed == [1]


async def test_no_replacement_with_file_removes():
    sonarr = await run(Sonarr([item(has_file=True)], [release(100)]))
    assert sonarr.grabs == [] and sonarr.removed == [1]


async def test_no_replacement_without_file_is_left():
    sonarr = await run(Sonarr([item()]))
    assert sonarr.grabs == [] and sonarr.removed == []


@pytest.mark.parametrize(
    "bad",
    [
        release(protocol="torrent"),
        release(score=100),
        release(quality=4),
        release(episodes=(10, 11)),
        release(rejections=["Release is blocklisted"]),
        release(rejections=["Release in queue is of equal or higher preference", "Unknown Series"]),
        release(allowed=False),
    ],
)
def test_unsuitable_releases(bad):
    covers = lambda r: Sonarr([]).covers(r, 1, {10})
    assert pick_replacement([bad], covers, 100, 3, quality_ranks(PROFILE)) is None


def test_queue_rejection_is_tolerated():
    covers = lambda r: True
    r = release(rejections=["Release in queue already meets cutoff: WEBDL-1080p"])
    assert pick_replacement([r], covers, 100, 3, quality_ranks(PROFILE)) is r


async def test_grab_history_score_counts():
    sonarr = await run(Sonarr([item(score=0)], [release(50)]))
    assert sonarr.grabs == []


async def test_season_pack_needs_full_cover_and_all_files():
    pack = [item(1, episode_id=10, has_file=True), item(2, episode_id=11)]
    sonarr = await run(Sonarr(pack, [release(200, episodes=(10,))]))
    assert sonarr.grabs == [] and sonarr.removed == []

    sonarr = await run(Sonarr(pack, [release(200, episodes=(10, 11))]))
    assert sonarr.grabs == ["g200"] and sonarr.removed == [1]


async def test_replacement_already_queued_is_not_grabbed_again():
    queue = [item(), item(2, "d2", score=200, state="downloading")]
    sonarr = await run(Sonarr(queue, [release(300)]))
    assert sonarr.grabs == [] and sonarr.removed == [1]


@pytest.mark.parametrize("kw", [{"history": ()}, {"tags": (7,)}])
async def test_skipped_downloads(kw):
    sonarr = await run(Sonarr([item(has_file=True)], **kw))
    assert sonarr.searches == 0 and sonarr.removed == []


async def test_dry_run_changes_nothing(monkeypatch):
    monkeypatch.setattr(CONFIG, "DRY_RUN", True)
    sonarr = await run(Sonarr([item()], [release()]))
    assert sonarr.searches == 1 and sonarr.grabs == [] and sonarr.removed == []


async def test_grace_and_cooldown(monkeypatch):
    monkeypatch.setattr(CONFIG, "IMPORT_BLOCKED_GRACE_MINUTES", 15)
    now = [0]
    sonarr = Sonarr([item()])
    monitor = Monitor(sonarr, clock=lambda: now[0])
    for t, searches in [(0, 0), (899, 0), (900, 1), (1200, 1), (900 + 3600, 2)]:
        now[0] = t
        await monitor.run_once()
        assert sonarr.searches == searches, t


async def test_replacement_cap(monkeypatch):
    monkeypatch.setattr(CONFIG, "IMPORT_BLOCKED_MAX_REPLACEMENTS", 0)
    sonarr = await run(Sonarr([item(has_file=True)], [release()]))
    assert sonarr.searches == 0 and sonarr.removed == [1]


async def test_radarr_replaces_movie():
    radarr = await run(Radarr([movie()], [movie_release(300, movie_id=6), movie_release(200)]))
    assert radarr.grabs == ["g200"] and radarr.removed == [1]


@pytest.mark.parametrize("has_file,removed", [(True, [1]), (False, [])])
async def test_radarr_removes_only_when_movie_has_file(has_file, removed):
    radarr = await run(Radarr([movie()], has_file=has_file))
    assert radarr.grabs == [] and radarr.removed == removed


async def test_radarr_cutoff_rejection_is_tolerated():
    rejected = movie_release(rejections=["Quality for release in queue already meets cutoff: WEBDL-1080p"])
    radarr = await run(Radarr([movie()], [rejected]))
    assert radarr.grabs == ["g200"]


def test_radarr_is_covered_independently_of_unmonitor(monkeypatch):
    monkeypatch.setattr(CONFIG, "ENABLE_RADARR", False)
    monkeypatch.setattr(CONFIG, "RADARR_URL", "http://radarr")
    monkeypatch.setattr(CONFIG, "RADARR_API_KEY", "k")
    monkeypatch.setattr(CONFIG, "SONARR_URL", "")
    monkeypatch.setattr(CONFIG, "SONARR_INSTANCES", "")
    assert [c.name for c in build_clients(None)] == ["radarr"]
