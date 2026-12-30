"""Radarr API client used by the import monitor."""

import aiohttp

from common.arr import ArrClient


class Client(ArrClient):
    MEDIA_KEY = "movieId"
    UNIT_KEY = "movieId"

    def __init__(self, base_url: str, api_key: str, session: aiohttp.ClientSession, name: str = "radarr"):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.session = session

    def _headers(self):
        return {"X-Api-Key": self.api_key, "Accept": "application/json"}

    def _url(self, *parts: str) -> str:
        return "/".join([self.base_url, "api", "v3", *parts])

    async def media(self, movie_id: int) -> dict:
        return await self._get(f"movie/{movie_id}")

    def has_file(self, item: dict, movie: dict) -> bool:
        return bool(movie.get("hasFile"))

    async def search(self, items: list) -> list:
        return await self._get("release", {"movieId": items[0]["movieId"]})

    def covers(self, release: dict, movie_id: int, unit_ids: set) -> bool:
        return release.get("mappedMovieId") == movie_id
