# Two spaces per club (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A club's own domain can have an `admin.` and a `dash.` address that the API knows as surfaces of that club, the public resolve tells the web app which surface a host is and which domain its session belongs to, and an approved guardian can read their child's attendance and points.

**Architecture:** A surface is one more column on `club_sites`, so each address keeps the lifecycle, audit and admin screens a domain already has. The session domain is never stored: it is computed from the club's primary site whenever the club has an active space. The guardian reads reuse `can_view_portfolio` unchanged; nobody gains access they do not have today.

**Tech Stack:** FastAPI, SQLAlchemy 2 async + asyncpg, PostgreSQL, Pydantic 2, pytest + pytest-asyncio + httpx.

**Spec:** `docs/superpowers/specs/2026-12-28-dos-espacios-club-design.md`, sections «Decisiones», «Datos», «Contrato del API» (C1–C8) and «Seguridad». «Web» belongs to another plan: do not build it.

## Global Constraints

- Code lives in `backend/`. Run commands from `backend/`. Below, `PYTEST` stands for
  `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas .venv/bin/python -m pytest`.
  In the full suite, `test_boot` already fails locally (environment file): not a finding.
- Migrations are additive and idempotent, and are applied by hand before the API is deployed.
- Thin router → service. Services only stage; **the caller commits**.
- Every write records an audit row with `record_audit` in the same transaction.
- Closed response models: every new or changed answer has a Pydantic model that lists its keys.
- Surfaces are exactly `door`, `admin`, `dash`. A space is `admin` or `dash`. Only a `custom` site can be a space.
- `session_domain` is computed from the club's primary site, never from a request header and never stored.
- A `platform` site never yields a `session_domain`.
- Nothing in this plan changes `can_view_portfolio`, `can_view_user` or any other permission function.
- A reader who may not see a person gets the same 404 `user_not_found` as for a person who does not exist.
- Error codes travel as a plain string: `{"detail": "club_site_surface_taken"}`. Existing human-sentence details stay as they are.
- A web app that ignores the new keys must keep working: no existing key of an answer changes its name or meaning, except those C5 blanks out.
- The repository is PUBLIC: no machine paths, credentials, real e-mail addresses, real domains or personal data in code, tests, docs or commit messages. Test hosts end in `.example`; test addresses come from `factory.email(...)`.
- No new dependencies.
- Commit subjects in Spanish, `git log` style: `feat(sitios): …`.
- Never run `rm -r`, `rsync --delete`, `find -delete`, `git clean -x` or any bulk delete; never build a path from a variable that may be empty; never chain a destructive command after `;`. Never read or print a `.env*` file.

## Review Focus

1. **Two administrators activate two `admin` addresses of one club at the same moment.** One wins; the other gets 409 `club_site_surface_taken`, never a 500. → Task 2, `test_two_activations_of_one_surface`.
2. **The primary is disabled, replaced or deleted while a space is active.** 409 `club_site_primary_in_use` and nothing changes; and when a primary does go, a space is never promoted in its place. → Task 2, `test_the_primary_stays_while_spaces_are_active`, `test_a_space_is_never_the_heir`.
3. **A club with only its door.** `session_domain` is null, `surfaces.admin` and `surfaces.dash` are null, and every key the web reads today is unchanged. → Task 3, `test_a_club_without_spaces_answers_as_before`.
4. **Someone declares themself guardian of a child and is not yet approved.** They learn nothing of the child from `my-children`, attendance or XP. → Task 5, `test_an_unapproved_link_shows_nothing_of_the_child`; Task 6, `test_only_who_may_see_the_portfolio`.
5. **The child turns 18, or the reader asks about a club the child was never in.** The first is a 404 like any stranger's; the second is an empty history, not an error. → Task 6, `test_an_adult_child_is_closed`, `test_another_club_is_an_empty_history`.

## File Structure

| File | Responsibility |
| --- | --- |
| `backend/migrations/039_club_site_surface.sql` (new) | The `surface` column, its checks and its unique index |
| `backend/app/models.py` | `ClubSite.surface` |
| `backend/app/services/club_sites.py` | Surface rules on create, activate, make primary, remove |
| `backend/app/services/site_context.py` | What a host resolves to: surface, spaces, session domain |
| `backend/app/schemas/club_site.py` | `ClubSiteRow.surface`, `ClubSiteCreate.surface`, `SiteSurfacesOut`, new keys of `ClubSiteOut` |
| `backend/app/services/club_brand.py`, `app/routers/sites.py` | Who may change `slug` and `published` |
| `backend/app/routers/users.py`, `app/schemas/user.py` | `my-children`; the two per-person reads |
| `backend/app/services/attendance.py`, `app/schemas/secretaria.py` | One person's attendance history |

