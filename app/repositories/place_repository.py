"""Persistence and map-area queries for normalized places."""

from collections.abc import Callable, Iterable, Mapping
from sys import float_info
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase


def _validate_coordinate(name: str, value: float, limit: int) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not -limit <= value <= limit
    ):
        raise ValueError(f"{name} must be finite and within [-{limit}, {limit}]")


class PlaceRepository:
    def __init__(self, database: AsyncDatabase):
        # Connections, validators and indexes belong to core.database.
        self.collection = database.places
        self.curations = database.place_curations

    async def find_published_by_id(self, place_id: str) -> dict | None:
        return await self.collection.find_one(
            {"_id": place_id, "publication_status": "published"}
        )

    async def find_curation(self, place_id: str) -> dict | None:
        return await self.curations.find_one({"place_id": place_id})

    async def find_curations(self, place_ids: Iterable[str]) -> dict[str, dict]:
        """Read badge flags in one batch; full curation evidence stays in MongoDB."""
        identities = list(dict.fromkeys(place_ids))
        if not identities:
            return {}
        rows = await self.curations.find(
            {"place_id": {"$in": identities}},
            {
                "_id": 0,
                "place_id": 1,
                "pet_friendly": 1,
                "family_friendly": 1,
                "lgbtqia_inclusion": 1,
                "hidden_gem": 1,
            },
        ).to_list()
        return {row["place_id"]: row for row in rows}

    async def upsert_many(
        self,
        places: Iterable[Mapping[str, Any]],
        *,
        on_progress: Callable[[int], None] | None = None,
    ) -> int:
        """Insert/update in order, returning the number successfully processed.

        Input is normalized storage documents, not frontend response models.
        Reimports preserve identity, publication status, other sources and curated
        fields. Writes are sequential, not a transaction. On failure, the original
        exception propagates; on_progress reports completed writes for sync_runs.
        """
        imported = 0
        for place in places:
            identity = place["_id"]
            keys = place["source_keys"]
            incoming_sources = place["sources"]
            if not isinstance(identity, str) or not identity.strip():
                raise ValueError("Place _id must be a nonblank string")
            if (
                not isinstance(keys, list)
                or not keys
                or any(not isinstance(k, str) or not k.strip() for k in keys)
            ):
                raise ValueError("Place source_keys must be a nonempty list of strings")
            if (
                not isinstance(incoming_sources, list)
                or not incoming_sources
                or any(
                    not isinstance(s, Mapping)
                    or not isinstance(s.get("provider"), str)
                    or not isinstance(s.get("external_id"), str)
                    for s in incoming_sources
                )
            ):
                raise ValueError("Place sources must identify provider and external_id")
            matches = (
                await self.collection.find(
                    {
                        "$or": [
                            {"_id": identity},
                            {"source_keys": {"$in": keys}},
                        ]
                    }
                )
                .limit(2)
                .to_list()
            )
            if len(matches) > 1:
                raise ValueError(
                    "Source keys identify multiple places; manual merge required"
                )
            existing = matches[0] if matches else None
            values = {
                k: v
                for k, v in place.items()
                if k
                not in {
                    "_id",
                    "source_keys",
                    "sources",
                    "publication_status",
                }
            }
            sources = {
                (s["provider"], s["external_id"]): dict(s)
                for s in [
                    *(existing.get("sources", []) if existing else []),
                    *incoming_sources,
                ]
            }
            if (
                existing
                and existing.get("data_quality", {}).get("detail_level") == "curated"
            ):
                values = {}
            values["sources"] = list(sources.values())
            await self.collection.update_one(
                {"_id": existing["_id"] if existing else identity},
                {
                    "$set": values,
                    "$setOnInsert": {"_id": identity, "publication_status": "review"},
                    "$addToSet": {"source_keys": {"$each": keys}},
                },
                upsert=True,
            )
            imported += 1
            if on_progress is not None:
                on_progress(imported)
        return imported

    async def apply_update(self, place_id: str, update: Mapping[str, Any]) -> None:
        """Apply a prepared MongoDB update (e.g. enrichment backfill) to one place."""
        await self.collection.update_one({"_id": place_id}, dict(update))

    async def find_all(self, *, exclude_ids: Iterable[str] = ()) -> list[dict]:
        """Return storage documents of every status, ordered by stable identity.

        exclude_ids leaves out those places (e.g. the ones a user already visited).
        """
        query = _exclusion(exclude_ids)
        return await self.collection.find(query).sort("_id", 1).to_list()

    async def find_nearby(
        self, lat: float, lng: float, radius_meters: float
    ) -> list[dict]:
        """Return places within the radius, ordered by increasing distance.

        The location_2dsphere index uses GeoJSON coordinates [lng, lat]. As in
        find_in_bounds, the caller applies publication filters when needed.
        """
        return await self.collection.find(
            {"location": _near_clause(lat, lng, radius_meters)}
        ).to_list()

    async def find_in_bounds(
        self,
        sw_lat: float,
        sw_lng: float,
        ne_lat: float,
        ne_lng: float,
    ) -> list[dict]:
        """Return places within a local GeoJSON polygon, not ordered by distance.

        Arguments use latitude/longitude; MongoDB coordinates use longitude first.
        Bounds must describe a nonempty local area without crossing the date line.
        Missing/null locations are naturally excluded. Publication filtering and
        response schemas belong to the calling service, as with find_all().
        """
        return (
            await self.collection.find(
                {"location": _bounds_clause(sw_lat, sw_lng, ne_lat, ne_lng)}
            )
            .sort("_id", 1)
            .to_list()
        )

    async def find_matching(
        self,
        conditions: list[dict],
        *,
        bounds: tuple[float, float, float, float] | None = None,
        near: tuple[float, float, float] | None = None,
        projection: Mapping[str, Any] | None = None,
        exclude_ids: Iterable[str] = (),
    ) -> list[dict]:
        """Places meeting every condition, optionally within bounds or a radius.

        `near` is (lat, lng, radius_km); its results come nearest first, others
        in storage order. Conditions are built by the search service.
        exclude_ids leaves out those places (e.g. the ones a user already visited).
        """
        query: dict[str, Any] = {"$and": conditions} if conditions else {}
        query |= _exclusion(exclude_ids)
        if bounds is not None and near is not None:
            raise ValueError("Use bounds or near, not both")
        if bounds is not None:
            query["location"] = _bounds_clause(*bounds)
        elif near is not None:
            lat, lng, radius_km = near
            query["location"] = _near_clause(lat, lng, radius_km * 1000)
        return await self.collection.find(query, projection).to_list()


