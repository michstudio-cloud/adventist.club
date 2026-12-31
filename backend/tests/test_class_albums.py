"""Carpeta de la clase — the classes among the folders of the portfolio (D3)."""
import uuid

from sqlalchemy import event

from app.db import SessionLocal, engine
from app.models import User
from app.services import evidence_albums
from tests.conftest import module_factory, requires_db
from tests.folder_helpers import ENROLLMENTS, class_world, enroll_class
from tests.test_club_classes import _program
from tests.test_evidence_albums import ALBUMS, r2  # noqa: F401 (r2: fixture)
from tests.test_portfolio import _add_evidence, _enroll, _honor

pytestmark = requires_db
factory = module_factory("classalbums")

OLD_KEYS = {"enrollment_id", "honor", "status", "requirements_total", "requirements_done",
            "evidence_count", "latest", "certificate", "updated_at"}


async def _folders(client, viewer, **params):
    return await client.get(ALBUMS, params={"include": "classes", **params}, headers=viewer["headers"])


async def test_the_default_answer_is_the_one_of_today(client, factory, r2):  # noqa: F811
    w = await class_world(factory, "default")
    honor = await _enroll(client, w["a1"], await _honor(factory, "nudos"))
    await enroll_class(client, w["a1"], w["program"])
    [album] = (await client.get(ALBUMS, headers=w["a1"]["headers"])).json()
    assert album["enrollment_id"] == honor["id"] and set(album) == OLD_KEYS


async def test_classes_join_the_folders(client, factory, r2):  # noqa: F811
    w = await class_world(factory, "joined")
    honor = await _enroll(client, w["a1"], await _honor(factory, "fogatas"))
    card = await enroll_class(client, w["a1"], w["program"])
    photo = await _add_evidence(client, r2, w["a1"], card["id"], 1)
    response = await _folders(client, w["a1"])
    assert response.headers["cache-control"] == "no-store"
    # newest activity first, as without the classes
    assert [f["enrollment_id"] for f in response.json()] == [card["id"], honor["id"]]
    folders = {f["enrollment_id"]: f for f in response.json()}
    assert all(set(f) == OLD_KEYS | {"kind", "program"} for f in folders.values())
    mine, other = folders[card["id"]], folders[honor["id"]]
    assert (mine["kind"], mine["honor"]) == ("class", None)
    assert mine["program"] == {"id": w["program"]["id"], "slug": w["program"]["slug"],
                               "name": w["program"]["name"], "ministry": "adventurers", "image_url": None}
    assert (mine["requirements_total"], mine["requirements_done"], mine["evidence_count"]) == (4, 0, 1)
    assert [p["id"] for p in mine["latest"]] == [photo["id"]]
    assert (other["kind"], other["program"]) == ("honor", None) and other["honor"]["id"]


async def test_only_honors_are_folders_too(client, factory, r2):  # noqa: F811
    """Every item fits both models of the union: the answer still says its `kind`."""
    w = await class_world(factory, "honors")
    await _enroll(client, w["a2"], await _honor(factory, "estrellas"))
    [folder] = (await _folders(client, w["a2"])).json()
    assert set(folder) == OLD_KEYS | {"kind", "program"}
    assert (folder["kind"], folder["program"]) == ("honor", None)


async def test_include_accepts_only_classes(client, factory):
    w = await class_world(factory, "include")
    assert (await _folders(client, w["a1"], include="todo")).status_code == 422
    empty = await _folders(client, w["a1"])
    assert (empty.status_code, empty.json()) == (200, [])


async def test_who_sees_the_class_folders_of_another(client, factory):
    w = await class_world(factory, "another")
    card = await enroll_class(client, w["a1"], w["program"])
    for key in ("guardian", "ins_a", "dir_a"):
        seen = await _folders(client, w[key], user_id=w["a1"]["id"])
        assert seen.status_code == 200, key
        assert [(f["enrollment_id"], f["kind"]) for f in seen.json()] == [(card["id"], "class")], key
    for key in ("cou_a", "cou_p", "sec_a", "a2"):
        assert (await _folders(client, w[key], user_id=w["a1"]["id"])).status_code == 404, key


async def test_a_withdrawn_class_is_not_a_folder(client, factory):
    w = await class_world(factory, "withdrawn")
    card = await enroll_class(client, w["a1"], w["program"])
    gone = await client.delete(f"{ENROLLMENTS}/{card['id']}", headers=w["a1"]["headers"])
    assert gone.status_code == 204
    assert (await _folders(client, w["a1"])).json() == []


async def test_the_folders_cost_the_same_queries(client, factory):
    w = await class_world(factory, "cost")

    async def statements(folders: int) -> int:
        seen = []

        def count(conn, cursor, statement, *args):
            seen.append(statement)

        async with SessionLocal() as db:
            user = await db.get(User, uuid.UUID(w["a1"]["id"]))
            event.listen(engine.sync_engine, "before_cursor_execute", count)
            try:
                found = await evidence_albums.albums_of(db, user, None, classes=True)
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", count)
        assert [f.kind for f in found] == ["class"] * folders
        return len(seen)

    await enroll_class(client, w["a1"], w["program"])
    one = await statements(1)
    for label in ("dos", "tres"):
        await enroll_class(client, w["a1"], await _program(factory, label, ministry="adventurers"))
    assert await statements(3) == one