---

### Task 1: Migration 039 and the model

**Files:**
- Create: `backend/migrations/039_club_site_surface.sql`
- Modify: `backend/app/models.py` (`ClubSite`)
- Test: `backend/tests/test_club_site_surface_schema.py`

**Interfaces:**
- Produces: `ClubSite.surface: str` (server default `door`); constraints `club_sites_surface_ck`, `club_sites_surface_kind_ck`, `club_sites_primary_door_ck`; unique index `club_sites_surface_key`.

- [ ] **Step 1: Write the failing tests** (style and helpers of `tests/test_club_sites_schema.py`; `module_factory("sitesurface")`)

  - `test_the_migration_is_idempotent`: every statement of the file runs twice without error.
  - `test_existing_rows_are_doors`: a row inserted without `surface` reads `door`.
  - `test_the_surface_is_a_closed_list`: `surface = 'panel'` violates `club_sites_surface_ck`; `door`, `admin`, `dash` pass.
  - `test_only_a_custom_site_is_a_space`: `kind = 'platform'` with `surface = 'admin'` violates `club_sites_surface_kind_ck`.
  - `test_the_primary_is_a_door`: `is_primary` with `surface = 'dash'` violates `club_sites_primary_door_ck`.
  - `test_one_active_space_of_each_kind`: a second ACTIVE `admin` row of the same club violates `club_sites_surface_key`; a second `pending` one does not; two active doors do not; another club's active `admin` does not.

- [ ] **Step 2: Run them.** `PYTEST tests/test_club_site_surface_schema.py -q` → FAIL (column missing).

- [ ] **Step 3: Write the migration.** Spanish header «QUÉ CAMBIA / APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 038 / Vuelta atrás», like `038_membership_ministry.sql`. The checks go in `DO $$ … IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = …) …` blocks exactly as `035_club_sites.sql` writes its own. Statements:

```sql
ALTER TABLE club_sites ADD COLUMN IF NOT EXISTS surface varchar(10) NOT NULL DEFAULT 'door';
-- club_sites_surface_ck:       CHECK (surface IN ('door', 'admin', 'dash'))
-- club_sites_surface_kind_ck:  CHECK (surface = 'door' OR kind = 'custom')
-- club_sites_primary_door_ck:  CHECK (NOT is_primary OR surface = 'door')
CREATE UNIQUE INDEX IF NOT EXISTS club_sites_surface_key
  ON club_sites (club_id, surface) WHERE surface <> 'door' AND status = 'active';
COMMENT ON COLUMN club_sites.surface IS 'door: el sitio del club; admin y dash: sus dos espacios (039)';
```

- [ ] **Step 4: Add `surface: Mapped[str] = mapped_column(String(10), server_default="door")` to `ClubSite`.**

- [ ] **Step 5: Apply the migration to the test database and run.** `scripts/db_bootstrap.sh postgresql://test@127.0.0.1:55432/pruebas`, then `PYTEST tests/test_club_site_surface_schema.py tests/test_club_sites_schema.py -q` → PASS.

- [ ] **Step 6: Commit.** `feat(sitios): migración 039, la superficie de cada dominio`

---

### Task 2: Surface rules of a club's domains

**Files:**
- Modify: `backend/app/services/club_sites.py`, `backend/app/schemas/club_site.py` (`ClubSiteRow`, `ClubSiteCreate`), `backend/app/routers/sites.py` (`add_club_site`, docstrings)
- Test: `backend/tests/test_club_site_surfaces.py`; extend `SITE_FIELDS` in `tests/test_club_sites.py`

**Interfaces:**
- Consumes: `ClubSite.surface` (Task 1).
- Produces, in `club_sites`:
  - `SURFACES = ("door", "admin", "dash")`, `SPACES = ("admin", "dash")`
  - `SURFACE_INVALID = "club_site_surface_invalid"`, `SURFACE_HOST = "club_site_surface_host"`, `SURFACE_TAKEN = "club_site_surface_taken"`, `PRIMARY_IN_USE = "club_site_primary_in_use"`
  - `create(db, club, host, kind, actor, request, surface: str = "door") -> ClubSite`
  - `is_space_host(host: str, primary_host: str) -> bool` — true when `host` is exactly one label followed by `.` and `primary_host`
  - `async active_spaces(db, club_id) -> dict[str, ClubSite]` — the active `admin`/`dash` rows by surface
