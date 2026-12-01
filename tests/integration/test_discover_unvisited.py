"""Hiding places the user already visited from search and discovery (story #5)."""

from unittest.mock import AsyncMock

import pytest
from pymongo.errors import AutoReconnect

from app.core.database import ensure_indexes, initialize_database
from app.repositories.place_repository import PlaceRepository
from app.repositories.user_repository import UserRepository

ANA = {"name": "Ana", "email": "ana@example.com", "password": "senha-segura"}
BRUNO = {"name": "Bruno", "email": "bruno@example.com", "password": "senha-segura"}


def place(identity: str, **fields):
    """A published, located place; is_independent makes it eligible for discovery."""
    return {
        "_id": identity,
        "name": f"Local {identity}",
        "publication_status": "published",
        "location": {"type": "Point", "coordinates": [-46.63, -23.55]},
        "source_keys": [f"test:{identity}"],
        "region_zone": "Centro",
        "is_independent": True,
        **fields,
    }


@pytest.fixture(autouse=True)
async def places(db) -> None:
    await ensure_indexes(db)
    await db.places.insert_many(
        [place("museu"), place("teatro"), place("sesc", region_zone="Oeste")]
    )


async def auth_headers(client, user=ANA) -> dict[str, str]:
    await client.post("/api/auth/register", json=user)
    response = await client.post(
        "/api/auth/login", json={"email": user["email"], "password": user["password"]}
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def ids(client, path: str, headers=None, **params) -> list[str]:
    response = await client.get(path, params=params, headers=headers)
    assert response.status_code == 200
    return sorted(item["id"] for item in response.json())


@pytest.mark.parametrize("path", ["/api/search", "/api/search/discover"])
async def test_hide_visited_leaves_out_the_users_visited_places(client, path):
    ana = await auth_headers(client)
    await client.post("/api/users/me/visited/museu", headers=ana)
    await client.post("/api/users/me/visited/sesc", headers=ana)

    assert await ids(client, path, ana, hide_visited="true") == ["teatro"]
    # Without the option, the visited places still show up.
    assert await ids(client, path, ana) == ["museu", "sesc", "teatro"]
    assert await ids(client, path, ana, hide_visited="false") == [
        "museu",
        "sesc",
        "teatro",
    ]


@pytest.mark.parametrize("path", ["/api/search", "/api/search/discover"])
async def test_hide_visited_is_ignored_for_visitors(client, path):
    ana = await auth_headers(client)
    await client.post("/api/users/me/visited/museu", headers=ana)

    assert await ids(client, path, hide_visited="true") == ["museu", "sesc", "teatro"]


async def test_hide_visited_is_ignored_with_an_invalid_token(client):
    headers = {"Authorization": "Bearer token-invalido"}
    assert await ids(client, "/api/search", headers, hide_visited="true") == [
        "museu",
        "sesc",
        "teatro",
    ]


async def test_only_the_logged_in_users_visits_are_hidden(client):
    ana = await auth_headers(client)
    bruno = await auth_headers(client, BRUNO)
    await client.post("/api/users/me/visited/museu", headers=ana)
    await client.post("/api/users/me/visited/teatro", headers=bruno)

    assert await ids(client, "/api/search", ana, hide_visited="true") == [
        "sesc",
        "teatro",
    ]
    assert await ids(client, "/api/search", bruno, hide_visited="true") == [
        "museu",
        "sesc",
    ]


async def test_unmarking_a_visit_brings_the_place_back(client):
    ana = await auth_headers(client)
    await client.post("/api/users/me/visited/museu", headers=ana)
    await client.delete("/api/users/me/visited/museu", headers=ana)

    assert await ids(client, "/api/search", ana, hide_visited="true") == [
        "museu",
        "sesc",
        "teatro",
    ]


async def test_hide_visited_combines_with_the_other_filters(client):
    ana = await auth_headers(client)
    await client.post("/api/users/me/visited/museu", headers=ana)

    assert await ids(
        client, "/api/search", ana, hide_visited="true", regions="Centro"
    ) == ["teatro"]


async def test_favorites_are_not_hidden(client):
    """Only visits count: a favorite place that was not visited stays visible."""
    ana = await auth_headers(client)
    await client.post("/api/users/me/favorites/museu", headers=ana)

    assert "museu" in await ids(client, "/api/search", ana, hide_visited="true")


@pytest.mark.parametrize("path", ["/api/search", "/api/search/discover"])
async def test_database_error_while_reading_visits_returns_503(
    client, monkeypatch, path
):
    ana = await auth_headers(client)
    monkeypatch.setattr(
        UserRepository,
        "visited_place_ids",
        AsyncMock(side_effect=AutoReconnect("secret database details")),
    )
    response = await client.get(path, params={"hide_visited": "true"}, headers=ana)
    assert response.status_code == 503
    assert "secret" not in response.text


def test_openapi_documents_hide_visited_as_optional():
    from app.main import app

    paths = app.openapi()["paths"]
    for path in ["/api/search", "/api/search/discover"]:
        parameters = {item["name"]: item for item in paths[path]["get"]["parameters"]}
        assert parameters["hide_visited"]["required"] is False
        assert parameters["hide_visited"]["schema"]["default"] is False


@pytest.mark.integration
async def test_exclusion_works_on_a_real_mongodb(real_db):
    await initialize_database(real_db)
    await real_db.places.insert_many(
        [place("museu"), place("teatro")], bypass_document_validation=True
    )
    repository = PlaceRepository(real_db)

    found = await repository.find_matching([], exclude_ids=["museu"])
    assert [doc["_id"] for doc in found] == ["teatro"]
    # Exclusion together with a radius search ($nearSphere, not in mongomock).
    near = await repository.find_matching(
        [], near=(-23.55, -46.63, 1.0), exclude_ids=["teatro"]
    )
    assert [doc["_id"] for doc in near] == ["museu"]
    everything = await repository.find_all(exclude_ids=[])
    assert sorted(doc["_id"] for doc in everything) == ["museu", "teatro"]