def _exclusion(place_ids: Iterable[str]) -> dict:
    """Query clause leaving out the given place ids ($nin); empty when none."""
    ids = sorted(set(place_ids))
    return {"_id": {"$nin": ids}} if ids else {}


def _near_clause(lat: float, lng: float, radius_meters: float) -> dict:
    _validate_coordinate("lat", lat, 90)
    _validate_coordinate("lng", lng, 180)
    if (
        isinstance(radius_meters, bool)
        or not isinstance(radius_meters, (int, float))
        or not 0 <= radius_meters <= float_info.max
    ):
        raise ValueError("radius_meters must be finite and nonnegative")
    return {
        "$nearSphere": {
            "$geometry": {"type": "Point", "coordinates": [lng, lat]},
            "$maxDistance": float(radius_meters),
        }
    }


def _bounds_clause(sw_lat: float, sw_lng: float, ne_lat: float, ne_lng: float) -> dict:
    for name, value, limit in (
        ("sw_lat", sw_lat, 90),
        ("ne_lat", ne_lat, 90),
        ("sw_lng", sw_lng, 180),
        ("ne_lng", ne_lng, 180),
    ):
        _validate_coordinate(name, value, limit)
    if sw_lat >= ne_lat or sw_lng >= ne_lng:
        raise ValueError("Southwest bounds must be below northeast bounds")
    if ne_lng - sw_lng >= 180:
        raise ValueError("Local bounds must span less than 180 degrees longitude")
    ring = [
        [sw_lng, sw_lat],
        [ne_lng, sw_lat],
        [ne_lng, ne_lat],
        [sw_lng, ne_lat],
        [sw_lng, sw_lat],
    ]
    return {"$geoWithin": {"$geometry": {"type": "Polygon", "coordinates": [ring]}}}