- `ClubSiteRow.surface: str`; `ClubSiteCreate.surface: str = "door"` (a plain `str`, like `host`: the service answers with the code).

The surface of a site is set when it is created and never changes: `PATCH /club-sites/{id}` takes no `surface`.

- [ ] **Step 1: Write the failing tests** (fixtures and helpers of `tests/test_club_sites.py`: `_club`, `_sites`, `_site`, `_host`). A helper `_door(client, …)` creates and activates the club's primary `custom` door `"{prefix}-{label}.example"`; a space host is `f"admin.{door_host}"`.

  - `test_a_space_is_created_pending`: POST `{host: "admin.<door>", surface: "admin"}` → 201, `surface == "admin"`, `status == "pending"`, `is_primary` false. The list answers `surface` on every row and the door reads `door`.
  - `test_unknown_or_platform_surface`: `surface: "panel"` → 422 `club_site_surface_invalid`; `surface: "admin", kind: "platform"` → 422 `club_site_surface_invalid`.
  - `test_a_space_hangs_from_the_primary`: each → 422 `club_site_surface_host`: a club without an active primary; `admin.other.example`; `a.admin.<door>` (two labels); `<door>` itself.
  - `test_activating_a_space`: PATCH `status: active` → `is_primary` stays false; the door stays primary.
  - `test_one_active_space_of_each_kind`: with `admin.<door>` active, activating a second `admin` row `panel.<door>` → 409 `club_site_surface_taken`; creating it `pending` was a 201.
  - `test_two_activations_of_one_surface`: two pending `admin` rows activated with `asyncio.gather` (pattern of `test_concurrent_writes_keep_the_rules`) → statuses are `{200, 409}` and the 409 detail is `club_site_surface_taken`.
  - `test_a_space_is_never_primary`: PATCH `is_primary: true` on an active space → 422 `club_site_surface_invalid`.
  - `test_the_primary_stays_while_spaces_are_active`: with an active space, each → 409 `club_site_primary_in_use` and the rows are unchanged: disable the primary; DELETE the primary; make a second active door primary. After the space is disabled, all three succeed.
  - `test_a_space_is_never_the_heir`: the API never lets a primary go while a space is active, so this one is at the service level. Insert directly an active space row that is OLDER than an active second door, with no primary; call `club_sites._replace_primary` → the door becomes primary, the space does not.
  - `test_the_limit_counts_doors`: five doors and two spaces can coexist (`MAX_SITES` doors → the sixth door is 409 `club_site_limit`; a space after five doors is 201).
  - `test_the_audit_names_the_surface`: the `CLUB_SITE_CREATE` row's metadata has `{"host": …, "surface": "admin"}`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_club_site_surfaces.py -q` → FAIL.

- [ ] **Step 3: Implement in `club_sites.py`.**
  - `create`: reject an unknown surface or a space with `kind != "custom"` (422 `SURFACE_INVALID`) before anything else; for a space, lock the club, read `primary_site` and require `is_space_host(host, primary.host)` (422 `SURFACE_HOST`); count only doors against `MAX_SITES`, and only when creating a door.
  - `set_status`: activating a space re-checks `is_space_host` against the current primary (422 `SURFACE_HOST`) and never sets `is_primary`; disabling the primary with `active_spaces` non-empty → 409 `PRIMARY_IN_USE`.
  - `make_primary`: a space → 422 `SURFACE_INVALID`; replacing the current primary with `active_spaces` non-empty → 409 `PRIMARY_IN_USE`.
  - `remove`: the primary with `active_spaces` non-empty → 409 `PRIMARY_IN_USE`.
  - `_replace_primary`: only doors can inherit.
  - `_CONFLICTS["club_sites_surface_key"] = SURFACE_TAKEN`.
  - `_audit`: metadata `{"host": site.host, "surface": site.surface}`.

- [ ] **Step 4: Schemas and router.** `ClubSiteRow.surface`, `ClubSiteCreate.surface`; `add_club_site` passes it on; the docstrings of the three endpoints list the new codes.

- [ ] **Step 5: Run.** `PYTEST tests/test_club_site_surfaces.py tests/test_club_sites.py -q` → PASS.

