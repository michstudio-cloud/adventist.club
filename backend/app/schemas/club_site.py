"""Marca blanca por club (035_club_sites.sql): a club's brand and its domains.

In `ClubBrandPatch` a field that is not sent is left alone (`model_fields_set`) and one sent as
`null` (or blank) is cleared; the ones with a default go back to it. The image URLs are not
here on purpose: only the upload writes them.
"""
from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.event import _hex_color
from app.schemas.ministry import MinistryRef

FONTS: tuple[str, ...] = ("geist", "inter", "manrope", "montserrat", "nunito", "poppins", "lora")
SCHEMES = ("auto", "light", "dark")


class ClubBrandOut(BaseModel):
    club_id: uuid.UUID
    slug: str
    display_name: str | None
    short_name: str | None
    color: str | None
    accent: str | None
    font: str
    scheme: str
    logo_url: str | None
    wordmark_url: str | None
    icon_url: str | None
    cover_url: str | None
    share_image_url: str | None
    cover_alt: str | None
    tagline: str | None
    contact_email: str | None
    published: bool
    updated_at: datetime


class ClubBrandPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # No length or pattern here: `club_brand.clean_slug` answers with a code.
    slug: str | None = None
    display_name: str | None = Field(default=None, max_length=80)
    short_name: str | None = Field(default=None, max_length=12)
    color: str | None = None
    accent: str | None = None
    font: str | None = None
    scheme: str | None = None
    cover_alt: str | None = Field(default=None, max_length=160)
    tagline: str | None = Field(default=None, max_length=160)
    contact_email: EmailStr | None = None
    published: bool | None = None

    @field_validator("display_name", "short_name", "font", "scheme", "cover_alt", "tagline",
                     "contact_email", mode="before")
    @classmethod
    def _clean_text(cls, value):
        if not isinstance(value, str):
            return value  # None, or a wrong type for pydantic to refuse
        value = value.strip()
        if any(unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") for char in value):
            raise ValueError("no se admiten caracteres de control")
        return value or None

    @field_validator("color", "accent", mode="before")
    @classmethod
    def _colour(cls, value):
        return _hex_color(value) if isinstance(value, str) else value

    @field_validator("font")
    @classmethod
    def _known_font(cls, value: str | None) -> str | None:
        if value is not None and value not in FONTS:
            raise ValueError(f"fuente desconocida; usa una de: {', '.join(FONTS)}")
        return value

    @field_validator("scheme")
    @classmethod
    def _known_scheme(cls, value: str | None) -> str | None:
        if value is not None and value not in SCHEMES:
            raise ValueError(f"aspecto desconocido; usa uno de: {', '.join(SCHEMES)}")
        return value


class ClubSiteRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    club_id: uuid.UUID
    host: str
    kind: str
    surface: str
    status: str
    is_primary: bool
    created_at: datetime
    activated_at: datetime | None
    disabled_at: datetime | None


class ClubSiteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # No length or pattern here: `club_sites.clean_host` answers with a code.
    host: str
    kind: Literal["custom", "platform"] = "custom"
    # A plain `str` too: the service answers `club_site_surface_invalid`.
    surface: str = "door"


class ClubSitePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "disabled"] | None = None
    # Only `true`: the flag leaves a site when another one takes it, or with its status.
    is_primary: Literal[True] | None = None


# ----------------------------------------------------------------------------
# The public answer of `GET /sites/resolve`: the brand, what its sign-up form needs (the club's
# ministries and whether it takes requests) and nothing else of the club. The web app depends
# on exactly these keys.
# ----------------------------------------------------------------------------
class SiteClubOut(BaseModel):
    id: uuid.UUID
    name: str


class SiteBrandOut(BaseModel):
    name: str
    short_name: str
    color: str | None  # null only in a preview
    accent: str | None
    font: str
    scheme: str
    logo_url: str | None
    wordmark_url: str | None
    icon_url: str | None
    cover_url: str | None
    share_image_url: str | None
    cover_alt: str | None
    tagline: str | None
    contact_email: str | None


class SiteSurfacesOut(BaseModel):
    door: str  # the primary's host, as `host`
    admin: str | None  # null unless the club has that space active
    dash: str | None


class ClubSiteOut(BaseModel):
    club: SiteClubOut
    ministry: MinistryRef | None  # the principal one
    ministries: list[MinistryRef]  # every one of the club's, in `ministries.ORDER`
    accepts_requests: bool  # false unless the club is active and has not closed its door
    slug: str
    host: str  # the canonical one; "" in a preview of a club without an active domain
    requested_host: str
    is_canonical: bool
    preview: bool
    version: str
    brand: SiteBrandOut
    surface: Literal["door", "admin", "dash"]  # the one of `requested_host`
    surfaces: SiteSurfacesOut
    session_domain: str | None  # the primary domain while the club has an active space
