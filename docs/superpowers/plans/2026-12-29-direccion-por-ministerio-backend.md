# Direction by ministry (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every read and write of a club's staff is cut by one rule, the ministry of the caller's own membership, and the club's direction can invite a director for one ministry and a youth («JA») director for the whole club.

**Architecture:** One function, `reach_of(actor, club)`, turns D1 into a `Reach`: the whole club, or one ministry. It narrows in three places and nowhere else: the SQL of every list, the loader of every row asked by its id, and the per-person permission functions of `rbac.py`. Units, meetings and invitations gain a `ministry_id`. A direction is still the role CLUB_DIRECTOR; the three kinds are told apart by the ministry of the membership and, for the JA one, by a cargo.

**Tech Stack:** FastAPI, SQLAlchemy 2 async + asyncpg, PostgreSQL, Pydantic 2, pytest + pytest-asyncio + httpx.

**Spec:** `docs/superpowers/specs/2026-12-29-direccion-por-ministerio-design.md`, sections «Decisiones» (D1–D12), «Datos», «Seguridad», «Orden de publicación» and «Lo que queda al constructor». «Web» belongs to another plan: do not build it. D7 and D12 are the contract the web reads: their names are fixed.

## Global Constraints

- Code lives in `backend/`. Run commands from `backend/`. Below, `PYTEST` stands for
  `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas .venv/bin/python -m pytest`.
  In the full suite, `test_boot` already fails locally (environment file): not a finding.
- The tests need the local test database running. When it is not reachable they are SKIPPED (`requires_db`): a run that reports skipped tests is not a pass. Do not start containers yourself: stop and ask.
- Migration `040_ministry_reach.sql` is additive and idempotent, is applied by hand before the API is deployed, and backfills no row. The API of today ignores it.
- Thin router → service. Services only stage; **the caller commits**. The services that already commit themselves (`activity`, `portfolio`, `club_classes`) keep doing so.
- Every write records an audit row with `record_audit` in the same transaction.
- Closed response models: every new or changed answer has a Pydantic model that lists its keys.
- **The reach only narrows.** No permission function of `rbac.py` allows anything it refuses today. The only new grants are the two of D6: a CLUB_DIRECTOR without a ministry invites a director, and names a ministry director from the roster.
- The reach is read from the caller's ACTIVE membership through `reach_of`, never from `users.role` and never from the request. No new filter parameter (D12).
- Out of reach (D3): a list leaves the row out; a counter does not count it; a row asked by its id gets **the same answer, status and text, that route gives today for a row that is not of this club**. On the routes under `/clubs/{club_id}` that is a 404 with the route's own sentence.
- What belongs to the whole club (D4) answers a ministry reach with 403 and the detail `club_wide_only`.
- Codes fixed by the spec, as plain strings in `detail`: `club_wide_only` (403), `ministry_not_in_club` (422), `ministry_required` (422), `director_kind_required` (422), `ministry_direction_needs_ministries` (422), `unit_ministry_mismatch` (409). Existing human-sentence details stay as they are.
- Names fixed by the spec: request field `ministry` (a slug or `null`) and `post` (`"DIRECTOR_JA"` or `null`); answer field `ministry` (`{id, slug, name}` or `null`), `post`, `scope` (`"club"` or `"ministry"`), `titles`; cargo title `DIRECTOR_JA`.
- A club where no staff membership has a ministry, and a club with fewer than two ministries, behave exactly as today. A web app that sends no `ministry` and no `post` must keep working: no existing key of an answer changes its name or meaning. An existing test changes only where a task names the rule that changed.
- Out of scope, untouched: `link_director`, director requests, event passes, every event flow except `event_roles`; the sheet settings stay one per club.
- The repository is PUBLIC: no machine paths, credentials, real e-mail addresses, real domains or personal data in code, tests, docs or commit messages. Test addresses come from `factory.email(...)`. Never name the test club.
- No new dependencies.
- Commit subjects in Spanish, `git log` style: `feat(ministerios): …`.
- Never run `rm -r`, `rsync --delete`, `find -delete`, `git clean -x` or any bulk delete; never build a path from a variable that may be empty; never chain a destructive command after `;`. Never read or print a `.env*` file.

## Review Focus