- [ ] **Step 6: Commit.** `feat(sitios): admin y dash como superficies de un dominio propio`

---

### Task 3: What a host resolves to

**Files:**
- Modify: `backend/app/services/site_context.py`, `backend/app/schemas/club_site.py`, `backend/app/routers/sites.py` (docstring only)
- Test: extend `backend/tests/test_site_resolve.py`; one case in `backend/tests/test_site_emails.py`

**Interfaces:**
- Consumes: `club_sites.active_spaces`, `club_sites.SPACES` (Task 2).
- Produces:
  - `ResolvedSite` gains `surface: str`, `spaces: dict[str, str]` (surface → host, active only) and `session_domain: str | None`.
  - `class SiteSurfacesOut(BaseModel)`: `door: str`, `admin: str | None`, `dash: str | None`.
  - `ClubSiteOut` gains `surface: Literal["door", "admin", "dash"]`, `surfaces: SiteSurfacesOut`, `session_domain: str | None`.

Rules (spec C1, C3):
- `session_domain` = the primary site's host when the primary is `custom` and the club has at least one active space; otherwise `None`.
- `is_canonical` = preview, or `requested_host == canonical_host`, or the requested row is an active space.
- `host` and `surfaces.door` are the primary's host. In a preview by `slug`: `surface = "door"`, `surfaces = {door: host, admin: None, dash: None}`, `session_domain = None`, whatever rows the club has.
- `version` already hashes the whole answer: the new keys change it with no extra code.

- [ ] **Step 1: Write the failing tests** in `tests/test_site_resolve.py`, with its own helpers.

  - `test_a_club_without_spaces_answers_as_before`: `surface == "door"`, `surfaces == {"door": <host>, "admin": None, "dash": None}`, `session_domain is None`; the set of keys is the old set plus exactly these three; a secondary door still answers `is_canonical: false`.
  - `test_a_space_resolves_to_its_club`: `?host=admin.<door>` → 200, same `club.id`, `surface == "admin"`, `host == <door>`, `requested_host == "admin.<door>"`, `is_canonical is True`, `session_domain == <door>`, `surfaces == {"door": <door>, "admin": "admin.<door>", "dash": None}`.
  - `test_the_door_learns_its_spaces`: `?host=<door>` after activating both → both hosts in `surfaces`, `session_domain == <door>`, and `version` differs from the one before activation.
  - `test_a_pending_or_disabled_space_does_not_resolve`: 404 `site_not_found`; and the door's `surfaces` shows it as `None`.
  - `test_no_session_domain_once_the_spaces_are_off`: disable both → the door answers `session_domain: None`.
  - `test_a_preview_has_no_spaces`: `?slug=` with the proxy secret → `surface == "door"`, `session_domain is None`, `surfaces.admin is None`.
  - In `tests/test_site_emails.py`, `test_a_mail_from_a_space_leads_to_the_door`: a request whose trusted `X-Site-Host` is `admin.<door>` gets the club's brand with `origin == "https://<door>"`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_site_resolve.py tests/test_site_emails.py -q` → the new ones FAIL.

- [ ] **Step 3: Implement.** `resolve_host` fills the three new fields of `ResolvedSite` (one extra query: `active_spaces`); `resolve_slug` fills the preview values; `as_site_out` copies them and applies the `is_canonical` rule.

- [ ] **Step 4: Run.** Same command → PASS. Then `PYTEST tests/test_email_brand.py tests/test_club_brand.py -q` → PASS (nothing else reads `ResolvedSite` positionally; if something does, give the new fields defaults).

- [ ] **Step 5: Commit.** `feat(sitios): la resolución dice la superficie y el dominio de la sesión`

---

### Task 4: `slug` and `published` are not the director's

**Files:**
- Modify: `backend/app/services/club_brand.py` (`apply_patch`), `backend/app/routers/sites.py` (docstring of `update_club_brand`)
- Test: extend `backend/tests/test_club_brand.py`

**Interfaces:**
- Produces: `club_brand.FIELD_FORBIDDEN = "club_brand_field_forbidden"`; `club_brand.RESERVED_FIELDS = ("slug", "published")`.

Rule (spec C4): a patch that carries `slug` or `published` from an actor who is neither MASTER_GC (`rbac.is_master`) nor a structure administrator (`placement.is_structure_admin`) → 403 `club_brand_field_forbidden`, and no field of that patch is applied. Sending the key with its current value is refused too: the check is on the keys sent, not on a difference.

