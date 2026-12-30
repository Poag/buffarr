"""The part of the v3 API Sonarr and Radarr share, as used by the import monitor.

Subclasses provide `session`, `_url(*parts)` and `_headers()`, plus the
app-specific `media`, `search`, `covers` and `has_file`.
"""

from typing import Optional


class ArrClient:
    MEDIA_KEY: str  # queue record key of the series / movie
    UNIT_KEY: str  # queue record key of the thing that gets a file

    async def _get(self, path: str, params: Optional[dict] = None):
        async with self.session.get(self._url(path), headers=self._headers(), params=params) as resp:
            resp.raise_for_status()
            return await resp.json()

    async def queue(self) -> list:
        records, page = [], 1
        while True:
            data = await self._get("queue", {"page": page, "pageSize": 250})
            records.extend(data["records"])
            if not data["records"] or len(records) >= data["totalRecords"]:
                return records
            page += 1

    async def tags(self) -> list:
        return await self._get("tag")

    async def quality_profile(self, profile_id: int) -> dict:
        return await self._get(f"qualityprofile/{profile_id}")

    async def grab_history(self, download_id: str) -> list:
        params = {"downloadId": download_id, "eventType": 1, "pageSize": 100}  # 1 = grabbed
        return (await self._get("history", params))["records"]

    async def grab_release(self, guid: str, indexer_id: int) -> None:
        body = {"guid": guid, "indexerId": indexer_id}
        async with self.session.post(self._url("release"), headers=self._headers(), json=body) as resp:
            resp.raise_for_status()

    async def remove_queue_item(self, queue_id: int) -> None:
        """Remove from the download client and blocklist, without letting the
        app start its own replacement search."""
        params = {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "true"}
        async with self.session.delete(
            self._url("queue", str(queue_id)), headers=self._headers(), params=params
        ) as resp:
            resp.raise_for_status()
