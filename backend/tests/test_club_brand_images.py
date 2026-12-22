"""The images of a club's brand: `POST`/`DELETE /media/clubs/{id}/brand/{kind}`.

Real images made with Pillow, the real API and database; only R2 is faked (`r2`).
"""
import io
import os
import re
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from PIL import Image

from app.services import club_logo, storage
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db

factory = module_factory("brandimg")

MEDIA = "https://media.test"


def _url(club: dict, kind: str) -> str:
    return f"/api/v1/media/clubs/{club['id']}/brand/{kind}"


def _image(width: int, height: int, fmt: str = "PNG", noisy_rows: int = 0) -> bytes:
    """A real image. Each noisy row is incompressible (about 3 bytes per pixel), which is how
    a test gets the weight it needs."""
    image = Image.new("RGB", (width, height), (47, 125, 225))
    if noisy_rows:
        noise = os.urandom(width * noisy_rows * 3)
        image.paste(Image.frombytes("RGB", (width, noisy_rows), noise), (0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


async def _upload(client, club, kind, user, data, content_type="image/png"):
    return await client.post(_url(club, kind), files={"file": ("image", data, content_type)},
                             headers=user["headers"])


async def _club(factory, label: str) -> tuple[dict, dict]:
    """A fresh club with its director."""
    club = await factory.org(label, "club")
    return club, await factory.user(f"{label}-dir", "CLUB_DIRECTOR", club["id"])


async def _row(club: dict):
    return await fetch_one("SELECT * FROM club_brands WHERE club_id = :id",
                           id=uuid.UUID(club["id"]))


async def _audit(club: dict) -> list:
    return await fetch_all(
        "SELECT action, entity_type, user_email, metadata_json FROM audit_log"
        " WHERE entity_id = :id AND action LIKE 'CLUB_BRAND_IMAGE_%' ORDER BY created_at",
        id=club["id"],
    )


@pytest_asyncio.fixture
async def deleted(monkeypatch) -> list:
    """The keys the API asks the bucket to delete."""
    keys = []

    async def record(key: str) -> None:
        keys.append(key)

    monkeypatch.setattr(storage, "delete_quietly", record)
    return keys


@requires_db
async def test_upload_points_the_brand_at_it(client, factory, r2):
    club, director = await _club(factory, "point")
    assert await _row(club) is None
    png = _image(512, 512)

    response = await _upload(client, club, "icon", director, png)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["club_id"] == club["id"] and body["slug"]
    assert re.fullmatch(rf"{MEDIA}/clubs/{club['id']}/brand-icon-[0-9a-f]{{16}}\.png", body["icon_url"])
    [stored] = r2.objects
    assert f"{MEDIA}/{stored['Key']}" == body["icon_url"]
    assert stored["Body"] == png and stored["ContentType"] == "image/png"
    row = await _row(club)
    assert row["icon_url"] == body["icon_url"] and str(row["updated_by"]) == director["id"]
    [entry] = await _audit(club)
    assert entry["action"] == "CLUB_BRAND_IMAGE_UPDATE" and entry["entity_type"] == "ORGANIZATION"
    assert entry["user_email"] == director["email"]
    assert entry["metadata_json"] == {"kind": "icon", "key": stored["Key"]}


@requires_db
@pytest.mark.parametrize("kind, column, size", [
    ("icon", "icon_url", (1024, 1024)),
    ("wordmark", "wordmark_url", (1600, 600)),
    ("cover", "cover_url", (2400, 2400)),
    ("share", "share_image_url", (1600, 1600)),
])
async def test_each_kind_takes_its_largest_size(client, factory, r2, kind, column, size):
    club, director = await _club(factory, f"max-{kind}")
    for fmt, content_type, extension in (
        ("PNG", "image/png", "png"), ("JPEG", "image/jpeg", "jpg"), ("WEBP", "image/webp", "webp"),
    ):
        response = await _upload(client, club, kind, director, _image(*size, fmt), content_type)
        assert response.status_code == 201, response.text
        assert re.fullmatch(rf"{MEDIA}/clubs/{club['id']}/brand-{kind}-[0-9a-f]{{16}}\.{extension}",
                            response.json()[column])


@requires_db
@pytest.mark.parametrize("kind, size", [
    ("icon", (1025, 1025)),
    ("wordmark", (1601, 100)),
    ("wordmark", (100, 601)),
    ("cover", (2401, 100)),
    ("cover", (100, 2401)),
    ("share", (1601, 100)),
    ("share", (100, 1601)),
])
async def test_each_kind_has_a_largest_size(client, factory, r2, kind, size):
    club, director = await _club(factory, f"big-{kind}-{size[0]}x{size[1]}")
    response = await _upload(client, club, kind, director, _image(*size))
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "club_brand_image_too_big"}
    assert r2.objects == [] and await _row(club) is None


@requires_db
@pytest.mark.parametrize("kind, limit_kb, under, over", [
    ("icon", 500, (512, 512, 270), (600, 600, 600)),
    ("wordmark", 300, (330, 300, 300), (400, 260, 260)),
    ("cover", 900, (550, 500, 500), (600, 600, 600)),
    ("share", 600, (450, 420, 420), (500, 500, 500)),
])
async def test_each_kind_has_a_largest_weight(client, factory, r2, kind, limit_kb, under, over):
    club, director = await _club(factory, f"weight-{kind}")
    heavy = _image(over[0], over[1], noisy_rows=over[2])
    assert len(heavy) > limit_kb * 1024
    refused = await _upload(client, club, kind, director, heavy)
    assert refused.status_code == 413, refused.text
    assert refused.json() == {"detail": "club_brand_image_too_large"}
    assert r2.objects == []

    fits = _image(under[0], under[1], noisy_rows=under[2])
    assert (limit_kb - 150) * 1024 < len(fits) <= limit_kb * 1024
    accepted = await _upload(client, club, kind, director, fits)
    assert accepted.status_code == 201, accepted.text


@requires_db
async def test_the_icon_is_square_and_not_small(client, factory, r2):
    club, director = await _club(factory, "square")
    for size, code in (((600, 400), "club_brand_image_not_square"),
                       ((256, 256), "club_brand_image_too_small"),
                       ((511, 511), "club_brand_image_too_small")):
        response = await _upload(client, club, "icon", director, _image(*size))
        assert response.status_code == 422, response.text
        assert response.json() == {"detail": code}, size
    assert r2.objects == [] and await _row(club) is None
    # The other kinds are free of both rules.
    assert (await _upload(client, club, "wordmark", director, _image(600, 100))).status_code == 201


@requires_db
async def test_only_real_raster_images(client, factory, r2):
    club, director = await _club(factory, "types")
    refused = (
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml", "club_brand_image_images_only"),
        (_image(600, 600, "GIF"), "image/gif", "club_brand_image_images_only"),
        (_image(600, 600), "image/jpeg", "club_brand_image_images_only"),
        (b"", "image/png", "club_brand_image_images_only"),
        (b"\x89PNG\r\n\x1a\nnot-an-image", "image/png", "club_brand_image_unreadable"),
    )
    for data, content_type, code in refused:
        response = await _upload(client, club, "cover", director, data, content_type)
        assert response.status_code == 415, response.text
        assert response.json() == {"detail": code}, content_type
    assert r2.objects == [] and await _row(club) is None


@requires_db
async def test_unknown_kind(client, factory, r2):
    club, director = await _club(factory, "banner")
    posted = await _upload(client, club, "banner", director, _image(600, 600))
    removed = await client.delete(_url(club, "banner"), headers=director["headers"])
    for response in (posted, removed):
        assert response.status_code == 404
        assert response.json() == {"detail": "club_brand_image_unknown_kind"}
    assert r2.objects == [] and await _row(club) is None


@requires_db
async def test_rights_and_storage(client, factory, r2, monkeypatch):
    club, director = await _club(factory, "rights")
    secretary = await factory.user("rights-sec", "CLUB_SECRETARY", club["id"])
    png = _image(600, 600)
    refused = (
        await _upload(client, club, "icon", secretary, png),
        await client.delete(_url(club, "icon"), headers=secretary["headers"]),
    )
    for response in refused:
        assert response.status_code == 403 and response.json() == {"detail": "club_logo_forbidden"}
    assert (await client.post(_url(club, "icon"), files={"file": ("i", png, "image/png")})).status_code == 401
    assert r2.objects == [] and await _row(club) is None

    monkeypatch.setattr(storage.settings, "R2_ACCOUNT_ID", "")
    missing = await _upload(client, club, "icon", director, png)
    assert missing.status_code == 503 and missing.json() == {"detail": "Almacenamiento no configurado"}
    assert await _row(club) is None


@requires_db
async def test_replace_and_delete(client, factory, r2, deleted):
    club, director = await _club(factory, "replace")
    first = await _upload(client, club, "cover", director, _image(800, 300))
    assert first.status_code == 201, first.text
    first_key = r2.objects[-1]["Key"]
    assert deleted == []

    # The same image again is the same object: nothing to delete.
    assert (await _upload(client, club, "cover", director, _image(800, 300))).status_code == 201
    assert deleted == []

    second = await _upload(client, club, "cover", director, _image(900, 300))
    assert second.status_code == 201, second.text
    second_key = r2.objects[-1]["Key"]
    assert second_key != first_key and deleted == [first_key]

    removed = await client.delete(_url(club, "cover"), headers=director["headers"])
    assert removed.status_code == 200, removed.text
    assert removed.json()["cover_url"] is None and removed.json()["club_id"] == club["id"]
    assert deleted == [first_key, second_key]
    assert (await _row(club))["cover_url"] is None
    entries = await _audit(club)
    assert entries[-1]["action"] == "CLUB_BRAND_IMAGE_DELETE"
    assert entries[-1]["metadata_json"] == {"kind": "cover", "key": second_key}

    again = await client.delete(_url(club, "cover"), headers=director["headers"])
    assert again.status_code == 200 and again.json()["cover_url"] is None
    assert len(await _audit(club)) == len(entries) and deleted == [first_key, second_key]


@requires_db
async def test_delete_on_a_club_without_brand_creates_nothing(client, factory, r2, deleted):
    club, director = await _club(factory, "nobrand")
    response = await client.delete(_url(club, "share"), headers=director["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["share_image_url"] is None
    assert await _row(club) is None and await _audit(club) == [] and deleted == []


def test_logo_rules_unchanged():
    assert club_logo.validate(_image(512, 512), "image/png") == ".png"
    heavy = _image(330, 320, noisy_rows=320)
    assert len(heavy) > 300 * 1024
    for data, status_code, code in (
        (_image(513, 513), 422, "too_big"),
        (_image(513, 10), 422, "too_big"),
        (_image(10, 513), 422, "too_big"),
        (heavy, 413, "too_large"),
    ):
        for codes in ("club_logo", "event_logo"):
            with pytest.raises(HTTPException) as error:
                club_logo.validate(data, "image/png", codes=codes)
            assert error.value.status_code == status_code
            assert error.value.detail == f"{codes}_{code}"
