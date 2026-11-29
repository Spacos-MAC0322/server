"""Apply pure generation plans with conditional, idempotent MongoDB writes."""

from dataclasses import asdict, dataclass

from pymongo.errors import DuplicateKeyError

from .generator import (
    DEMO_DATABASE,
    DemoConfig,
    DemoDataError,
    evidence,
    plan_curation,
    plan_place,
    stable_identity,
)


@dataclass
class DemoReport:
    database: str = DEMO_DATABASE
    dry_run: bool = False
    places_scanned: int = 0
    groups_planned: int = 0
    fields_planned: int = 0
    groups_applied: int = 0
    concurrent_skips: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


def _apply(collection, identity, values, config, source_key) -> bool:
    # MongoDB's {field: None} matches absent and null, but not false/0/"".
    # If another writer populated a candidate meanwhile, preserve their value.
    query = {**identity, **dict.fromkeys(values)}
    metadata = [
        evidence(config, source_key, key, value) for key, value in values.items()
    ]
    result = collection.update_one(
        query,
        {
            "$set": values,
            "$addToSet": {"_demo_data": {"$each": metadata}},
        },
    )
    return result.modified_count == 1


def complement_database(database, config: DemoConfig, *, dry_run=False) -> dict:
    """Refuse the normal database; never create places or change publication.

    Metadata is written atomically with each field group on its own document.
    `_demo_data` is permitted by the existing validators and ignored by API read
    models. No schema, API, application dependency or new collection is needed.
    """
    if database.name != DEMO_DATABASE:
        raise DemoDataError(f"O gerador aceita somente o banco {DEMO_DATABASE}")
    places = list(database.places.find({}))
    # Validate every identity before any writes, including with --dry-run.
    identities = {place["_id"]: stable_identity(place) for place in places}
    if not places:
        raise DemoDataError(
            "Banco demo vazio; importe um snapshot antes de complementar"
        )
    curations = {row["place_id"]: row for row in database.place_curations.find({})}
    report = DemoReport(dry_run=dry_run)
    for place in places:
        report.places_scanned += 1
        source_key = identities[place["_id"]]
        curation = curations.get(place["_id"], {})
        groups = plan_place(place, config)
        curation_groups = plan_curation(place, curation, config)
        all_groups = groups + curation_groups
        report.groups_planned += len(all_groups)
        report.fields_planned += sum(len(group) for group in all_groups)
        if dry_run:
            continue
        if curation_groups and not curation:
            try:
                database.place_curations.update_one(
                    {"place_id": place["_id"]},
                    {
                        "$setOnInsert": {
                            "_id": f"demo:{place['_id']}",
                            "place_id": place["_id"],
                        }
                    },
                    upsert=True,
                )
            except DuplicateKeyError:
                # A concurrent run inserted the same unique place_id.
                if not database.place_curations.find_one({"place_id": place["_id"]}):
                    raise
        for collection, identity, plans in (
            (database.places, {"_id": place["_id"]}, groups),
            (database.place_curations, {"place_id": place["_id"]}, curation_groups),
        ):
            for values in plans:
                applied = _apply(collection, identity, values, config, source_key)
                report.groups_applied += int(applied)
                report.concurrent_skips += int(not applied)
    return report.as_dict()