- [ ] **Step 1: Write the failing tests.**
  - `test_the_director_does_not_publish_or_rename`: a CLUB_DIRECTOR of the club PATCHes `{"published": false, "color": "#112233"}` → 403 `club_brand_field_forbidden`; the brand's `color` and `published` are unchanged and no audit row was written. Same for `{"slug": "otro-nombre"}`.
  - `test_the_director_still_edits_the_rest`: `{"color": …, "tagline": …, "font": …}` → 200.
  - `test_the_platform_still_can`: MASTER_GC patches `published` and `slug` → 200.

- [ ] **Step 2: Run.** `PYTEST tests/test_club_brand.py -q` → the first FAILS.

- [ ] **Step 3: Implement** the check at the top of `apply_patch`, over `payload.model_fields_set`.

- [ ] **Step 4: Run.** → PASS.

- [ ] **Step 5: Commit.** `fix(marca): el director no despublica ni renombra su sitio`

---

### Task 5: `my-children` for the family view

**Files:**
- Modify: `backend/app/routers/users.py` (`my_children`), `backend/app/schemas/user.py` (`ChildGuardianship`)
- Test: `backend/tests/test_my_children.py` (new; reuse the fixtures of the existing guardianship tests — find them with `grep -l "my-children" tests/`)

**Interfaces:**
- Consumes: `membership_service.active_membership`, `open_memberships`, `membership_out` (it already builds `unit`, `counselor`, `ministry` for `GET /memberships/me`).
- Produces: `ChildGuardianship` with `child_name: str | None` and three new keys `unit: UnitRef | None`, `counselor: PersonRef | None`, `ministry: MinistryRef | None` (use the same models `MembershipOut` uses for those keys, whatever their names are).

Rules (spec C5):
- A link whose `consent_status` is not `APPROVED` answers every key of the model with no data of the minor: `child_name`, `handle`, `child_age`, `club`, `membership_status`, `membership_id`, `unit`, `counselor`, `ministry` are null, `guardian_allows_avatar` is false, `pending_consents` is empty. `id`, `guardian_id`, `child_id`, `relationship`, `consent_status`, `consent_granted_at`, `created_at` stay.
- For an `APPROVED` link, the membership the answer describes is the child's first of: ACTIVE, PENDING_APPROVAL, PENDING_CONSENT. `club`, `membership_status`, `unit`, `counselor`, `ministry` come from it. `membership_id` stays what it is today: the ACTIVE one's id, or null.

- [ ] **Step 1: Write the failing tests.**
  - `test_an_unapproved_link_shows_nothing_of_the_child`: an adult POSTs a guardianship over a minor of another family; `my-children` returns one row with the keys above null/empty and the right `consent_status`.
  - `test_an_approved_child_shows_unit_counselor_and_ministry`: active member in a unit with a counselor and a ministry → the three keys filled, `membership_status == "ACTIVE"`.
  - `test_a_child_waiting_for_the_club_is_listed_with_its_club`: membership PENDING_APPROVAL → `club.id` is that club, `membership_status == "PENDING_APPROVAL"`, `membership_id is None`.
  - `test_a_child_waiting_for_me_is_listed_with_its_club`: PENDING_CONSENT → `club` filled, the membership id is in `pending_consents`.
  - `test_the_active_membership_wins`: ACTIVE in club A and PENDING_APPROVAL in club B → `club.id == A`.
  - `test_the_keys_are_closed`: the row's key set equals the model's.

- [ ] **Step 2: Run.** `PYTEST tests/test_my_children.py -q` → FAIL.

- [ ] **Step 3: Implement.** Keep the endpoint thin: one helper `_child_row(db, guardianship, child) -> ChildGuardianship` in the router module.

- [ ] **Step 4: Run** the new file and the existing guardianship tests → PASS.

- [ ] **Step 5: Commit.** `feat(tutores): mis menores con su unidad, y nada de un vínculo sin aprobar`

---

### Task 6: One person's attendance and points

**Files:**
- Modify: `backend/app/services/attendance.py`, `backend/app/schemas/secretaria.py`, `backend/app/schemas/profile.py`, `backend/app/routers/users.py`
- Test: `backend/tests/test_person_reads.py`

