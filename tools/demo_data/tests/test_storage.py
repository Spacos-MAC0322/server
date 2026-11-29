from copy import deepcopy

import pytest
from mongomock import MongoClient

from tools.demo_data import storage
from tools.demo_data.generator import DemoConfig
from tools.demo_data.storage import complement_database


@pytest.fixture
def database():
    client = MongoClient()
    yield client["spacos_demo"]
    client.close()


def place(number=1, **fields):
    return {
        "_id": str(number),
        "name": "Espaco de teste",
        "source_keys": [f"mapas_saas:space:{number}"],
        "sources": [{"provider": "mapas_saas", "external_id": str(number)}],
        "publication_status": "review",
        **fields,
    }


def test_reexecution_is_idempotent_and_metadata_does_not_duplicate(database):
    database.places.insert_one(place())
    first = complement_database(database, DemoConfig(fill_percent=100))
    saved_place = database.places.find_one({})
    saved_curation = database.place_curations.find_one({})
    assert first["groups_applied"] == 7
    second = complement_database(database, DemoConfig(fill_percent=100))
    assert second["groups_planned"] == second["groups_applied"] == 0
    assert database.places.find_one({}) == saved_place
    assert database.place_curations.find_one({}) == saved_curation
    assert saved_place["publication_status"] == "review"
    assert len(saved_place["_demo_data"]) == 7
    assert len(saved_curation["_demo_data"]) == 4
    assert database.place_curations.count_documents({}) == 1


def test_dry_run_and_zero_percent_write_nothing(database):
    original = place()
    database.places.insert_one(deepcopy(original))
    result = complement_database(database, DemoConfig(fill_percent=100), dry_run=True)
    assert result["groups_planned"] == 7
    assert result["groups_applied"] == 0
    complement_database(database, DemoConfig(fill_percent=0))
    assert database.places.find_one({}) == original
    assert database.place_curations.count_documents({}) == 0


def test_other_databases_are_rejected_before_any_write():
    client = MongoClient()
    for name in ("spacos", "production", "spacos_test"):
        with pytest.raises(ValueError, match="somente"):
            complement_database(client[name], DemoConfig())
        assert client[name].list_collection_names() == []
    client.close()


def test_bad_identity_cancels_the_entire_run_before_writes(database):
    database.places.insert_many([place(), place(2, source_keys=[])])
    with pytest.raises(ValueError, match="source_keys"):
        complement_database(database, DemoConfig(fill_percent=100))
    assert database.places.count_documents({"_demo_data": {"$exists": True}}) == 0
    assert database.place_curations.count_documents({}) == 0


def test_genuine_curations_prices_and_source_metadata_survive(database):
    original = place(
        admission={"is_free": False, "price_min": 300},
        accessibility={"wheelchair": False},
    )
    database.places.insert_one(deepcopy(original))
    database.place_curations.insert_one(
        {
            "_id": "human-review",
            "place_id": "1",
            "lgbtqia_inclusion": False,
            "evidence": [{"description": "Curadoria existente"}],
        }
    )
    complement_database(database, DemoConfig(fill_percent=100))
    updated = database.places.find_one({})
    assert updated["admission"] == original["admission"]
    assert updated["accessibility"]["wheelchair"] is False
    assert updated["sources"] == original["sources"]
    assert updated["name"] == original["name"]
    curation = database.place_curations.find_one({})
    assert curation["_id"] == "human-review"
    assert curation["lgbtqia_inclusion"] is False
    assert curation["evidence"] == [{"description": "Curadoria existente"}]


def test_concurrent_real_price_wins_over_demo_plan(database, monkeypatch):
    database.places.insert_one(place())
    apply = storage._apply

    def concurrent_apply(collection, identity, values, config, source_key):
        if "admission.price_min" in values:
            collection.update_one(identity, {"$set": {"admission.price_min": 99}})
        return apply(collection, identity, values, config, source_key)

    monkeypatch.setattr(storage, "_apply", concurrent_apply)
    result = complement_database(database, DemoConfig(fill_percent=100))
    assert result["concurrent_skips"] == 1
    saved = database.places.find_one({})
    assert saved["admission"] == {"price_min": 99}
    assert all(
        not item["field"].startswith("admission.") for item in saved["_demo_data"]
    )


def test_generated_data_uses_existing_read_contracts(database):
    from app.schemas.place import PlaceDetailSchema

    database.places.insert_one(place())
    complement_database(database, DemoConfig(fill_percent=100))
    saved = database.places.find_one({})
    curation = database.place_curations.find_one({})
    response = PlaceDetailSchema.from_mongo(saved, curation=curation).model_dump()
    assert "_demo_data" not in response
    assert "_demo_data" not in response["curation"]
    assert response["badges"]["pet_friendly"] == curation["pet_friendly"]


def test_empty_demo_database_has_actionable_error(database):
    with pytest.raises(ValueError, match="importe um snapshot"):
        complement_database(database, DemoConfig())