1. **A staff member who has a ministry, in a club with one ministry.** They see the whole club (D1) and its settings (D4), exactly as today, and a director with a ministry still names and touches no direction (D6). → Task 1, `test_a_one_ministry_club_is_whole_for_everyone`; Task 3, `test_a_one_ministry_club_lists_everyone`; Task 6, `test_a_direction_with_a_ministry_never_names_directions`; Task 9, `test_a_ministry_direction_of_a_one_ministry_club_edits_the_club`.
2. **The last director without a ministry.** They cannot leave nor be given a ministry (409, today's sentence), while a ministry director beside them leaves freely. → Task 6, `test_the_last_club_direction_stays`.
3. **An invitation accepted by someone who is already in the club.** Their membership changes in place only when the inviter could have made that change by hand; otherwise today's 409 and the link is not spent. → Task 7, `test_accepting_while_already_a_member`.
4. **Saving the list of a meeting of the whole club, or of a ministry whose members moved.** Replacing the list never deletes a row the caller could not have sent. → Task 8, `test_a_club_wide_list_keeps_the_rows_of_others`, `test_a_ministry_list_never_deletes_a_row_that_left`.
5. **A club whose ministries change.** Adding the second one narrows staff at once; a membership whose ministry the club no longer has sees nobody, and nothing breaks. → Task 1, `test_adding_a_second_ministry_narrows_at_once`, `test_a_ministry_the_club_dropped_reaches_nobody`.

## File Structure

| File | Responsibility |
| --- | --- |
| `backend/app/reach.py` (new) | D1: `Reach`, `reach_of`, and the three helpers every task consumes |
| `backend/migrations/040_ministry_reach.sql` (new) | Three `ministry_id` columns, `post`, two unique indexes, three checks |
| `backend/app/models.py` | `ClubInvitation.ministry_id`, `.post`; `ClubUnit.ministry_id`; `ClubMeeting.ministry_id` |
| `backend/app/rbac.py` | Per-person functions ask `covers_member`; who grants a role, who acts on a row, who changes a ministry |
| `backend/app/services/memberships.py` | Row by id within reach; D5; D6 (direction effects, change in place, last club direction); who directs a ministry |
| `backend/app/services/attendance.py` | `Reading` and `Recording` (unit + minors + reach); which meetings a person sees; who is on a list |
| `backend/app/services/units.py`, `invitations.py`, `officers.py`, `meeting_plans.py` | The ministry of a unit, an invitation, a cargo's holder, a plan |
| `backend/app/services/club_classes.py`, `portfolio.py`, `activity.py`, `service_hours.py`, `club_score.py` | Their lists and queues, narrowed |
| `backend/app/services/club_logo.py`, `event_access.py`, `clubs.py`, `notifications.py` | Club-wide gate; events of a ministry; appointing in place; who is told |
| `backend/app/routers/clubs.py`, `secretaria.py`, `profiles.py`, `users.py`, `memberships.py`, `org.py` | Compute the reach once per request and pass it down |
| `backend/app/schemas/membership.py`, `unit.py`, `secretaria.py` | `ministry`, `post`, `scope`, `titles` |
| `backend/tests/reach_helpers.py` (new) | `staff(...)` and `world(...)`: the two-ministry club every test file of this plan uses |

---

### Task 1: The reach of a person in a club (D1)

**Files:**
- Create: `backend/app/reach.py`, `backend/tests/reach_helpers.py`
- Test: `backend/tests/test_reach.py`

**Interfaces:**
- Consumes: `rbac.is_master`, `rbac.is_admin_role`, `rbac.org_in_user_scope`; `services.ministries.list_of`, `.refs_by_id`; `services.join_rules.club_ministry`.
- Produces, in `app/reach.py` (it imports `app.rbac` at the top; `rbac.py` imports it only inside functions):
  - `CLUB_WIDE_ONLY = "club_wide_only"`
  - `@dataclass(frozen=True) class Reach`: `club_id: uuid.UUID`, `ministry_id: uuid.UUID | None` (None = the whole club), `membership: ClubMembership | None` (the actor's ACTIVE membership in this club), `administration: bool`.
    - `club_wide -> bool`; `scope -> Literal["club", "ministry"]`
    - `club_direction -> bool`: the membership is CLUB_DIRECTOR and **its own** `ministry_id` is NULL
    - `names_directions -> bool`: `administration or club_direction`
    - `covers(ministry_id: uuid.UUID | None) -> bool`: always for a club reach; for a ministry reach only that ministry, so a row without a ministry is NOT covered (D2)
    - `where(column) -> ColumnElement[bool]`: `true()` for a club reach, else `column == ministry_id`
    - `where_person(user_id_column) -> ColumnElement[bool]`: `true()`, or that user has an ACTIVE membership of this club in this ministry
  - `async reach_of(db, actor: User, club: Organization) -> Reach`
  - `async require_club_wide(db, actor: User, club: Organization) -> Reach`: 403 `club_wide_only` for a ministry reach
  - `async covers_member(db, actor: User, member: User) -> bool`: true for oneself and for a person without an ACTIVE membership; otherwise `reach_of(actor, the club of the member's ACTIVE membership).covers(that membership's ministry_id)`
  - `async born_with(db, reach: Reach, club: Organization, slug: str | None) -> MinistryRef | None`: the ministry a new unit, meeting or invitation is born in. Ministry reach: its own, whether the slug is absent or names it; another slug is 403 `club_wide_only`. Club reach: `None` without a slug, else `join_rules.club_ministry` (422 `ministry_not_in_club`).
- `tests/reach_helpers.py`: `TWO = ["pathfinders", "adventurers"]`; `async staff(factory, label: str, club: dict, role: str, ministry: str | None = None) -> dict`: a verified adult with an ACTIVE membership of that role and ministry slug in `club`; the user's dict plus `membership_id`.

`reach_of`, in this order (the order is what keeps today's clubs at one small query):

| # | Condition | Reach |
| --- | --- | --- |
| 1 | MASTER_GC | club, `administration=True`, no query |
| 2 | a role of `ADMIN_ROLES` with the club in `org_in_user_scope` | club, `administration=True` |
| 3 | no ACTIVE membership in THIS club (a pending or ended one, or one in another club, does not count) | club, `membership=None` |
| 4 | that membership has no ministry | club |
| 5 | `len(list_of(db, club)) < 2` | club (the membership keeps its ministry, so `club_direction` is false) |
| 6 | otherwise | ministry `membership.ministry_id` |

No cache: a write earlier in the same request must be seen.

- [ ] **Step 1: Write the failing tests** (`module_factory("reach")`; clubs from `join_helpers.club_with`; `reach_of` called on a `SessionLocal` session, like the service-level tests of `test_club_site_surfaces.py`).

  - `test_master_and_the_administration_reach_the_club`: MASTER_GC and an ADMIN_ASSOCIATION above the club → `club_wide`, `administration`, `names_directions`. An ADMIN_ASSOCIATION of another association → `club_wide` and `administration is False`.
  - `test_staff_without_a_ministry_reach_the_club`: each of CLUB_DIRECTOR, CLUB_SECRETARY, INSTRUCTOR, COUNSELOR in a `TWO` club → `scope == "club"`; only the director has `club_direction`.
  - `test_staff_with_a_ministry_reach_only_it`: the same four with `adventurers` → `scope == "ministry"`, `covers(adventurers)`, not `covers(pathfinders)`, not `covers(None)`, `club_direction is False`.
  - `test_a_one_ministry_club_is_whole_for_everyone`: a CLUB_DIRECTOR with the club's only ministry → `club_wide`, `covers(None)`, and `club_direction is False`, `names_directions is False`.
  - `test_adding_a_second_ministry_narrows_at_once`: that same director; insert the second `organization_ministries` row → `scope == "ministry"`; delete it → `"club"` again.
  - `test_a_ministry_the_club_dropped_reaches_nobody`: a secretary whose membership names a ministry that the `TWO` club does not have → `scope == "ministry"` and `covers` is false for both of the club's ministries.
  - `test_only_the_active_membership_of_this_club_counts`: a person ACTIVE with a ministry in club A asked about club B → club; a PENDING_APPROVAL membership with a ministry in club B → club; an account attached by `users.organization_id` with no membership row → club, `membership is None`, `club_direction is False`.
  - `test_covers_member`: as a director of adventurers: a member of adventurers true; of pathfinders false; without ministry false; themself true; a person with no membership true.
  - `test_where_and_where_person`: `select(ClubMembership.id).where(reach.where(ClubMembership.ministry_id))` and `select(User.id).where(reach.where_person(User.id))` return only adventurers' rows for that director, and every row for the club director.
  - `test_require_club_wide`: raises `HTTPException` 403 with detail `club_wide_only`; returns the `Reach` for a club reach.
  - `test_what_a_new_row_is_born_with`: ministry reach, no slug → own; own slug → own; other slug → 403 `club_wide_only`. Club reach: no slug → `None`; a slug of the club → it; an unknown slug → 422 `ministry_not_in_club`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_reach.py -q` → FAIL (`app.reach` missing).
- [ ] **Step 3: Implement `app/reach.py` and `tests/reach_helpers.py`** as the Interfaces and the table say.
- [ ] **Step 4: Run.** Same command → PASS, none skipped.
- [ ] **Step 5: Commit.** `feat(ministerios): el alcance de una persona en un club`

---

### Task 2: Migration 040 and the models

**Files:**
- Create: `backend/migrations/040_ministry_reach.sql`
- Modify: `backend/app/models.py` (`ClubInvitation`, `ClubUnit`, `ClubMeeting`)
- Test: `backend/tests/test_ministry_reach_schema.py`

**Interfaces:**
- Produces: `ClubInvitation.ministry_id: uuid.UUID | None`, `ClubInvitation.post: str | None` (`String(12)`), `ClubUnit.ministry_id`, `ClubMeeting.ministry_id`. Constraints `club_invitations_role_check` (now with `CLUB_DIRECTOR`), `club_invitations_post_ck`, `club_invitations_post_role_ck`, `club_officers_title_check` (now with `DIRECTOR_JA`). Unique indexes `club_units_active_name_key` and `ux_club_meetings_identity`, same names, now with the ministry.

- [ ] **Step 1: Write the failing tests** (helpers `_statements`, `run`, `rejected` of `tests/test_club_site_surface_schema.py`; `module_factory("reachschema")`).

  - `test_the_migration_is_idempotent`: every statement of the file runs twice without error.
  - `test_existing_rows_have_no_ministry`: a unit, a meeting and an invitation inserted without the new columns read `ministry_id IS NULL` and `post IS NULL`.
  - `test_an_invitation_may_be_for_a_director`: `role = 'CLUB_DIRECTOR'` passes; `role = 'MASTER_GC'` violates `club_invitations_role_check`.
  - `test_a_post_is_only_for_a_director_without_ministry`: `post = 'OTRO'` violates `club_invitations_post_ck`; `post = 'DIRECTOR_JA'` with `role = 'STUDENT'`, and with `CLUB_DIRECTOR` plus a ministry, each violate `club_invitations_post_role_ck`; `CLUB_DIRECTOR` + `DIRECTOR_JA` without ministry passes.
  - `test_unit_names_are_unique_per_ministry`: the same name in two ministries of one club passes, and so does a third without ministry; a second one in the same ministry, and a second one without ministry, each violate `club_units_active_name_key`; an archived one frees its name.
  - `test_meetings_are_unique_per_ministry`: the same day, kind and title in two ministries and once without ministry pass; a second one without ministry violates `ux_club_meetings_identity`.
  - `test_director_ja_is_a_title`: `club_officers.title = 'DIRECTOR_JA'` passes; `'JEFE'` violates `club_officers_title_check`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_ministry_reach_schema.py -q` → FAIL (column missing).

- [ ] **Step 3: Write the migration.** Spanish header «QUÉ CAMBIA / APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 039 / Vuelta atrás», like `039_club_site_surface.sql`. The rollback text is the spec's: delete the CLUB_DIRECTOR invitations and the DIRECTOR_JA cargos first, then drop the three columns and `post`, and restore the two indexes and the two checks. No `DO $$` block: the schema test splits the file on `;`, so every check is `DROP CONSTRAINT IF EXISTS` + `ADD CONSTRAINT`, as 039 writes its own. The two inline checks of 008c and 015 carry PostgreSQL's default names; confirm them first with `SELECT conname FROM pg_constraint WHERE conrelid = 'club_invitations'::regclass AND contype = 'c'` (and the same for `club_officers`) on the test database. Statements:

```sql
ALTER TABLE club_invitations ADD COLUMN IF NOT EXISTS ministry_id uuid NULL REFERENCES ministries(id);
ALTER TABLE club_invitations ADD COLUMN IF NOT EXISTS post varchar(12) NULL;
-- club_invitations_role_check:      CHECK (role IN ('STUDENT','COUNSELOR','INSTRUCTOR','CLUB_SECRETARY','CLUB_DIRECTOR'))
-- club_invitations_post_ck:         CHECK (post IN ('DIRECTOR_JA'))
-- club_invitations_post_role_ck:    CHECK (post IS NULL OR (role = 'CLUB_DIRECTOR' AND ministry_id IS NULL))
ALTER TABLE club_units ADD COLUMN IF NOT EXISTS ministry_id uuid NULL REFERENCES ministries(id);
DROP INDEX IF EXISTS club_units_active_name_key;
CREATE UNIQUE INDEX IF NOT EXISTS club_units_active_name_key
  ON club_units (club_id, coalesce(ministry_id, '00000000-0000-0000-0000-000000000000'::uuid), lower(name))
  WHERE status = 'active';
ALTER TABLE club_meetings ADD COLUMN IF NOT EXISTS ministry_id uuid NULL REFERENCES ministries(id);
DROP INDEX IF EXISTS ux_club_meetings_identity;
CREATE UNIQUE INDEX IF NOT EXISTS ux_club_meetings_identity
  ON club_meetings (club_id, coalesce(ministry_id, '00000000-0000-0000-0000-000000000000'::uuid),
                    held_on, kind, lower(coalesce(title, '')));
-- club_officers_title_check: the eight titles of 015 plus 'DIRECTOR_JA'
```

- [ ] **Step 4: Add the four mapped columns to `app/models.py`.**
- [ ] **Step 5: Apply and run.** `scripts/db_bootstrap.sh postgresql://test@127.0.0.1:55432/pruebas`, then `PYTEST tests/test_ministry_reach_schema.py tests/test_units.py tests/test_secretaria.py tests/test_invitations.py -q` → PASS.
- [ ] **Step 6: Commit.** `feat(ministerios): migración 040, el ministerio de unidades, reuniones e invitaciones`

---

### Task 3: Members and requests: every list, and a row by its id

**Files:**
- Modify: `backend/app/services/attendance.py` (`reading_scope`, `_active_members`, `summary`), `memberships.py` (`get_membership_of_club`, `pending_requests`), `service_hours.py`, `club_score.py`, `club_classes.py` and `meeting_plans.py` (only how they read `reading_scope`), `backend/app/routers/clubs.py`, `secretaria.py` (`get_score`, `create_officer`), `profiles.py` (`award_xp`, `club_xp`), `users.py` (`list_users`)
- Modify: `backend/tests/reach_helpers.py` (`world`)
- Test: `backend/tests/test_reach_members.py`

**Interfaces:**
- Consumes: `reach_of`, `Reach.where`, `Reach.where_person`, `Reach.covers` (Task 1).
- Produces:
  - `attendance.Reading(NamedTuple)`: `units: list[uuid.UUID] | None`, `hide_minors: bool`, `reach: Reach`. `async reading_scope(db, actor, club) -> Reading` (same two rules as today, plus the reach). Every caller reads the fields by name.
  - `attendance.narrowed(stmt, reading: Reading)`: adds the unit filter and `reading.reach.where(ClubMembership.ministry_id)` to a statement over `ClubMembership`.
  - `async attendance.active_members(db, club, reading: Reading) -> list[tuple[ClubMembership, User]]` (today's `_active_members`, renamed; `service_hours` already calls it from outside).
  - `async memberships.get_membership_of_club(db, club, membership_id, reach: Reach | None = None) -> ClubMembership`: with a reach, a membership whose `ministry_id` it does not cover is the same 404 «Membresía no encontrada en este club».
  - `async memberships.pending_requests(db, club_id, reach: Reach | None = None)`.
  - `async club_score.score(db, club, season, reach: Reach | None = None) -> ClubScore`: with a ministry reach, only the facts of people whose ACTIVE membership is in that ministry, and only the units of that ministry.
  - `routers/clubs.py`: `_club_for_manager(db, actor, club_id) -> tuple[Organization, Reach]`.
  - `reach_helpers.world(factory, label) -> dict`:

    | Key | What |
    | --- | --- |
    | `club` | `TWO` club; `director`: CLUB_DIRECTOR without ministry |
    | `dir_a`, `sec_a`, `ins_a`, `cou_a` | CLUB_DIRECTOR, CLUB_SECRETARY, INSTRUCTOR, COUNSELOR of adventurers; `cou_a` leads `ua` |
    | `a1`, `a2`, `p1`, `n1` | STUDENT: adventurers (`a1` in `ua`), adventurers, pathfinders (in `up`), no ministry |
    | `ua`, `up`, `u0` | units of adventurers, of pathfinders, without ministry |
    | `x1` | a STUDENT of another club |

Rules:
- `list_members`, the CSV export, `club_xp`, the attendance summary and the service-hours summary all list `narrowed(...)` members; the two inline copies of the unit-and-minors rule (`list_members`, `club_xp`) are deleted in favour of `reading_scope`.
- Every route of `routers/clubs.py`, `secretaria.py` and `profiles.py` that loads a membership by id passes the caller's reach: role change, removal, unit of a member, counselor of a unit, approve, reject, cargo creation, XP award. `PATCH …/ministry` is Task 6's.
- `list_requests` and `approve_all_requests` use `pending_requests(..., reach)`: «Aprobar todas» approves only the caller's (D4).
- `get_score` passes the reach unless the caller's membership in the club is a STUDENT's: a member reads the club's score as today.
- `GET /users`: for club staff (the `CLUB_REVIEW_ROLES` branch) the statement also requires `reach.where_person(User.id)` or the caller's own row.
- A member's `attendance_pct_90d` and the `meetings`/`present` of a member row count every meeting they were on a list of (D9 «Cifras»): `tallies` does not change.

- [ ] **Step 1: Write the failing tests** (`module_factory("reachmembers")`, one `world` per module).

  - `test_the_roster_shows_only_my_ministry`: `GET /clubs/{id}/members` as `dir_a`, `sec_a`, `ins_a` → exactly the people of adventurers (staff and members); never `p1`, `n1` nor `director`. As `director` → everybody, each row with its `ministry`.
  - `test_a_counselor_keeps_their_units`: as `cou_a` → only `a1`.
  - `test_filters_do_not_widen_it`: as `dir_a`, `?unit_id=<up>` → `[]`; `?status=PENDING_APPROVAL` → only the requests for adventurers.
  - `test_the_csv_has_only_my_ministry`: as `dir_a` the file has adventurers' names only and the `EXPORT` audit row counts those rows.
  - `test_points_hours_and_attendance_follow_the_roster`: with an XP award and approved service hours on `p1`, as `dir_a`: `GET /clubs/{id}/xp`, `/service-hours` and `/attendance/summary` list only adventurers, `club_points_week` and `service_month` do not count `p1`'s, and `units` has no `up`.
  - `test_the_score_of_a_ministry`: awards of 10 on `p1` and 5 on `a1`: `dir_a` reads `total == 5` and no unit `up`; `p1` (a member) and `director` read `total == 15`.
  - `test_users_of_the_club_are_those_of_my_ministry`: `GET /api/v1/users?organization_id=<club>` as `dir_a` and as `ins_a` → adventurers plus themself.
  - `test_a_row_of_another_ministry_is_not_found`: as `dir_a`, on `p1`'s membership: PATCH role, POST remove, PUT unit, POST xp, and a cargo for it → 404 «Membresía no encontrada en este club»; on `n1`'s the same. As `sec_a`, POST xp on `p1` → 404, on `a1` → 201.
  - `test_requests_follow_the_reach`: one request for each ministry: `dir_a` lists only adventurers'; approve and reject of the other → 404 «Membresía no encontrada en este club»; `approve-all` → `approved == 1` and the pathfinders request is still `PENDING_APPROVAL`.
  - `test_a_club_whose_staff_have_no_ministry_is_unchanged`: members with ministries, staff without: every list above equals the whole club.
  - `test_a_one_ministry_club_lists_everyone`: a secretary with the only ministry and a member without ministry → the roster has the member.

- [ ] **Step 2: Run them.** `PYTEST tests/test_reach_members.py -q` → FAIL.
- [ ] **Step 3: Implement** the Interfaces and the rules. `reading_scope` asks `reach_of` once; nothing else in a request asks it again for the same list.
- [ ] **Step 4: Run.** `PYTEST tests/test_reach_members.py tests/test_membership.py tests/test_membership_ministry.py tests/test_join_requests.py tests/test_secretaria.py tests/test_service_hours.py tests/test_profiles.py tests/test_users.py tests/test_club_classes.py tests/test_meeting_plans.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): nómina, solicitudes y cifras según el alcance`

---

### Task 4: Units (D8)

**Files:**
- Modify: `backend/app/services/units.py`, `backend/app/schemas/unit.py`, `backend/app/routers/clubs.py` (the six unit routes)
- Test: `backend/tests/test_ministry_units.py`

**Interfaces:**
- Consumes: `born_with`, `require_club_wide`, `Reach` (Task 1); `ClubUnit.ministry_id` (Task 2); `get_membership_of_club(..., reach)` (Task 3).
- Produces, in `units.py`:
  - `UNIT_MINISTRY_MISMATCH = "unit_ministry_mismatch"`
  - `async get_unit(db, club, unit_id, *, lock=False, reach: Reach | None = None) -> ClubUnit`: a unit whose `ministry_id` the reach does not cover is the same 404 `UNIT_NOT_FOUND`.
  - `async active_units(db, club_id, reach: Reach | None = None)`
  - `async create(db, *, club, actor, name, min_age, max_age, capacity, ministry: MinistryRef | None = None, request=None)`
  - `async update(db, unit, *, club, actor, changes, request=None)`: `changes` may carry `ministry` (a `MinistryRef` or `None`, resolved by the router)
  - `async assign_member(db, *, club, membership, unit_id, actor, reach: Reach | None = None, request=None)`
  - `fits(unit: ClubUnit, membership: ClubMembership) -> bool`: the unit has no ministry, or it is the membership's
  - `may_lead(unit: ClubUnit, membership: ClubMembership) -> bool`: the unit has no ministry, or the membership has none, or they are the same
- `UnitCreate.ministry` and `UnitUpdate.ministry: str | None` (`MINISTRY_SLUG_PATTERN`); `UnitOut.ministry: MinistryRef | None`.

Rules:
- Create: the ministry is `born_with(db, reach, club, payload.ministry)`. The name is unique per club **and ministry** (`DUPLICATE_NAME`, 409).
- A member enters a unit only when `fits` (409 `unit_ministry_mismatch`); a unit the caller's reach does not cover answers like a unit of another club, which on that route is today's 400 «Esa unidad no es de este club o ya está archivada.»
- The counselor of a unit must satisfy `may_lead` (409 `unit_ministry_mismatch`).
- `PATCH` with `ministry`: `require_club_wide` first; every ACTIVE member must be of that ministry and the counselor of it or of none (409 `unit_ministry_mismatch`); the name must be free in the new ministry (409 `DUPLICATE_NAME`); `null` clears it with no condition. Audited as `UNIT_UPDATE` with `ministry` among its fields.
- `place_on_activation` places only when `fits`; otherwise the person joins without a unit, as with a full one.

- [ ] **Step 1: Write the failing tests** (`world`).

  - `test_a_unit_is_born_in_the_creators_ministry`: `dir_a` and `sec_a` POST without `ministry` → `ministry.slug == "adventurers"`; with `"pathfinders"` → 403 `club_wide_only`. `director` without → `ministry is None`; with `"adventurers"` → it; with an unknown slug → 422 `ministry_not_in_club`.
  - `test_the_name_is_unique_per_ministry`: «Halcones» in adventurers, in pathfinders and without ministry → three 201; again in adventurers → 409 «Ya existe una unidad activa con ese nombre en el club.»
  - `test_units_follow_the_reach`: `dir_a` lists `ua` only (not `up`, not `u0`); PATCH, DELETE and PUT counselor on `up` → 404 «Unidad no encontrada en este club».
  - `test_a_member_enters_a_unit_of_their_ministry`: `director` puts `p1` in `ua` → 409 `unit_ministry_mismatch`; `n1` in `ua` → 409; `p1` in `u0` → 200. `dir_a` puts `a2` in `up` → 400 with today's sentence.
  - `test_who_leads_a_unit_with_a_ministry`: an instructor of pathfinders on `ua` → 409 `unit_ministry_mismatch`; an instructor without ministry → 200; `ins_a` → 200.
  - `test_giving_a_unit_its_ministry`: `u0` holding `a2` and `p1`: PATCH `ministry: "adventurers"` → 409 `unit_ministry_mismatch`; once `p1` is out → 200. With a counselor of pathfinders → 409. By `dir_a` on `ua` → 403 `club_wide_only`. Unknown slug → 422. A name already taken in that ministry → 409. `ministry: null` → 200.
  - `test_an_invitation_unit_that_no_longer_fits`: a membership of pathfinders activated with an invitation that points at a unit since given to adventurers → ACTIVE, `unit is None`.
  - `test_units_without_ministry_work_as_before`: `tests/test_units.py` passes unmodified, and every `UnitOut` there carries `ministry: null`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_ministry_units.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `PYTEST tests/test_ministry_units.py tests/test_units.py tests/test_invitations.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): unidades con ministerio`

---

### Task 5: One person at a time: profile, portfolio, hours and classes

**Files:**
- Modify: `backend/app/rbac.py`, `backend/app/services/portfolio.py` (`_reviewer_scope`), `activity.py` (`queue`), `club_classes.py`
- Test: `backend/tests/test_reach_person.py`

**Interfaces:**
- Consumes: `covers_member`, `reach_of`, `Reach.where_person` (Task 1); `Reading`, `narrowed` (Task 3); `units.get_unit(..., reach=)` (Task 4).
- Produces: no new name. These functions of `rbac.py` keep their signatures and add `and await covers_member(db, actor, member)` to their **club-staff branch only** (never to the person themself, a guardian, MASTER_GC or the administration): `can_view_user`, `can_view_portfolio` (`staff_of_target_club`), `_has_club_jurisdiction` (so `can_review`, `can_issue`), `can_bulk_sign` (its unit branch), `can_approve_activity`, `profile_access` (`staff`), `can_award_xp`.

Rules:
- `profile_access` narrows its `staff` arm only. A profile its owner opened to the club or to everybody is still read by staff of another ministry as any member of the club reads it: without the private figures.
- The two queues narrow in SQL as well, so a page is not emptied by the row-by-row check: `_reviewer_scope` adds `reach.where_person(User.id)` to its club arm; `activity.queue` adds `reach.where_person(ActivityLog.user_id)` to its club arm. The course arm and the administration arm do not change.
- Classes, with a ministry reach: `list_classes` offers only programs of that ministry and counts only its members; `enroll` refuses a program of another ministry with 409 `program_not_in_club_ministry`, enrols «everybody» as the STUDENTs of the reach, and answers 404 «Membresía no encontrada en este club» for a `membership_ids` entry out of reach and 404 «Unidad no encontrada en este club» for such a `unit_id`; `matrix` lists the reach and gives that same 404 for the unit; `block_sign` and `invest` skip an enrollment out of reach with reason `not_found`, as for one that is not of the club.

- [ ] **Step 1: Write the failing tests** (`world`; `p1` and `a1` each with a SUBMITTED requirement, a READY enrollment, an evidence file and a SUBMITTED service log; `x1` the same in the other club).

  - `test_a_person_of_another_ministry_answers_like_a_stranger`: as `dir_a` and as `ins_a`, each of these against `p1` returns the same status and body as against `x1`: `GET /users/{id}`, `GET /users/{id}/attendance?club_id=`, `GET /users/{id}/xp`, `GET /profiles/{handle}` (both profiles `private`, the default), `GET /portfolio/users/{id}`, `GET /portfolio/enrollments/{id}`, `GET /portfolio/evidences/{id}/url`, `GET /activity/logs?user_id=`. Against `a1` every one is 200.
  - `test_an_open_profile_is_read_as_a_member_would`: `p1` sets `profile_visibility: "club"` → `dir_a` gets 200 with no `conduct` key, where `director` gets it with `conduct`.
  - `test_verdicts_stop_at_the_ministry`: `dir_a` reviews `p1`'s requirement → 403 «No tienes jurisdicción para dictaminar esta inscripción»; issues its certificate → 403 «No puedes certificar esta inscripción»; `GET /portfolio/review/queue` in both statuses lists `a1`'s and not `p1`'s. `director` gets both.
  - `test_hours_stop_at_the_ministry`: `GET /activity/queue` as `dir_a` has `a1`'s log only; the decision on `p1`'s → 403 «No tienes jurisdicción para decidir estas horas»; `POST /activity/logs` with `user_ids: [p1]` → 403.
  - `test_the_queue_page_is_not_emptied`: 3 SUBMITTED logs of pathfinders older than 1 of adventurers: `GET /activity/queue?limit=1` as `dir_a` → the adventurers one.
  - `test_classes_of_a_ministry`: as `dir_a`: every class of `GET /clubs/{id}/classes` has `ministry == "adventurers"`; enrolling in a pathfinders program → 409 `program_not_in_club_ministry`; enrolling everybody in an adventurers program → `enrolled` is exactly `a1` and `a2`; `membership_ids: [p1]` → 404; the matrix lists `a1`, `a2`; `?unit_id=<up>` → 404; a `sign` entry and an `invest` id of `p1` → `skipped` with `not_found`.
  - `test_staff_without_a_ministry_see_every_person`: `director` gets 200 on all of the first test for `p1`, `a1` and `n1`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_reach_person.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `PYTEST tests/test_reach_person.py tests/test_portfolio.py tests/test_activity.py tests/test_club_classes.py tests/test_profiles.py tests/test_person_reads.py tests/test_leader_verification.py tests/test_security_review.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): perfil, portafolio, horas y clases según el alcance`

---

### Task 6: Directions, and who changes a ministry (D5, D6)

**Files:**
- Modify: `backend/app/rbac.py`, `backend/app/services/memberships.py`, `clubs.py` (`_appoint_director`), `invitations.py` and `backend/app/routers/clubs.py` (only the calls whose signature changes)
- Test: `backend/tests/test_directions.py`

**Interfaces:**
- Consumes: `Reach`, `reach_of`, `require_club_wide` (Task 1); `ClubUnit.ministry_id` (Task 2); `units.fits`, `units.may_lead` (Task 4).
- Produces, in `rbac.py` (all pure: no query):
  - `can_grant_club_role(actor: User, role: str, reach: Reach) -> bool`: CLUB_DIRECTOR → `reach.names_directions`; any other role → today's body.
  - `can_act_on_membership(actor: User, target: ClubMembership, reach: Reach) -> bool`: change the role of, or remove, that row. A CLUB_DIRECTOR without ministry → false for everybody; a CLUB_DIRECTOR with a ministry → `reach.names_directions`; any other row → `can_grant_club_role(actor, target.role, reach)`.
  - `ministry_change_refusal(actor: User, target: ClubMembership, reach: Reach) -> str | None`: `"own_ministry"` for one's own row; `"direction_ministry_forbidden"` for a CLUB_DIRECTOR row unless `reach.administration`; `"staff_ministry_forbidden"` for any other row that is not STUDENT unless `reach.names_directions`; else `None`.
- Produces, in `memberships.py`:
  - `MINISTRY_DIRECTION_NEEDS_MINISTRIES = "ministry_direction_needs_ministries"`, `DIRECTOR_KIND_REQUIRED = "director_kind_required"`, `VIA_ROSTER = "club_roster"`, `VIA_INVITATION = "club_invitation"`
  - `async count_club_directions(db, club_id) -> int`: ACTIVE CLUB_DIRECTOR memberships **without ministry** (replaces `count_active_directors`)
  - `async stage_direction(db, member: User, membership: ClubMembership, *, actor: User, via: str, request=None) -> None`: what `_appoint_director` leaves today (`club_approval` APPROVED, its reason emptied, `club_approval_at` now, audit `CLUB_DIRECTOR_ASSIGN` with `via`, `director_id`, `membership_id`). `_appoint_director` calls it.
  - `async release_direction(db, member: User, membership: ClubMembership, *, actor: User | None, request=None) -> None`: `club_approval`, its reason and `club_approval_at` become NULL; audit `CLUB_DIRECTOR_RELEASE`.
  - `async change_in_place(db, membership, *, member: User, role: str, ministry: MinistryRef | None, actor: User, via: str, request=None, audit_extra: dict | None = None) -> ClubMembership`: role and ministry of an ACTIVE membership, with the audit rows of the manual changes (`MEMBERSHIP_ROLE_CHANGE`, `MEMBERSHIP_MINISTRY`), the unit consequences below, `stage_direction` when the row ends as a CLUB_DIRECTOR and its role or its ministry changed, and `release_direction` when the row was a CLUB_DIRECTOR and no longer is. It checks no permission: the caller has.
  - `change_role(db, membership, *, new_role, actor, reach, request=None)`, `remove_member(db, membership, *, reason, actor, reach, request=None)`, `change_ministry(db, membership, *, club, slug, actor, reach, request=None)`, `decide_request(db, membership, *, actor, reach, approve, role=None, reason=None, request=None, ministry=None)`.
- `invitations.create(..., reach: Reach, ...)` gains the parameter here, only to pass it to `can_grant_club_role`; its rules are Task 7's.

Rules:

| Act | Rule | Refusal |
| --- | --- | --- |
| `PATCH …/members/{id}/ministry` | club reach only, before the row is looked up | 403 `club_wide_only` |
| | then `ministry_change_refusal` | 403 with that code |
| | the last club direction is given a ministry | 409 `ONLY_DIRECTOR_DETAIL` |
| Approve with `ministry` | a ministry reach names another ministry | 403 `club_wide_only`, the request stays pending |
| Approve with `role: CLUB_DIRECTOR` | never: a direction is named by invitation or from the roster | 403, today's sentence |
| Role → CLUB_DIRECTOR | `can_grant_club_role` | 403, today's sentence |
| | the row has no ministry | 422 `director_kind_required` |
| | the club has fewer than two ministries | 422 `ministry_direction_needs_ministries` |
| Role change or removal of a row | `can_act_on_membership` | 403, today's two sentences |
| `DELETE /memberships/me` | a CLUB_DIRECTOR without ministry while `count_club_directions <= 1` | 409 `ONLY_DIRECTOR_DETAIL` |

- `_set_ministry` stays the one writer. After it writes, in the same transaction: the member leaves their unit when not `units.fits` (audit `UNIT_ASSIGN`), and stops leading every unit of the club for which not `units.may_lead` (audit `UNIT_COUNSELOR`). A unit without ministry is never «of another».
- `end()`: when the membership that ends is a CLUB_DIRECTOR **with** a ministry and the account is not `_attached_elsewhere`, the account falls to STUDENT and `release_direction` runs, whatever the end reason. A direction without ministry ends as today.
- `change_role` from CLUB_DIRECTOR with a ministry to another role: the account takes the new role and `release_direction` runs. To CLUB_DIRECTOR: `stage_direction(via=VIA_ROSTER)`. Whoever is promoted from the roster is a member of this club only, so «nobody directs two clubs» cannot be broken here; that check lives on the invitation (Task 7).
- The administration names the club direction, always without ministry: `apply_admin_change` with role CLUB_DIRECTOR on a member of that same club empties the membership's ministry through `_set_ministry`; `_appoint_director` on a person who is already an ACTIVE member of that club calls `change_in_place(role=CLUB_DIRECTOR, ministry=None, via=VIA_ADMIN)` instead of staging a second membership, then the rest as today. `PATCH /users/{id}` still leaves `club_approval` as it is today when it names a director, and runs `release_direction` when it takes the role away from a CLUB_DIRECTOR with a ministry in that same club.

- [ ] **Step 1: Write the failing tests** (`world`, plus a second club direction `ja` where a test says so).

  - `test_only_the_whole_club_changes_a_ministry`: `dir_a` and `sec_a` on `a1`, and on `p1` → 403 `club_wide_only`.
  - `test_who_changes_whose_ministry`: a secretary without ministry on `a1` → 200; on `ins_a` → 403 `staff_ministry_forbidden`. `director` on `ins_a` → 200; on `dir_a` (to another ministry, and to `null`) → 403 `direction_ministry_forbidden`; on `ja` → the same; on their own row → 403 `own_ministry`. An ADMIN_ASSOCIATION above the club on `dir_a` → 200, audited `MEMBERSHIP_MINISTRY`.
  - `test_changing_a_ministry_leaves_the_units_of_another`: `a1` moved to pathfinders → `unit_id IS NULL` and a `UNIT_ASSIGN` row; a member in `u0` keeps it. `ins_a` leading `ua` and `u0`, moved to pathfinders → `ua.counselor_id IS NULL`, `u0` keeps them; moved to `null` → keeps both.
  - `test_approving_cannot_move_a_request_to_another_ministry`: `dir_a` approves an adventurers request with `ministry: "pathfinders"` → 403 `club_wide_only` and the row is still `PENDING_APPROVAL`; with `"adventurers"` → 200. With `role: "CLUB_DIRECTOR"` as `director` → 403.
  - `test_naming_a_ministry_direction_from_the_roster`: `director` PATCHes `ins_a` to CLUB_DIRECTOR → 200; `users.role == "CLUB_DIRECTOR"`, `club_approval == "APPROVED"`, `club_approval_at` set, a `CLUB_DIRECTOR_ASSIGN` row with `via == "club_roster"`. On `n1` → 422 `director_kind_required`. By `sec_a`, by `dir_a` → 403. By an ADMIN_ASSOCIATION above → 200.
  - `test_a_direction_with_a_ministry_never_names_directions`: in a one-ministry club, a CLUB_DIRECTOR with that ministry PATCHes an instructor to CLUB_DIRECTOR → 403; the club director of that club does it → 422 `ministry_direction_needs_ministries`.
  - `test_a_ministry_direction_that_stops_being_one`: `director` PATCHes `dir_a` to INSTRUCTOR → `users.role == "INSTRUCTOR"`, `club_approval IS NULL`, `club_approval_at IS NULL`, a `CLUB_DIRECTOR_RELEASE` row. Removing another ministry director → `users.role == "STUDENT"`, `organization_id IS NULL`, `club_approval IS NULL`; that person then `POST /memberships/requests` to another club → 201.
  - `test_a_direction_without_ministry_is_not_touched_from_the_club`: `director` on `ja` and `ja` on `director`: PATCH role → 403, remove → 403; an ADMIN_ASSOCIATION through the same two routes → 403, as today.
  - `test_the_last_club_direction_stays`: only `director` without ministry: `DELETE /memberships/me` → 409 with `ONLY_DIRECTOR_DETAIL`; an ADMIN_ASSOCIATION gives them a ministry → 409, same text. `dir_a` leaves → 200, account STUDENT, `club_approval IS NULL`. With `ja` in the club, `director` leaves → 200; then `ja` → 409.
  - `test_the_administration_names_the_club_direction_in_place`: `PATCH /users/{id}` with role CLUB_DIRECTOR on `ins_a` → same membership id, role CLUB_DIRECTOR, `ministry_id IS NULL`. An organization invitation CLUB_DIRECTOR accepted by `sec_a` → 200, same membership id, `ministry_id IS NULL`, `club_approval == "APPROVED"`, and `sec_a` still has exactly one ACTIVE membership.
  - `test_a_club_without_ministries_grants_as_before`: a secretary and a director without ministry in a club without ministries: the role and removal matrix of `tests/test_secretary.py` and `tests/test_membership.py` passes unmodified. The one sentence that changes in `tests/test_membership_ministry.py` is «whoever manages the club may set it, for anybody»: its `test_who_may_change_it` now follows the table above.

- [ ] **Step 2: Run them.** `PYTEST tests/test_directions.py -q` → FAIL.
- [ ] **Step 3: Implement** `rbac.py`, then `memberships.py`, then the seven call sites of `can_grant_club_role` (`change_role` ×2, `remove_member`, `decide_request`, `invitations.create`, and the revoke and renew routes).
- [ ] **Step 4: Run.** `PYTEST tests/test_directions.py tests/test_membership.py tests/test_membership_ministry.py tests/test_secretary.py tests/test_join_requests.py tests/test_invitations.py tests/test_admin_clubs.py tests/test_role_assignments.py tests/test_director_requests.py tests/test_event_onboarding.py tests/test_users.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): direcciones de ministerio y quién cambia el ministerio de quién`

---

### Task 7: Invitations (D7)

**Files:**
- Modify: `backend/app/services/invitations.py`, `backend/app/services/officers.py`, `backend/app/schemas/membership.py`, `backend/app/routers/clubs.py` (the four invitation routes), `backend/app/routers/memberships.py` (`preview_invitation`)
- Test: `backend/tests/test_ministry_invitations.py`

**Interfaces:**
- Consumes: `born_with`, `reach_of`, `Reach` (Task 1); `get_unit(..., reach=)`, `units.fits` (Task 4); `can_grant_club_role`, `can_act_on_membership`, `change_in_place`, `stage_direction`, `VIA_INVITATION`, the two codes (Task 6); `clubs.leads_a_club`, `clubs.DIRECTOR_HAS_CLUB`.
- Produces:
  - `invitations.POST_ONLY_FOR_DIRECTOR = "post_only_for_director"`, `DIRECTOR_JA = "DIRECTOR_JA"`; `INVITABLE_ROLES` and `STAFF_ROLES` gain CLUB_DIRECTOR.
  - `async create(db, *, club, actor, reach, role, max_uses=1, expires_in_days=None, email=None, unit_id=None, ministry: str | None = None, post: str | None = None, request=None) -> tuple[ClubInvitation, str]`
  - `async live_count(db, club_id, ministry_id: uuid.UUID | None) -> int`: the live links of that club **and that ministry** (NULL is one more bucket)
  - `async officers.ensure_open(db, *, club, membership, title: str, actor: User, request=None) -> ClubOfficer`: the open cargo with that title, created (audit `OFFICER_CREATE`) only when there is none
  - `InvitableRole` gains `"CLUB_DIRECTOR"`; `InvitationCreate.ministry: str | None` (`MINISTRY_SLUG_PATTERN`), `.post: Literal["DIRECTOR_JA"] | None`; `InvitationOut.ministry: MinistryRef | None`, `.post: str | None`; `InvitationPreview.ministry`, `.post` likewise; `as_invitation_out(invitation, *, state, requires_approval, ministry: MinistryRef | None = None)`.

`create`, in this order: role invitable → `can_grant_club_role` (403, today's sentence) → a multi-use link is STUDENT only → staff and directors need an e-mail and one use (today's 422 sentence) → `post` with a role other than CLUB_DIRECTOR → 422 `post_only_for_director` → `born_with(db, reach, club, ministry)` → for CLUB_DIRECTOR exactly one of ministry and post, else 422 `director_kind_required`; with a ministry in a club of fewer than two → 422 `ministry_direction_needs_ministries` → the unit: `get_unit` within the reach (out of it: today's 400 for a unit that is not of this club), then it must have no ministry or the invitation's (409 `unit_ministry_mismatch`) → the limit of 20 per club and ministry, today's sentence. The audit row gains `ministry` (slug) and `post`.

`accept`, in this order: token → club active → e-mail of a nominal link → **if the person is already an ACTIVE member of this club**, the in-place rule below, before `check_can_join` → `check_can_join` → for CLUB_DIRECTOR, `leads_a_club` → 409 `DIRECTOR_HAS_CLUB` → `claim` → `start_membership(..., ministry_id=invitation.ministry_id)` → for CLUB_DIRECTOR `stage_direction(via=VIA_INVITATION, actor=the inviter)` → for `post == DIRECTOR_JA`, `officers.ensure_open(title=DIRECTOR_JA, actor=the inviter)`.

In place, all of these or today's 409 «Ya eres miembro de este club.» raised before `claim`:
- the invitation is not STUDENT, and its inviter still exists, is not the person accepting, and still passes `can_manage_members` for the club;
- with `reach = reach_of(inviter, club)`: `can_grant_club_role(inviter, invitation.role, reach)` and `can_act_on_membership(inviter, current, reach)`;
- `reach.club_wide`, or the invitation's ministry and the current membership's are both the reach's.

Then `claim`, `change_in_place(role=invitation.role, ministry=the invitation's, actor=inviter, via=VIA_INVITATION, audit_extra={"invitation_id": …, "accepted_by": …})`, the JA cargo when it applies, and the answer is the existing membership. The unit of the invitation is not applied in place.

List, revoke and renew: `reach.where(ClubInvitation.ministry_id)`; out of reach is 404 «Invitación no encontrada en este club». Renew keeps the ministry.

- [ ] **Step 1: Write the failing tests** (`world`, plus `ja`, a second CLUB_DIRECTOR without ministry; mails captured as in `tests/test_invitations.py`).

  - `test_an_invitation_is_born_in_the_inviters_ministry`: `dir_a` and `sec_a` POST `{role: "STUDENT"}` → `invitation.ministry.slug == "adventurers"`; with `ministry: "pathfinders"` → 403 `club_wide_only`. `director` without → `ministry is None`; with an unknown slug → 422 `ministry_not_in_club`.
  - `test_inviting_a_director`: `director` POSTs `{role: "CLUB_DIRECTOR", email, ministry: "adventurers"}` → 201 with `post is None`; `{…, post: "DIRECTOR_JA"}` without ministry → 201 with `ministry is None`. Neither, and both → 422 `director_kind_required`. Without `email`, and with `max_uses: 2` → 422. `{role: "COUNSELOR", email, post: "DIRECTOR_JA"}` → 422 `post_only_for_director`. In a one-ministry club: with the ministry → 422 `ministry_direction_needs_ministries`; the JA one → 201.
  - `test_who_invites_a_director`: `sec_a`, a secretary without ministry and `dir_a` → 403; a CLUB_DIRECTOR with the only ministry of a one-ministry club → 403; an ADMIN_ASSOCIATION above → 201.
  - `test_accepting_makes_a_ministry_direction`: the invited adult accepts → role CLUB_DIRECTOR, `ministry.slug == "adventurers"`; `club_approval == "APPROVED"`; a `CLUB_DIRECTOR_ASSIGN` row whose actor is `director` and `via == "club_invitation"`; their roster is adventurers only.
  - `test_accepting_makes_the_ja_direction`: → role CLUB_DIRECTOR, `ministry is None`, one open `club_officers` row with title `DIRECTOR_JA`; their roster is the whole club.
  - `test_a_director_of_another_club_cannot_accept`: → 409 with `DIRECTOR_HAS_CLUB` and the link has `uses == 0`.
  - `test_accepting_while_already_a_member`:

    | Invited by | Invitation | Accepted by | Answer |
    | --- | --- | --- | --- |
    | `director` | COUNSELOR, adventurers | `p1` | 200: same membership id, COUNSELOR, adventurers; `MEMBERSHIP_ROLE_CHANGE` and `MEMBERSHIP_MINISTRY` rows by `director`; `uses == 1` |
    | `director` | CLUB_DIRECTOR, adventurers | an instructor without ministry | 200 in place, `club_approval == "APPROVED"` |
    | `director` | CLUB_DIRECTOR, `DIRECTOR_JA` | `dir_a` | 200 in place, `ministry is None`, the cargo open |
    | `director` | CLUB_DIRECTOR, `DIRECTOR_JA` | `ja`, a direction without ministry | 409, `uses == 0` |
    | `dir_a` | COUNSELOR | `a2` | 200 in place |
    | `dir_a` | COUNSELOR | `p1` | 409, `uses == 0` |
    | `director` | STUDENT | `p1` | 409, `uses == 0` |
    | `director` | COUNSELOR, to their own address | `director` | 409, `uses == 0` |
    | `ja`, whose membership the administration ended afterwards | COUNSELOR | `p1` | 409, `uses == 0` |

    Every 409 has the detail «Ya eres miembro de este club.» and leaves the membership row unchanged.
  - `test_units_and_invitations_share_a_ministry`: `director`, `{ministry: "adventurers", unit_id: <up>}` → 409 `unit_ministry_mismatch`; `unit_id: <u0>` → 201. `dir_a` with `unit_id: <up>` → 400, today's sentence.
  - `test_the_limit_counts_per_ministry`: 20 live links of adventurers → the next one 409 with today's sentence; one of pathfinders and one without ministry → 201.
  - `test_listing_revoking_and_renewing_follow_the_reach`: `dir_a` lists adventurers' links only; DELETE and renew of a pathfinders link, and of one without ministry → 404 «Invitación no encontrada en este club»; a renewed link keeps its `ministry`.
  - `test_the_preview_names_ministry_and_post`: the preview of the two director links → `ministry == {id, slug, name}` and `post is None`; `ministry is None` and `post == "DIRECTOR_JA"`.
  - `test_a_body_without_the_new_keys_works_as_before`: `tests/test_invitations.py` passes unmodified; a link created without `ministry` gives a membership without ministry.

- [ ] **Step 2: Run them.** `PYTEST tests/test_ministry_invitations.py -q` → FAIL.
- [ ] **Step 3: Implement** `create`, then `accept`, then the routes and the preview.
- [ ] **Step 4: Run.** `PYTEST tests/test_ministry_invitations.py tests/test_invitations.py tests/test_register_join.py tests/test_units.py tests/test_secretary.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): invitar a una dirección de ministerio y a la dirección JA`

---

### Task 8: Meetings and attendance (D9)

**Files:**
- Modify: `backend/app/services/attendance.py`, `meeting_plans.py`, `backend/app/schemas/secretaria.py`, `backend/app/routers/secretaria.py` (the meeting, plan, attendance and sheet routes)
- Test: `backend/tests/test_ministry_meetings.py`

**Interfaces:**
- Consumes: `Reach`, `born_with`, `require_club_wide` (Task 1); `ClubMeeting.ministry_id` (Task 2); `Reading`, `narrowed` (Task 3); `UNIT_MINISTRY_MISMATCH` (Task 4); `club_classes.PROGRAM_OTHER_MINISTRY`; `join_rules.MINISTRY_REQUIRED`.
- Produces, in `attendance.py`:
  - `MEETING_HAS_ATTENDANCE = "meeting_has_attendance"`
  - `Recording(NamedTuple)`: `units: set[uuid.UUID] | None`, `reach: Reach`. `async recording_scope(db, actor, club) -> Recording` (403 as today). Every caller reads `.units`.
  - `Sight(NamedTuple)`: `everything: bool`, `ministries: frozenset[uuid.UUID]`, `club_wide: bool`. `async meeting_sight(db, actor, club) -> Sight`; `Sight.where() -> ColumnElement[bool]` over `ClubMeeting.ministry_id`.
  - `async get_meeting(db, club, meeting_id, sight: Sight | None = None) -> ClubMeeting`: out of sight is the same 404 `MEETING_NOT_FOUND`.
  - `async list_meetings(db, club, starts_on, ends_on, sight: Sight) -> list[MeetingOut]`
  - `async create_meeting(db, *, club, actor, held_on, kind, title, notes, programme, ministry: str | None = None, request=None)`; `update_meeting` accepts `ministry` among `changes`.
  - `on_list(meeting: ClubMeeting, membership: ClubMembership) -> bool`: the meeting has no ministry, or it is the membership's.
  - `entry_refusal(actor, recording: Recording, membership, member, meeting: ClubMeeting) -> str | None`: before today's four codes, `"not_found"` when not `on_list` or when `recording.reach` does not cover the membership.
  - `as_out(meeting, counts, ministry: MinistryRef | None = None)`
- `MeetingCreate.ministry` and `MeetingUpdate.ministry: str | None`; `MeetingOut.ministry: MinistryRef | None` (so `MeetingDetail` and `SheetSaveOut` carry it too).

Who sees which meetings (`meeting_sight`). «Unit-bound» is D9's counselor: the role COUNSELOR, or anybody `recording_scope` confines to units. `meeting_sight` never raises: a reader who records nothing is unit-bound only by their role.

| Caller | Sees |
| --- | --- |
| unit-bound | the meetings of the ministry of any unit they lead, and those of the whole club; D1 does not apply here |
| anybody else with a club reach | every meeting |
| anybody else with a ministry reach | the meetings of that ministry only, not those of the whole club |

The ministry a meeting is born in:

| Creator | `ministry` |
| --- | --- |
| unit-bound | the one ministry of their units; with more than one, the body must name one of them (absent: 422 `ministry_required`; another: 403 `club_wide_only`); when no unit has one, none |
| anybody else | `born_with(db, reach, club, payload.ministry)` |

Rules:
- The list of a meeting with ministry M is the ACTIVE members of M; of a meeting of the whole club, every ACTIVE member. `meeting_detail` shows `on_list` members within the reader's `Reading`.
- `record`: an entry that is `"not_found"` answers 404 «Membresía no encontrada en este club», except the tolerance today's code has for `not_active` (a row that exists with the same status is skipped). A row is removed only when `entry_refusal` is `None` for it, as today: so a row of a person the caller does not reach, or who is no longer on the list, stays. `save_sheet` rejects it with reason `not_found`.
- The identity of a meeting (day, kind, title) is checked per club and ministry (`DUPLICATE_MEETING`).
- The ministry of a meeting changes only through `PATCH`: `require_club_wide` and not unit-bound (403 `club_wide_only`); no attendance row yet (409 `meeting_has_attendance`); 422 `ministry_not_in_club`; 409 `DUPLICATE_MEETING`.
- A plan in a meeting with a ministry takes a program of that ministry (409 `program_not_in_club_ministry`) and a unit with no ministry or that one (409 `unit_ministry_mismatch`).
- `summary.meetings` counts the meetings the caller sees. Per-person figures (`tallies`, `person_history`, the weekly cap of `_score`) keep counting every meeting of the club. The counts on a meeting's card stay those of the whole meeting, as today.

- [ ] **Step 1: Write the failing tests** (`world`; a second counselor `cou_0` without ministry who leads `ua`; meetings `ma`, `mp`, `m0` of adventurers, of pathfinders and of the whole club).

  - `test_a_meeting_is_born_in_the_creators_ministry`: `dir_a` and `sec_a` without `ministry` → `ministry.slug == "adventurers"`; with `"pathfinders"` → 403 `club_wide_only`. `director` without → `ministry is None`; with an unknown slug → 422 `ministry_not_in_club`.
  - `test_two_ministries_meet_the_same_day`: the same day, kind and title in adventurers, in pathfinders and for the whole club → three 201; a second in adventurers → 409 «Ya existe una reunión con esa fecha, tipo y título».
  - `test_each_ministry_sees_its_own_meetings`: `dir_a` and `sec_a` list `ma` only; GET, PATCH, PUT attendance, PUT sheet, PUT and DELETE plan on `mp` and on `m0` → 404 «Reunión no encontrada en este club». `director` lists the three, each with its `ministry`.
  - `test_a_counselor_sees_the_meetings_of_their_units`: `cou_a` and `cou_0` list `ma` and `m0`, not `mp` (404 by id). A counselor leading `ua` and `up` POSTs without `ministry` → 422 `ministry_required`; with `"adventurers"` → 201. A counselor leading only `u0` → a meeting with `ministry: null`.
  - `test_the_list_of_a_ministry_meeting_is_that_ministry`: the attendees of `ma` as `director` are adventurers' ACTIVE members only. PUT attendance with `p1` → 404 «Membresía no encontrada en este club». PUT sheet with `p1` → 200 and `rejected == [{membership_id: p1, reason: "not_found"}]`.
  - `test_a_ministry_list_never_deletes_a_row_that_left`: `a1` PRESENT in `ma`; `director` moves `a1` to pathfinders; `dir_a` PUTs the attendance of `ma` with `a2` only → `a1`'s `club_attendance` row and their ATTENDANCE log are still there.
  - `test_a_club_wide_list_keeps_the_rows_of_others`: in `m0`, `director` marks `a1`, `a2` and `p1`; `cou_a` PUTs the attendance with `a1` only → the rows of `a2` and `p1` stay; `cou_a`'s entry for `a2` → 403 «Sólo puedes pasar lista de los miembros de tu unidad», as today.
  - `test_the_ministry_of_a_meeting_changes_only_while_empty`: `director` PATCHes `ministry` on an empty meeting → 200; after one row → 409 `meeting_has_attendance`; `dir_a` on `ma` → 403 `club_wide_only`.
  - `test_figures_count_every_meeting`: `a1` PRESENT in `ma` and in `m0`: as `dir_a` the summary has `meetings == 1` and `a1`'s row `meetings == 2`, `pct == 100.0`; as `director` `meetings == 3` with `mp`.
  - `test_a_plan_follows_the_meetings_ministry`: in `ma`, a pathfinders program for `ua` → 409 `program_not_in_club_ministry`; `director` planning `up` in `ma` → 409 `unit_ministry_mismatch`.
  - `test_a_club_without_ministries_meets_as_before`: `tests/test_secretaria.py`, `test_meeting_sheet.py` and `test_meeting_plans.py` pass unmodified, and every `MeetingOut` there carries `ministry: null`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_ministry_meetings.py -q` → FAIL.
- [ ] **Step 3: Implement.** Each meeting route computes `meeting_sight` once and loads the meeting through `get_meeting(..., sight)`.
- [ ] **Step 4: Run.** `PYTEST tests/test_ministry_meetings.py tests/test_secretaria.py tests/test_meeting_sheet.py tests/test_meeting_sheet_rules.py tests/test_meeting_plans.py tests/test_sheet_cache.py tests/test_person_reads.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): cada ministerio con sus reuniones y su lista`

---

### Task 9: What belongs to the whole club (D4), cargos and events

**Files:**
- Modify: `backend/app/services/club_logo.py` (`require_logo_rights`), `officers.py`, `event_access.py` (`event_roles`), `backend/app/rbac.py` (`DIRECTION_TITLES`), `backend/app/routers/clubs.py` (`update_club_profile`), `secretaria.py` (officer routes, `update_sheet_settings`), `org.py` (club location, placement proposal)
- Test: `backend/tests/test_club_wide.py`

**Interfaces:**
- Consumes: `require_club_wide`, `reach_of`, `Reach.where` (Task 1); `get_membership_of_club(..., reach)` (Task 3).
- Produces:
  - `async officers.list_officers(db, club_id, *, include_closed=False, reach: Reach | None = None)`; `async officers.get_officer(db, club, officer_id, reach: Reach | None = None)`: a cargo whose holder's membership the reach does not cover is the same 404 «Cargo no encontrado en este club».
  - `officers.TITLE_ORDER` has `"DIRECTOR_JA"` right after `"DIRECTOR"`; `rbac.DIRECTION_TITLES` has it too. `OfficerTitle`, the literal of `POST …/officers`, does **not**: the JA cargo is born only by invitation (Task 7).

Rules:
- `require_club_wide` runs after today's permission check, so someone who had no right keeps today's answer, on: `PATCH /clubs/{id}/profile` (it also holds `accepts_requests` and the logo); `club_logo.require_logo_rights` (which gates the brand PATCH, the club's sites, and the four logo and brand-image routes of `routers/media.py`); `PUT /clubs/{id}/sheet-settings`; `PUT /org-nodes/clubs/{id}/location` and `…/placement-proposal` when the caller is the club's own director. Reading the profile, the brand and the sheet settings does not change.
- `event_roles`: a club stays in `director_club_ids` only when the caller's reach in it is the whole club or `event.ministry_id`. `director_club_ids` itself and every other event flow do not change.

- [ ] **Step 1: Write the failing tests** (`world`, `ja`).

  - `test_club_wide_settings_are_closed_to_a_ministry`: as `dir_a`, each of the routes above → 403 with detail `club_wide_only`, and the club's row, brand and settings are unchanged. `sec_a` on the profile and the sheet settings → the same.
  - `test_the_club_direction_and_the_ja_keep_them`: `director` and `ja` → 200 on the profile and the sheet settings.
  - `test_a_ministry_direction_of_a_one_ministry_club_edits_the_club`: a CLUB_DIRECTOR with the only ministry → 200 on the profile: the risk the spec's «Seguridad» names, pinned.
  - `test_reading_the_club_is_open`: `dir_a` reads `GET /clubs/{id}/profile` and `GET /clubs/{id}/sheet-settings` → 200.
  - `test_cargos_follow_the_reach`: with a cargo on `a1` and one on `p1`: `dir_a` lists `a1`'s only (also with `include_closed=true`); PATCH and DELETE of `p1`'s → 404 «Cargo no encontrado en este club».
  - `test_the_ja_title`: `POST …/officers` with `title: "DIRECTOR_JA"` → 422. A secretary without ministry closing `ja`'s cargo → 403 «La secretaría no nombra los cargos de dirección ni subdirección». `GET /clubs/{id}/profile` of a club with a JA director → 200 with that cargo among `officers`, and the roster row of `ja` has `officer_titles == ["DIRECTOR_JA"]`.
  - `test_a_ministry_direction_enters_only_events_of_its_ministry` (service level): for an event of pathfinders and one of adventurers in which the club is registered, `event_roles(db, dir_a, event).director_club_ids` is empty for the first and `{club}` for the second; for `director` it is `{club}` in both.

- [ ] **Step 2: Run them.** `PYTEST tests/test_club_wide.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `PYTEST tests/test_club_wide.py tests/test_club_profile.py tests/test_club_brand.py tests/test_club_brand_images.py tests/test_club_sites.py tests/test_club_location.py tests/test_placement.py tests/test_media.py tests/test_secretaria.py tests/test_meeting_sheet.py tests/test_events.py tests/test_event_scoring.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): lo que es del club entero, los cargos y los eventos de un ministerio`

---

### Task 10: Notices and names (D11)

**Files:**
- Modify: `backend/app/services/memberships.py`, `notifications.py`, `portfolio.py` (`_director_name`), `backend/app/routers/memberships.py` (`_director_name`, `decide_consent`)
- Test: `backend/tests/test_ministry_notices.py`

**Interfaces:**
- Consumes: `reach_of`, `Reach.covers`, `Reach.where_person` (Task 1); `pending_requests(..., reach)` (Task 3); `can_review`, already narrowed (Task 5).
- Produces, in `memberships.py`:
  - `async directors_reaching(db, club: Organization, ministry_id: uuid.UUID | None) -> list[tuple[User, Reach]]`: the ACTIVE CLUB_DIRECTORs of the club whose reach covers that ministry, each with their reach (replaces `club_directors`).
  - `async director_for(db, club_id: uuid.UUID, ministry_id: uuid.UUID | None) -> User | None`: the ACTIVE CLUB_DIRECTOR whose membership has that ministry, the oldest by `started_at`; when there is none, or `ministry_id` is None, the oldest CLUB_DIRECTOR without ministry.
- In `notifications.py`: `queue_pending_requests_notice(db, background, *, club, ministry_id)`; `queue_waiting_for_club(db, background, *, club, membership)`; `club_pending_reviews(db, club_id, reach: Reach | None = None)`.

Rules:
- A pending request is told to `directors_reaching(club, the pending membership's ministry)`. Each one's notice counts **their own** queue (`pending_requests(club.id, their reach)`), and the e-mail goes out when that own count is 1.
- A requirement sent to review still reaches whoever `can_review` it; each reviewer's count is `club_pending_reviews(club.id, their reach)`.
- The consent preview names `director_for(club.id, the pending membership's ministry)`.
- The default director name of a certificate: the issuer's own when the issuer is a CLUB_DIRECTOR (their signature is the one on it), as today; otherwise `director_for(club.id, the member's ACTIVE membership's ministry)`.

- [ ] **Step 1: Write the failing tests** (`world`, `ja`, a director of pathfinders `dir_p`, a verified instructor of pathfinders `ins_p`; mails captured as in `tests/join_helpers.py`).

  - `test_a_request_reaches_the_directions_that_see_it`: a request for adventurers → one unread PENDING_REQUESTS notice each for `director`, `ja` and `dir_a`, none for `dir_p`. With a pathfinders request already waiting, `dir_a`'s notice has `count == 1` and `dir_a` gets the e-mail; `director`'s has `count == 2` and gets none.
  - `test_a_request_without_ministry_reaches_only_the_whole_club`: → `director` and `ja` only.
  - `test_a_minor_is_announced_after_consent_to_the_same_people`: the guardian approves a minor's adventurers request → the same three notices.
  - `test_a_submission_reaches_the_reviewers_of_its_ministry`: `a1` sends a requirement → notices for `director`, `ja`, `dir_a`, `ins_a`; none for `dir_p`, `ins_p`. `dir_a`'s count ignores what pathfinders has waiting.
  - `test_the_guardian_reads_the_direction_of_the_ministry`: the consent preview of a minor asking for adventurers → `club.director_name` is `dir_a`'s; asking for a ministry without its own director, and asking without ministry → `director`'s, who started before `ja`.
  - `test_the_default_director_on_a_certificate`: MASTER_GC issues `a1`'s READY enrollment without a name → `dir_a`'s; `n1`'s → `director`'s. `dir_a` issuing `a1`'s → their own.
  - `test_a_club_with_one_director_is_told_as_before`: `tests/test_notifications.py` and `tests/test_join_requests.py` pass unmodified.

- [ ] **Step 2: Run them.** `PYTEST tests/test_ministry_notices.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `PYTEST tests/test_ministry_notices.py tests/test_notifications.py tests/test_join_requests.py tests/test_invitations.py tests/test_progress_emails.py tests/test_portfolio.py tests/test_certification.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(ministerios): avisos y nombre de la dirección según el ministerio`

---

### Task 11: The contract (D12), the sweep and the state document

**Files:**
- Modify: `backend/app/schemas/membership.py` (`MembershipOut`, `as_membership_out`), `backend/app/services/memberships.py` (`membership_out`), `docs/ESTADO.md`
- Test: `backend/tests/test_ministry_contract.py`, `backend/tests/test_ministry_sweep.py`

**Interfaces:**
- Consumes: `reach_of`, `Reach.scope` (Task 1); `officers.titles_by_membership`; everything before.
- Produces: `MembershipOut.scope: Literal["club", "ministry"]` and `MembershipOut.titles: list[str]`. `membership_out` fills them: `scope` is `reach_of(holder, club).scope` for an ACTIVE membership and `"club"` for any other; `titles` is `titles_by_membership` for that row, the same strings the roster puts in `officer_titles`.

- [ ] **Step 1: Write the failing contract tests.**

  - `test_me_says_the_reach`: `GET /memberships/me` → `active.scope == "ministry"` for `dir_a`, `sec_a`, `ins_a`, `cou_a`; `"club"` for `director`, for `ja`, for a member without ministry, and for a CLUB_DIRECTOR with the only ministry of a one-ministry club. `active.titles == ["DIRECTOR_JA"]` for `ja`, `[]` for `director`.
  - `test_a_pending_membership_reads_club`: every row of `pending` has `scope == "club"` and `titles == []`.
  - `test_every_row_names_its_ministry`: one unit, one meeting and one invitation of adventurers and one of each without ministry: `ministry` is `{id, slug, name}` with exactly those three keys, or `null`, in the list, the single read and the answer to the write of each.
  - `test_the_keys_are_closed`: the key set of `MembershipOut` is the old one plus exactly `scope` and `titles`; of `UnitOut` and `MeetingOut` plus `ministry`; of `InvitationOut` and `InvitationPreview` plus `ministry` and `post`.

- [ ] **Step 2: Write the sweep** (`tests/test_ministry_sweep.py`, one `world` with a pathfinders row of every kind: `p1`, a request `rp`, an invitation `ip`, the unit `up`, a cargo `op`, the meeting `mp`, an enrollment with evidence, a service log; and `x1` with the same in the other club).

  - `test_a_ministry_direction_never_crosses`: as `dir_a`, one table row per route of D10, each with its expected answer, and no early exit so that every miss is reported:

    | Kind | Routes | Expected |
    | --- | --- | --- |
    | a row by id under `/clubs/{id}` | members: role, remove, unit, xp; requests: approve, reject; invitations: revoke, renew; units: update, archive, counselor; officers: create for `p1`, update, close; meetings: read, update, attendance, sheet, plan set and clear; classes: enroll `[p1]`, matrix `?unit_id=<up>` | 404 with that route's own sentence |
    | a bulk write | `approve-all`; attendance and sheet of `ma` naming `p1`; `sign` and `invest` naming `p1`'s enrollment | nothing of pathfinders written: `rp` pending; 404 or `not_found` as Tasks 5 and 8 say |
    | a list | members, `export.csv`, requests, invitations, units, officers, meetings, attendance summary, service hours, xp, score, classes, a class matrix, `GET /users?organization_id=`, the review queue in both statuses, the activity queue | no id, name or unit of pathfinders anywhere in the body |
    | a person | the eight reads of Task 5, the review, the certificate, the hours decision, `POST /activity/logs` for `p1` | the same status and body as the same call for `x1` |
    | the whole club | `PATCH …/members/{p1}/ministry` and the routes of Task 9 | 403 `club_wide_only` |

    It ends by comparing a snapshot taken before the sweep with one taken after: `updated_at` of every pathfinders membership, unit and invitation, and the row counts of `club_attendance`, `club_officers`, `xp_awards`, `activity_logs`, `requirement_progress` and `certificates` for pathfinders' people are equal.
  - `test_the_sweep_names_every_club_route`: every route of the application whose path starts with `/api/v1/clubs/{club_id}` is either in the table or in a short `NOT_STAFF` list written in the test with one reason each (the public profile, the brand read, the sheet-settings read). A route added later fails this test until someone decides where it belongs.
  - `test_the_club_direction_crosses_freely`: the same table as `director` → no 404 and no `club_wide_only`.

- [ ] **Step 3: Run them.** `PYTEST tests/test_ministry_contract.py tests/test_ministry_sweep.py -q` → the contract tests FAIL; the sweep must already PASS. A sweep row that fails is a hole in the task that owns that route: fix it there, with a test in that task's file, not in the sweep.
- [ ] **Step 4: Implement** `scope` and `titles`.
- [ ] **Step 5: Add to `docs/ESTADO.md`**, in Spanish, where the club's members and secretariat are described:
  - Migration 040, and that it is applied by hand before the deploy; the order of the spec's «Orden de publicación» and its way back (give every invited direction another role, or remove it, before publishing the previous API).
  - The rule of reach in four lines (D1), the three directions (D6) and who names each.
  - The new codes: `club_wide_only`, `director_kind_required`, `ministry_direction_needs_ministries`, `unit_ministry_mismatch`, `ministry_required`, `post_only_for_director`, `meeting_has_attendance`, `own_ministry`, `staff_ministry_forbidden`, `direction_ministry_forbidden`; and the audit code `CLUB_DIRECTOR_RELEASE`.
  - The two warnings of «Seguridad»: what happens to a club's staff when the administration adds or removes a ministry, and that the event flows out of scope still pick «the director» of a club without looking at ministries.
  No real name, address or domain in any example.
- [ ] **Step 6: Run the whole suite.** `PYTEST -q` → everything passes except the known `test_boot`, and nothing is skipped.
- [ ] **Step 7: Commit.** `feat(ministerios): el alcance en memberships/me, el recorrido entre ministerios y el estado`