**Interfaces:**
- Consumes: `rbac.can_view_portfolio(db, actor, target)`, `xp.xp_of`, `xp.conduct_of`, `xp.level_for`, `ClubAttendance`, `ClubMeeting`, `attendance.pct`, `meeting_sheet.ATTENDED`.
- Produces:
  - `USER_NOT_FOUND = "user_not_found"` in `routers/users.py`.
  - `class PersonMeeting(BaseModel)`: `meeting_id: str`, `held_on: date`, `title: str | None`, `status: AttendanceStatus`.
  - `class PersonAttendanceTotals(BaseModel)`: `present: int`, `late: int`, `absent: int`, `justified: int`.
  - `class PersonAttendance(BaseModel)`: `meetings: list[PersonMeeting]`, `totals: PersonAttendanceTotals`, `pct: float | None`.
  - `class PersonXp(BaseModel)`: `xp: ProfileXp`, `by_source: XpBySource`, `conduct: ConductBar` — the keys of `MyXp` without `awards`.
  - `async attendance.person_history(db, user_id: uuid.UUID, club_id: uuid.UUID, days: int) -> PersonAttendance`.
  - `GET /api/v1/users/{user_id}/attendance?club_id=<uuid>&days=<1..365, default 90>` → `PersonAttendance`.
  - `GET /api/v1/users/{user_id}/xp` → `PersonXp`.

Rules (spec C6–C8):
- Both: the target does not exist, or `can_view_portfolio(db, current_user, target)` is false → 404 `user_not_found`. Never 403.
- Attendance: rows of `club_attendance` of any of the person's memberships in `club_id`, joined to meetings of that club with `held_on` between today − `days` and today, newest first. `status` is the stored value. `pct` = `attendance.pct(present + late, len(meetings))`.
- A club the person was never on a list of → `{"meetings": [], "totals": all zero, "pct": null}`.
- Declare both routes before any `/{user_id}` catch-all of the router that could shadow them; check with `grep -n '@router' app/routers/users.py`.

- [ ] **Step 1: Write the failing tests** (`module_factory("personreads")`; build the meetings with the helpers of the meeting-sheet tests).
  - `test_a_guardian_reads_the_history`: three past meetings marked PRESENT, LATE, ABSENT and one JUSTIFIED → four rows newest first, totals `1/1/1/1`, `pct == 50.0`.
  - `test_the_member_reads_their_own`: same answer for the child's own session.
  - `test_only_who_may_see_the_portfolio`: each → 404 `user_not_found`: an unrelated adult; an adult with an unapproved guardianship over the child; a random uuid. The three bodies are identical.
  - `test_an_adult_child_is_closed`: the approved guardian of someone whose `birth_date` makes them 18 → 404 on both routes.
  - `test_another_club_is_an_empty_history`: `club_id` of a club the child never belonged to → 200, empty.
  - `test_the_window`: a meeting 100 days ago is out with the default and in with `days=120`; `days=0` and `days=366` → 422; a meeting dated tomorrow is never listed.
  - `test_a_guardian_reads_the_points`: `xp.total`, `by_source` and `conduct` equal what the child gets from `GET /api/v1/profiles/me/xp`; the answer has no `awards` key.

- [ ] **Step 2: Run.** `PYTEST tests/test_person_reads.py -q` → FAIL (404 route not found reads as a pass for the refusals: assert the detail string, not just the status).

- [ ] **Step 3: Implement** `person_history` (one query) and the two thin routes.

- [ ] **Step 4: Run.** → PASS.

- [ ] **Step 5: Commit.** `feat(tutores): asistencia y puntos de una persona para quien puede ver su portafolio`

---

### Task 7: State document and the whole suite

**Files:**
- Modify: `docs/ESTADO.md`

- [ ] **Step 1: Add to `docs/ESTADO.md`**, in Spanish, where the club sites are described:
  - Migration 039 and that it is applied by hand before the deploy.
  - What a surface is, the four new error codes, and that the surface of a site never changes.
  - The checklist to give a club its two spaces, in order: add `admin.<domain>` and `dash.<domain>` to the web project's hosting and to the club's DNS; create both sites with their `surface`; activate them. And to undo it: disable both.
  - The condition that goes with it: the session of a club's accounts reaches every subdomain of the club's domain, so the club must not point one of them at a third party.
  - The two new per-person reads and who may call them.
  Use `club.example` in every example; no real domain.

- [ ] **Step 2: Run the whole suite.** `PYTEST -q` → everything passes except the known `test_boot`.

- [ ] **Step 3: Commit.** `docs: superficies de un club, su alta y las lecturas del tutor`
