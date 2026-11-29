"""Automated integration tests for user favorites and visited places."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from pymongo.errors import AutoReconnect

from app.core.database import ensure_indexes, initialize_database
from app.repositories import user_repository
from app.repositories.user_repository import UserRepository

ANA = {"name": "Ana", "email": "ana@example.com", "password": "senha-segura"}
BRUNO = {"name": "Bruno", "email": "bruno@example.com", "password": "senha-segura"}


def place_doc(identity: str, *, status: str = "published", name: str = "Museu"):
    return {
        "_id": identity,
        "name": name,
        "publication_status": status,
        "categories": ["Museu"],
        "location": {"type": "Point", "coordinates": [-46.63, -23.55]},
        "source_keys": [f"test:{identity}"],
        "sources": [{"provider": "test", "external_id": identity}],
        "admission": {"is_free": True},
        "accessibility": {"wheelchair": True},
    }


@pytest.fixture(autouse=True)
async def indexes(db) -> None:
    await ensure_indexes(db)


async def auth_headers(client, **overrides) -> dict[str, str]:
    payload = ANA | overrides
    await client.post("/api/auth/register", json=payload)
    response = await client.post(
        "/api/auth/login",
        json={"email": payload["email"], "password": payload["password"]},
    )
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_favorites_require_authentication(client):
    assert (await client.get("/api/users/me/favorites")).status_code == 401
    assert (await client.post("/api/users/me/favorites/p1")).status_code == 401
    assert (await client.delete("/api/users/me/favorites/p1")).status_code == 401


async def test_add_list_and_remove_favorites_populated_with_place_summary(client, db):
    headers = await auth_headers(client)
    await db.places.insert_many(
        [
            place_doc("mapas_saas:space:31", name="Casa de Cultura do Butantã"),
            place_doc("mapas_saas:space:42", name="Centro Cultural São Paulo"),
        ]
    )
    await db.place_curations.insert_one(
        {
            "_id": "c-31",
            "place_id": "mapas_saas:space:31",
            "hidden_gem": True,
            "family_friendly": True,
        }
    )

    initial = await client.get("/api/users/me/favorites", headers=headers)
    assert initial.status_code == 200
    assert initial.json() == []

    post1 = await client.post(
        "/api/users/me/favorites/mapas_saas%3Aspace%3A31", headers=headers
    )
    assert post1.status_code == 201
    created = post1.json()
    assert created == {
        "id": "mapas_saas:space:31",
        "name": "Casa de Cultura do Butantã",
        "primary_category": "Museu",
        "location": {"type": "Point", "coordinates": [-46.63, -23.55]},
        "badges": {
            "is_free": True,
            "wheelchair": True,
            "pet_friendly": None,
            "family_friendly": True,
            "lgbtqia_inclusion": None,
            "hidden_gem": True,
        },
    }

    # Re-adding the same favorite is idempotent and does not duplicate items
    duplicate = await client.post(
        "/api/users/me/favorites/mapas_saas%3Aspace%3A31", headers=headers
    )
    assert duplicate.status_code == 201

    post2 = await client.post(
        "/api/users/me/favorites/mapas_saas%3Aspace%3A42", headers=headers
    )
    assert post2.status_code == 201

    listed = await client.get("/api/users/me/favorites", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [
        "mapas_saas:space:31",
        "mapas_saas:space:42",
    ]

    deleted = await client.delete(
        "/api/users/me/favorites/mapas_saas%3Aspace%3A31", headers=headers
    )
    assert deleted.status_code == 204
    assert deleted.content == b""

    listed_after = await client.get("/api/users/me/favorites", headers=headers)
    assert [item["id"] for item in listed_after.json()] == ["mapas_saas:space:42"]


async def test_favorites_are_isolated_per_user_account(client, db):
    ana_headers = await auth_headers(client)
    bruno_headers = await auth_headers(client, **BRUNO)
    await db.places.insert_many(
        [
            place_doc("p-ana", name="Espaço da Ana"),
            place_doc("p-bruno", name="Espaço do Bruno"),
        ]
    )

    await client.post("/api/users/me/favorites/p-ana", headers=ana_headers)
    await client.post("/api/users/me/favorites/p-bruno", headers=bruno_headers)

    ana_list = (await client.get("/api/users/me/favorites", headers=ana_headers)).json()
    bruno_list = (
        await client.get("/api/users/me/favorites", headers=bruno_headers)
    ).json()

    assert [item["id"] for item in ana_list] == ["p-ana"]
    assert [item["id"] for item in bruno_list] == ["p-bruno"]

    # Bruno attempting to delete Ana's favorite does not affect Ana's list
    await client.delete("/api/users/me/favorites/p-ana", headers=bruno_headers)
    ana_list_after = (
        await client.get("/api/users/me/favorites", headers=ana_headers)
    ).json()
    assert [item["id"] for item in ana_list_after] == ["p-ana"]


async def test_add_favorite_returns_404_when_place_missing_or_unpublished(client, db):
    headers = await auth_headers(client)
    await db.places.insert_one(place_doc("review-place", status="review"))

    for pid in ("nao-existe", "review-place"):
        res = await client.post(f"/api/users/me/favorites/{pid}", headers=headers)
        assert res.status_code == 404
        assert res.json()["detail"] == "Espaço não encontrado."


async def test_favorites_return_503_on_database_error(client, monkeypatch):
    headers = await auth_headers(client)

    monkeypatch.setattr(
        UserRepository,
        "list_favorites",
        AsyncMock(side_effect=AutoReconnect("db down")),
    )
    assert (
        await client.get("/api/users/me/favorites", headers=headers)
    ).status_code == 503

    monkeypatch.setattr(
        UserRepository,
        "add_favorite",
        AsyncMock(side_effect=AutoReconnect("db down")),
    )
    assert (
        await client.post("/api/users/me/favorites/p1", headers=headers)
    ).status_code == 503

    monkeypatch.setattr(
        UserRepository,
        "remove_favorite",
        AsyncMock(side_effect=AutoReconnect("db down")),
    )
    assert (
        await client.delete("/api/users/me/favorites/p1", headers=headers)
    ).status_code == 503


# Visited places (user story #18). One user_places document holds both the favorite
# and the visit, so the two lists must stay independent.


@pytest.fixture
def clock(monkeypatch):
    """Controls the visited_at timestamps written by the repository."""
    times = iter(datetime(2026, 11, day, 15, 0, tzinfo=UTC) for day in range(1, 29))
    monkeypatch.setattr(user_repository, "_now", lambda: next(times))


async def test_visited_require_authentication(client):
    assert (await client.get("/api/users/me/visited")).status_code == 401
    assert (await client.post("/api/users/me/visited/p1")).status_code == 401
    assert (await client.delete("/api/users/me/visited/p1")).status_code == 401


async def test_mark_list_and_unmark_visited_with_the_visit_date(client, db, clock):
    headers = await auth_headers(client)
    await db.places.insert_many(
        [place_doc("p-museu", name="Museu"), place_doc("p-teatro", name="Teatro")]
    )

    assert (await client.get("/api/users/me/visited", headers=headers)).json() == []

    first = await client.post("/api/users/me/visited/p-museu", headers=headers)
    assert first.status_code == 201
    assert first.json()["id"] == "p-museu"
    assert first.json()["name"] == "Museu"
    assert first.json()["visited_at"] == "2026-11-01T15:00:00Z"
    await client.post("/api/users/me/visited/p-teatro", headers=headers)

    listed = (await client.get("/api/users/me/visited", headers=headers)).json()
    # Most recent visit first.
    assert [(item["id"], item["visited_at"]) for item in listed] == [
        ("p-teatro", "2026-11-02T15:00:00Z"),
        ("p-museu", "2026-11-01T15:00:00Z"),
    ]

    removed = await client.delete("/api/users/me/visited/p-museu", headers=headers)
    assert removed.status_code == 204
    assert removed.content == b""
    listed_after = (await client.get("/api/users/me/visited", headers=headers)).json()
    assert [item["id"] for item in listed_after] == ["p-teatro"]
    stored = await db.user_places.find_one({"place_id": "p-museu"})
    assert stored["is_visited"] is False
    assert stored["visited_at"] is None


async def test_marking_again_keeps_the_first_visit_date(client, db, clock):
    headers = await auth_headers(client)
    await db.places.insert_one(place_doc("p-museu"))

    await client.post("/api/users/me/visited/p-museu", headers=headers)
    again = await client.post("/api/users/me/visited/p-museu", headers=headers)
    assert again.status_code == 201
    assert again.json()["visited_at"] == "2026-11-01T15:00:00Z"
    assert await db.user_places.count_documents({}) == 1

    # Unmarking and marking again records a new visit.
    await client.delete("/api/users/me/visited/p-museu", headers=headers)
    remarked = await client.post("/api/users/me/visited/p-museu", headers=headers)
    assert remarked.json()["visited_at"] == "2026-11-03T15:00:00Z"


async def test_unmarking_a_place_that_was_not_visited_is_harmless(client, db):
    headers = await auth_headers(client)
    response = await client.delete("/api/users/me/visited/p-nada", headers=headers)
    assert response.status_code == 204
    assert await db.user_places.count_documents({}) == 0


async def test_favorite_and_visited_are_independent_on_the_same_place(
    client, db, clock
):
    headers = await auth_headers(client)
    await db.places.insert_one(place_doc("p-museu", name="Museu"))

    await client.post("/api/users/me/favorites/p-museu", headers=headers)
    await client.post("/api/users/me/visited/p-museu", headers=headers)
    stored = await db.user_places.find({}).to_list()
    assert len(stored) == 1
    assert stored[0]["is_favorite"] is True
    assert stored[0]["is_visited"] is True

    await client.delete("/api/users/me/favorites/p-museu", headers=headers)
    visited = (await client.get("/api/users/me/visited", headers=headers)).json()
    assert [item["id"] for item in visited] == ["p-museu"]

    await client.post("/api/users/me/favorites/p-museu", headers=headers)
    await client.delete("/api/users/me/visited/p-museu", headers=headers)
    favorites = (await client.get("/api/users/me/favorites", headers=headers)).json()
    assert [item["id"] for item in favorites] == ["p-museu"]
    assert (await client.get("/api/users/me/visited", headers=headers)).json() == []


async def test_visiting_creates_a_link_that_is_not_a_favorite(client, db):
    headers = await auth_headers(client)
    await db.places.insert_one(place_doc("p-museu"))
    await client.post("/api/users/me/visited/p-museu", headers=headers)
    stored = await db.user_places.find_one({"place_id": "p-museu"})
    assert stored["is_favorite"] is False
    assert (await client.get("/api/users/me/favorites", headers=headers)).json() == []


async def test_visited_are_isolated_per_user_account(client, db):
    ana = await auth_headers(client)
    bruno = await auth_headers(client, **BRUNO)
    await db.places.insert_many([place_doc("p-ana"), place_doc("p-bruno")])

    await client.post("/api/users/me/visited/p-ana", headers=ana)
    await client.post("/api/users/me/visited/p-bruno", headers=bruno)
    await client.delete("/api/users/me/visited/p-ana", headers=bruno)

    ana_list = (await client.get("/api/users/me/visited", headers=ana)).json()
    bruno_list = (await client.get("/api/users/me/visited", headers=bruno)).json()
    assert [item["id"] for item in ana_list] == ["p-ana"]
    assert [item["id"] for item in bruno_list] == ["p-bruno"]


async def test_mark_visited_returns_404_for_missing_or_unpublished_place(client, db):
    headers = await auth_headers(client)
    await db.places.insert_one(place_doc("p-rascunho", status="review"))

    for place_id in ["p-rascunho", "p-inexistente"]:
        response = await client.post(
            f"/api/users/me/visited/{place_id}", headers=headers
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "Espaço não encontrado."
    assert await db.user_places.count_documents({}) == 0


async def test_visited_list_hides_places_no_longer_published(client, db):
    headers = await auth_headers(client)
    await db.places.insert_many([place_doc("p-museu"), place_doc("p-teatro")])
    await client.post("/api/users/me/visited/p-museu", headers=headers)
    await client.post("/api/users/me/visited/p-teatro", headers=headers)

    await db.places.update_one(
        {"_id": "p-teatro"}, {"$set": {"publication_status": "review"}}
    )
    listed = (await client.get("/api/users/me/visited", headers=headers)).json()
    assert [item["id"] for item in listed] == ["p-museu"]


@pytest.mark.parametrize(
    ("method", "path", "patched", "detail"),
    [
        ("GET", "/api/users/me/visited", "list_visited", "consultar os destinos"),
        ("POST", "/api/users/me/visited/p1", "add_visited", "marcar este espaço"),
        ("DELETE", "/api/users/me/visited/p1", "remove_visited", "desmarcar"),
    ],
)
async def test_visited_return_503_on_database_error(
    client, monkeypatch, method, path, patched, detail
):
    headers = await auth_headers(client)
    monkeypatch.setattr(
        UserRepository,
        patched,
        AsyncMock(side_effect=AutoReconnect("secret database details")),
    )
    response = await client.request(method, path, headers=headers)
    assert response.status_code == 503
    assert detail in response.json()["detail"]
    assert "secret" not in response.text


@pytest.mark.integration
async def test_visited_documents_pass_the_mongodb_validator(real_db):
    """user_places requires is_favorite and is_visited on every document."""
    await initialize_database(real_db)
    await real_db.places.insert_one(place_doc("p-museu"))
    repository = UserRepository(real_db)

    visited = await repository.add_visited("ana", "p-museu")
    assert visited.visited_at is not None
    await repository.add_favorite("ana", "p-museu")
    assert await repository.remove_visited("ana", "p-museu") is True
    assert [place.id for place in await repository.list_favorites("ana")] == ["p-museu"]
    assert await repository.list_visited("ana") == []
