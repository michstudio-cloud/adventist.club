# Club entry (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Registering on a club's site ends, once the e-mail is verified, in a join request to that club which carries the person's ministry; the club can see and correct that ministry.

**Architecture:** The ministry lives on `club_memberships`. `POST /auth/register` stores a one-row-per-user intent (`signup_join_intents`); either e-mail verification endpoint claims it and calls the existing `request_to_join` inside a savepoint, so a refused request never undoes the verification. The ministry/post rules live in one module used by register and by `POST /memberships/requests`.

**Tech Stack:** FastAPI, SQLAlchemy 2 async + asyncpg, PostgreSQL, Pydantic 2, pytest + pytest-asyncio + httpx.

**Spec:** `docs/superpowers/specs/2026-12-26-entrada-club-design.md`, sections «Decisiones», «Datos» and «Contrato del API» (C1–C9). «Interfaz» belongs to another team: do not build it.

## Global Constraints

- Code lives in `backend/`. Run commands from `backend/`. Below, `PYTEST` stands for
  `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas .venv/bin/python -m pytest`.
  In the full suite, `test_boot` already fails locally (environment file): not a finding.
- Migrations are additive and idempotent, and are applied by hand before the API is deployed.
- Thin router → service. Services only stage; **the caller commits**.
- Every change writes an audit row with `record_audit` in the same transaction. No e-mail addresses, names of minors or message text in audit metadata.
- Closed response models: every new answer has a Pydantic model that lists its keys.
- A minor is never visible to the club before guardian consent.
- Registering never grants a club role. `requested_post` is a hint and no permission check reads it.
- A join request never comes from an unverified e-mail.
- `ministry` goes in as a `slug` and comes out as `MinistryRef` `{id, slug, name}`. `post` is one of `COUNSELOR | INSTRUCTOR | CLUB_SECRETARY | OTHER`.
- Error codes travel as a plain string: `{"detail": "ministry_required"}`. Existing human-sentence details stay as they are.
- The repository is PUBLIC: no machine paths, credentials, real e-mail addresses or personal data in code, tests, docs or commit messages. Test addresses come from `factory.email(...)`.
- No new dependencies.
- Commit subjects in Spanish, `git log` style: `feat(membresías): …`.
- Never run `rm -r`, `rsync --delete`, `find -delete`, `git clean -x` or any bulk delete; never build a path from a variable that may be empty; never chain a destructive command after `;`. Never read or print a `.env*` file.

## Review Focus

1. **The link is opened twice, or by a second device at the same moment.** One request, one consent mail; the other answer has `join: null` and is not an error. → Task 4, `test_two_simultaneous_clicks_make_one_request`.
2. **A minor's intent.** Neither the director's queue nor any notice may show it before the guardian authorizes, and nobody is written to while the e-mail is unverified. → Task 3 `test_registering_with_join_tells_nobody_yet`; Task 4 `test_a_minor_waits_for_the_guardian`.
3. **The club changed between sign-up and verification** (closed its requests, or dropped the chosen ministry). Closed: verified, with the reason. Ministry gone: the request is still made, without a ministry. → Task 4.
4. **The person joined a club by invitation before verifying.** They stay in that club, no transfer happens, and they are told why. → Task 4, `test_someone_already_in_a_club_is_not_moved`.
5. **The previous web app, still open in a browser, asks to join a club with several ministries.** It sends no `ministry` key and must keep working. → Task 2, `test_the_previous_app_still_can_ask`.

## File Structure

| File | Responsibility |
| --- | --- |
| `backend/migrations/038_membership_ministry.sql` (new) | Two columns and the intents table |
| `backend/app/services/join_rules.py` (new) | Codes, `JoinRefused`, the one choice of ministry/post |
| `backend/app/services/join_intents.py` (new) | Check, stage and consume a sign-up intent |
| `backend/app/services/memberships.py`, `ministries.py`, `ministry_context.py`, `notifications.py`, `site_context.py` | Existing owners, extended |
| `backend/tests/join_helpers.py` (new) | Shared fixtures of the new test files |

---

### Task 1: Migration 038 and models

**Files:**
- Create: `backend/migrations/038_membership_ministry.sql`
- Modify: `backend/app/models.py` (`ClubMembership`; new class right after it)
- Test: `backend/tests/test_membership_ministry_schema.py`

**Interfaces:**
- Produces: `ClubMembership.ministry_id: uuid.UUID | None`, `ClubMembership.requested_post: str | None`; ORM class `SignupJoinIntent` with `user_id` (primary key), `club_id`, `ministry_id`, `requested_post`, `guardian_email` (CITEXT, like `ClubMembership.guardian_email`), `message`, `created_at`.

- [ ] **Step 1: Write the failing tests** (style: `tests/test_club_sites_schema.py`, `module_factory("mministry")`)

  - `test_the_migration_is_idempotent`: run every statement of the file twice (copy the `_statements` helper of `tests/test_ministry_switcher.py`) without error.
  - `test_the_new_columns_are_nullable`: a membership inserted without them has `ministry_id` and `requested_post` NULL.
  - `test_the_post_is_a_closed_list`: `requested_post = 'CLUB_DIRECTOR'` is rejected by `club_memberships_requested_post_ck` and by `signup_join_intents_requested_post_ck`; all four values pass in both tables.
  - `test_one_intent_per_person_and_it_leaves_with_them`: a second intent for the same user violates `signup_join_intents_pkey`; deleting the user deletes the intent; deleting the club deletes the intent.

- [ ] **Step 2: Run them.** `PYTEST tests/test_membership_ministry_schema.py -q` → FAIL (file and columns missing).

- [ ] **Step 3: Write the migration.** Spanish header with «QUÉ CAMBIA / APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 037 / Vuelta atrás», like `037_sessions_valid_after.sql`. No `DO` blocks and no `;` inside a statement, so the test can split the file. Body:

```sql
ALTER TABLE club_memberships ADD COLUMN IF NOT EXISTS ministry_id uuid NULL REFERENCES ministries(id);
ALTER TABLE club_memberships ADD COLUMN IF NOT EXISTS requested_post varchar(20) NULL
  CONSTRAINT club_memberships_requested_post_ck
  CHECK (requested_post IN ('COUNSELOR','INSTRUCTOR','CLUB_SECRETARY','OTHER'));

CREATE TABLE IF NOT EXISTS signup_join_intents (
  user_id        uuid        PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  club_id        uuid        NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  ministry_id    uuid        NULL REFERENCES ministries(id),
  requested_post varchar(20) NULL CONSTRAINT signup_join_intents_requested_post_ck
                             CHECK (requested_post IN ('COUNSELOR','INSTRUCTOR','CLUB_SECRETARY','OTHER')),
  guardian_email citext      NULL,
  message        varchar(500) NULL,
  created_at     timestamptz NOT NULL DEFAULT now()
);
```

  Add a `COMMENT ON` for both columns and the table, in Spanish. Map the columns and the table in `models.py`.

- [ ] **Step 4: Apply it to the test database.** The suite does not create its schema: `scripts/db_bootstrap.sh` does, and it records each file with its hash.

  Run: `scripts/db_bootstrap.sh --test-fixtures postgresql://test@127.0.0.1:55432/pruebas`
  Expected: `applied  migrations/038_membership_ministry.sql` and `done: 1 applied, … 0 changed`.
  If you edit the file afterwards, the script reports `changed` and exits 5 without re-applying it. Then create a fresh database with `--create` under another name (e.g. `pruebas_038`) and use that name in `TEST_DATABASE_URL`; do not edit `schema_migrations`.

- [ ] **Step 5: Run.** `PYTEST tests/test_membership_ministry_schema.py tests/test_membership.py -q` → PASS.
- [ ] **Step 6: Commit.** `feat(membresías): migración 038, ministerio de la membresía e intención de entrar al registrarse`

---

### Task 2: Shared rules, `POST /memberships/requests` and the queue (C4, C5)

**Files:**
- Create: `backend/app/services/join_rules.py`, `backend/tests/join_helpers.py`
- Modify: `backend/app/services/memberships.py` (`stage_membership`, `check_can_join`, `start_membership`, `request_to_join`), `backend/app/services/ministries.py`, `backend/app/services/notifications.py`, `backend/app/routers/memberships.py` (`request_to_join`, `_as_request_out`), `backend/app/routers/clubs.py` (`list_requests`), `backend/app/schemas/membership.py`
- Test: `backend/tests/test_join_ministry.py`

**Interfaces:**
- Consumes: Task 1 columns.
- Produces:
  - `schemas/membership.py`: `RequestedPost = Literal["COUNSELOR", "INSTRUCTOR", "CLUB_SECRETARY", "OTHER"]`.
  - `join_rules.py`: string constants `CLUB_NOT_FOUND`, `CLUB_CLOSED`, `MINISTRY_NOT_IN_CLUB`, `MINISTRY_REQUIRED`, `POST_NOT_FOR_MINORS`, `GUARDIAN_EMAIL_REQUIRED`, `JOIN_NOT_ALLOWED`, whose values are the spec's codes in lower case (`"club_not_found"`, …), and `TOO_MANY_REQUESTS`, `RECENT_REJECTION`, `ALREADY_MEMBER`, `OTHER` (`"too_many_requests"`, …).
  - `class JoinRefused(HTTPException)` with `__init__(self, status_code: int, detail: str, reason: str)` and attribute `reason`.
  - `async def club_ministry(db, club: Organization, slug: str) -> MinistryRef`: 422 `ministry_not_in_club`.
  - `async def choose(db, club, *, ministry: str | None, post: str | None, minor: bool, strict: bool = True) -> MinistryRef | None`
  - `ministries.refs_by_id(db, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, MinistryRef]`: one query; none when there are no ids.
  - `memberships.request_to_join(..., ministry: str | None = None, post: str | None = None, strict_ministry: bool = True)`, same return as today.
  - `notifications.queue_join_request(db, background, *, membership, member, club, consent_token: str | None) -> None`: the `if consent_token … else …` block that is now inline in the router.
  - `tests/join_helpers.py`: fixture `mails` (copy of the one in `test_join_requests.py`); `async def club_with(factory, label, slugs: list[str], parent=None) -> dict`, a club whose principal is `slugs[0]`, with its `organization_ministries` rows and an ACTIVE director under key `"director"` (`[]` = no ministry); `async def verified(factory, label, role="STUDENT", **columns) -> dict`; `async def execute(sql, **params)`.

- [ ] **Step 1: Write the failing tests.** The test database has `pathfinders`, `adventurers` and `master-guides`.

  - `test_the_request_carries_ministry_and_post`: `{ministry: "adventurers", post: "COUNSELOR"}` → 201; `ministry.slug == "adventurers"` with keys exactly `{id, slug, name}`; `requested_post == "COUNSELOR"`; **`role == "STUDENT"`**; the row in the director's queue has the same two values.
  - `test_the_only_ministry_is_taken`: club with one; `{"ministry": null}` → 201 with that ministry.
  - `test_a_club_without_ministries_takes_requests`: → 201, `ministry` null; naming one → 422 `ministry_not_in_club`.
  - `test_several_ministries_need_a_choice`: `{"ministry": null}` → 422 `{"detail": "ministry_required"}`.
  - `test_the_previous_app_still_can_ask`: same club, body **without** the key `ministry` → 201, `ministry` null.
  - `test_a_ministry_of_another_club`: → 422 `ministry_not_in_club`; also for `"no existe"`.
  - `test_a_minor_cannot_ask_to_serve`: minor by `birth_date`, with `guardian_email` and `post: "OTHER"` → 422 `post_not_for_minors` and no membership row.
  - `test_the_queue_of_a_minor_shows_the_ministry_only_after_consent`: before consent the queue is empty; after `consents/decide`, the row has the ministry.
  - `test_refusals_carry_a_reason` (service level, `pytest.raises(JoinRefused)`), parametrized: closed → `club_closed`; inactive club → `club_not_found`; three open requests → `too_many_requests`; rejected yesterday → `recent_rejection`; active in this club → `already_member`; active in another club without `confirm_transfer` → `already_member`; already waiting in this club → `other`; administrative account → `other`.

- [ ] **Step 2: Run.** `PYTEST tests/test_join_ministry.py -q` → FAIL.

- [ ] **Step 3: Implement `join_rules.py`.** It imports `ministries`, never `memberships` (which imports it). `choose`, over `ministries.list_of(db, club)`:
  1. `post` and `minor` → 422 `post_not_for_minors`, whatever `strict` says.
  2. No `ministry`: exactly one in the club → that one; several and `strict` → 422 `ministry_required`; otherwise `None`.
  3. A `ministry` of the club → it. Not of the club: `strict` → 422 `ministry_not_in_club`; otherwise `None`.

- [ ] **Step 4: Thread it through `memberships.py`.** `stage_membership` and `start_membership` gain `ministry_id: uuid.UUID | None = None, requested_post: str | None = None`. `request_to_join` calls `choose` after its own refusals and before `start_membership`. Replace the `HTTPException`s of `check_can_join` and `request_to_join` with `JoinRefused`, **same status and same sentence**, plus the reason of the table in Step 1. The unverified-e-mail refusal has reason `other`.

- [ ] **Step 5: Schemas and routers.** `JoinRequestCreate` gains `ministry: str | None = Field(default=None, max_length=60)` (no pattern, so an odd value answers with the code) and `post: RequestedPost | None = None`. `JoinRequestOut` and `RequestRow` gain `ministry: MinistryRef | None = None` and `requested_post: RequestedPost | None = None`. The router passes `strict_ministry="ministry" in payload.model_fields_set`; comment there that the previous web app sends no key. `list_requests` gets its ministries with **one** `refs_by_id` call for the page. The missing-guardian answer of this endpoint stays the sentence it is today (invitations share it).

- [ ] **Step 6: Run.** `PYTEST tests/test_join_ministry.py tests/test_join_requests.py tests/test_invitations.py tests/test_membership.py -q` → PASS, with no change to the old files.
- [ ] **Step 7: Commit.** `feat(membresías): la solicitud de ingreso dice el ministerio y en qué quiere servir`

---

### Task 3: Register with `join` (C2)

**Files:**
- Create: `backend/app/services/join_intents.py`
- Modify: `backend/app/schemas/auth.py`, `backend/app/routers/auth.py` (`register`)
- Test: `backend/tests/test_register_join.py`

**Interfaces:**
- Consumes: `join_rules.choose`, codes, `RequestedPost`, `tests/join_helpers.py`.
- Produces:
  - `schemas/auth.py`: `SignupJoin` (`club_id: uuid.UUID`, `ministry: str | None` max 60, `post: RequestedPost | None`, `message: str | None` max 500 trimmed like `JoinRequestCreate.message`; `extra="forbid"`); `SignupJoinOut` (`club_id: str`, `club_name: str`, `status: Literal["AWAITING_VERIFICATION"]`); `RegisterRequest.join: SignupJoin | None = None`; `RegisterResponse.join: SignupJoinOut | None = None`.
  - `join_intents.py`: `INTENT_LIFETIME = timedelta(days=30)`; frozen dataclass `PlannedJoin(club_id: uuid.UUID, club_name: str, ministry: MinistryRef | None, post: str | None, guardian_email: str | None, message: str | None)`; `async def check(db, payload: RegisterRequest, *, minor: bool) -> PlannedJoin`; `async def stage(db, user: User, planned: PlannedJoin, request: Request | None) -> None`.

- [ ] **Step 1: Write the failing tests.** After every refusal, assert that no `users` row has that e-mail.

  - `test_the_intent_is_saved_with_the_account`: 201; `join == {"club_id": …, "club_name": …, "status": "AWAITING_VERIFICATION"}`; the row has ministry, post and message; `role` and `organization_id` of the account are what they would be without `join`; audit has `REGISTER` and `SIGNUP_JOIN_INTENT`.
  - `test_without_join_nothing_changes`: `join` is null and there is no intent row.
  - `test_registering_with_join_tells_nobody_yet`: minor with guardian → `mails == []`, no `club_memberships` row, no `notification_log` row for the guardian, the director's queue is empty.
  - `test_join_not_allowed`, parametrized: role `PARENT_GUARDIAN`; role `CLUB_DIRECTOR`; `STUDENT` plus each of `invitation_token`, `club`, `club_director_request`, `event_director_request` → 422 `join_not_allowed`.
  - `test_club_not_found`: random id, a node of type `association`, an inactive club → 404 `club_not_found`.
  - `test_club_closed`: `metadata_json.profile.accepts_requests = false` → 409 `club_closed`.
  - `test_ministry_not_in_club`, `test_ministry_required` (null **and** absent: only the new app sends `join`), `test_the_only_ministry_is_taken`.
  - `test_post_not_for_minors`: once with `is_minor: true`, once with only a `birth_date` under 18.
  - `test_guardian_email_required`: minor without it → 422 `guardian_email_required`.
  - `test_an_adults_guardian_email_is_not_kept`: the intent's `guardian_email` is NULL.
  - `test_old_intents_of_others_are_purged`: an intent aged 31 days disappears when someone else registers with `join`; one aged 29 days stays.

- [ ] **Step 2: Run.** `PYTEST tests/test_register_join.py -q` → FAIL.

- [ ] **Step 3: Implement.** `check` refuses in the spec's order: `join_not_allowed`, `club_not_found` (not type `club`, or status other than `active`), `club_closed` (`memberships.accepts_requests`), `ministry_*` and `post_not_for_minors` (`choose(strict=True)`), `guardian_email_required`. It keeps the guardian's address, lower case, only for a minor. In `register`, call it right after the «Minors can only register as STUDENT» check: before the blocks about `club` and director requests, which would otherwise answer first with their own 400. `stage` runs after the `flush` of the user and before the commit; it deletes intents older than `INTENT_LIFETIME` (they hold a third party's address and nobody else would clean them), adds the row and audits `SIGNUP_JOIN_INTENT` (entity `USER`, metadata `club_id`, `ministry` slug, `post`).

- [ ] **Step 4: Run.** `PYTEST tests/test_register_join.py tests/test_auth.py tests/test_club_signup.py tests/test_director_requests.py tests/test_rate_limit.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(registro): la cuenta nueva guarda a qué club quiere entrar`

---

### Task 4: Verifying the e-mail turns the intent into a request (C3)

**Files:**
- Modify: `backend/app/services/join_intents.py`, `backend/app/routers/auth.py` (`verify_email_with_code`, `_verify_email_by_token`, `verify_email_link_post`), `backend/app/schemas/auth.py`
- Test: `backend/tests/test_verify_join.py`

**Interfaces:**
- Consumes: `request_to_join(..., strict_ministry=False)`, `JoinRefused.reason`, `notifications.queue_join_request`, `ministries.refs_by_id`, `INTENT_LIFETIME`.
- Produces:
  - `schemas/auth.py`: `JoinOutcome` (`club_id: str`, `club_name: str`, `membership_id: str | None`, `status: Literal["PENDING_CONSENT", "PENDING_APPROVAL", "FAILED"]`, `reason: Literal["club_closed", "club_not_found", "too_many_requests", "recent_rejection", "already_member", "other"] | None = None`); `VerifyEmailCodeResponse` (`message`, `status`, `join: JoinOutcome | None = None`); `VerifyEmailLinkResponse` (`message`, `email`, `already_verified`, `join: JoinOutcome | None = None`). Set both as `response_model`.
  - `async def consume(db, background: BackgroundTasks, *, user: User, request: Request | None) -> JoinOutcome | None`

- [ ] **Step 1: Write the failing tests.** Register through the API with `join`, read the token or code from `email_verifications`. After each one, assert that `verification_status` is `VERIFIED` and the intent row is gone.

  - `test_verifying_makes_the_request`, parametrized over code and link: `status == "PENDING_APPROVAL"`; the membership has source `REQUEST`, the ministry, post and message; the director gets the queue mail and sees the row; the account's `role` and `organization_id` did not change.
  - `test_a_minor_waits_for_the_guardian`: `PENDING_CONSENT`; one consent mail to the guardian; no queue mail; the director's queue and the `status=PENDING_CONSENT` roster (403) do not show the minor.
  - `test_without_intent_join_is_null`, for both endpoints; and `test_the_second_click_is_not_an_error`: `already_verified` true, `join` null, still one membership.
  - `test_two_simultaneous_clicks_make_one_request`: `asyncio.gather` of two link posts → both 200, exactly one non-null `join`, one membership.
  - `test_verifying_on_another_device`: the link post with no session at all makes the request.
  - `test_an_intent_older_than_30_days_is_ignored`: age it to 31 days → `join` null, no membership.
  - `test_the_reason_when_it_cannot_be`, parametrized over states set up between sign-up and verification: club closed → `club_closed`; club inactive → `club_not_found`; three open requests → `too_many_requests`; rejected yesterday → `recent_rejection`. Each: `status == "FAILED"`, `membership_id` null, `club_name` present, audit `SIGNUP_JOIN_FAILED` with that reason.
  - `test_someone_already_in_a_club_is_not_moved`: ACTIVE in another club → `FAILED` / `already_member`; that membership is still ACTIVE.
  - `test_a_ministry_the_club_dropped`: created, `ministry_id` NULL.
  - `test_a_suspended_account_makes_no_request`: status `INACTIVE`, link post → `FAILED` / `other`.
  - `test_a_database_error_does_not_undo_the_verification`: monkeypatch `memberships.request_to_join` with a coroutine that runs `SELECT 1/0` on the session → 200, `FAILED` / `other`.
  - `test_no_mail_for_a_request_that_was_rolled_back`: monkeypatch `notifications.queue_join_request` to call the original and then raise → no consent mail, no membership, `FAILED` / `other`.

- [ ] **Step 2: Run.** `PYTEST tests/test_verify_join.py -q` → FAIL.

- [ ] **Step 3: Implement `consume`.** The transaction shape is the point of this task:

```python
row = (await db.execute(<DELETE signup_join_intents of user.id RETURNING its columns>)).first()
if row is None or row.created_at < utcnow() - INTENT_LIFETIME:
    return None
club = await db.get(Organization, row.club_id)
club_id, club_name = str(club.id), club.name   # plain values: a rollback may expire the object
queued = BackgroundTasks()                      # its mails leave only if the savepoint holds
try:
    async with db.begin_nested():
        <JoinRefused(..., "other") unless user.status == "ACTIVE">
        <request_to_join(strict_ministry=False, confirm_transfer=False)>
        <queue_join_request(db, queued, ...)>
        <build the JoinOutcome>
except JoinRefused as exc:
    reason = exc.reason
except Exception as exc:
    reason = "other"   # log club_id and type(exc).__name__ only: SQL errors carry the guardian's address
else:
    background.tasks.extend(queued.tasks)
    return outcome
<audit SIGNUP_JOIN_FAILED, entity USER, metadata club_id and reason>
return JoinOutcome(..., membership_id=None, status="FAILED", reason=reason)
```

  The delete is outside the savepoint, so the intent goes in both cases. Both endpoints call `consume` between `_mark_verified` and their single `commit`, with the `User` that `_mark_verified` returns. `_verify_email_by_token` gains a `request` parameter. Keep the welcome mail.

- [ ] **Step 4: Run.** `PYTEST tests/test_verify_join.py tests/test_register_join.py tests/test_auth.py tests/test_site_emails.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(registro): al verificar el correo, la solicitud llega sola al club`

---

### Task 5: Decide, roster, change the ministry, active ministry (C6, C7, C8)

**Files:**
- Modify: `backend/app/services/memberships.py` (`decide_request`, `membership_out`, new `change_ministry`), `backend/app/services/ministry_context.py`, `backend/app/routers/clubs.py` (`list_members`, `_member_row`, `_decide`, `approve_request`, new route), `backend/app/schemas/membership.py`, `backend/app/schemas/ministry.py` (docstring of `MinistryContext`)
- Test: `backend/tests/test_membership_ministry.py`; add to `backend/tests/test_ministry_switcher.py`

**Interfaces:**
- Consumes: `join_rules.club_ministry`, `ministries.refs_by_id`, `tests/join_helpers.py`.
- Produces:
  - `RequestDecision.ministry: str | None = Field(default=None, max_length=60)`; `MemberMinistryUpdate` (`ministry: str | None = Field(max_length=60)`, **required key**, `extra="forbid"`); `MembershipOut.ministry` and `MemberRow.ministry: MinistryRef | None = None`; `as_membership_out(..., ministry: MinistryRef | None = None)`.
  - `decide_request(..., ministry: str | None = None)`.
  - `async def change_ministry(db, membership, *, club: Organization, slug: str | None, actor: User, request: Request | None = None) -> ClubMembership`
  - `PATCH /clubs/{club_id}/members/{membership_id}/ministry`, answering the same row as the role `PATCH`.

- [ ] **Step 1: Write the failing tests**

  - `test_approving_keeps_the_requested_ministry` (`{}` and `{"ministry": null}`), and `test_approving_may_correct_it`: answer, roster and `GET /memberships/me` all show the final one; `role` in the body still works beside it.
  - `test_approving_with_a_foreign_ministry`: 422 `ministry_not_in_club`; the row is still `PENDING_APPROVAL`.
  - `test_the_hint_never_becomes_a_role`: `requested_post` `CLUB_SECRETARY` approved with `{}` → `STUDENT`.
  - `test_approve_all_keeps_ministry_and_role`: two people, two ministries, one of them with `post: "COUNSELOR"` → both ACTIVE as `STUDENT` with their own ministry.
  - `test_old_memberships_have_no_ministry`: roster and `me` show null; approving a request without one works.
  - `test_changing_a_members_ministry`: director, then secretary → 200 and the new one; `null` clears it; audit `MEMBERSHIP_MINISTRY` with metadata `club_id`, `from`, `to` (slugs or null). Repeating the same value adds no audit row.
  - `test_who_may_change_it`: 403 for a plain member, an instructor of the club, another club's director, an administrator outside the scope; 200 for one inside it.
  - `test_change_refusals`: foreign ministry → 422 `ministry_not_in_club`; `{}` → 422; membership of another club → 404; ENDED → 409; **a minor waiting for consent → 404, the same answer as an unknown id**.
  - In `test_ministry_switcher.py`, `test_the_membership_ministry_is_the_default`: club `["adventurers", "master-guides"]`, membership `master-guides` → `active_ministry == "master-guides"`; a saved `adventurers` wins; after resetting it, the membership's again; with a membership ministry the club no longer has → the principal, `adventurers`.

- [ ] **Step 2: Run.** `PYTEST tests/test_membership_ministry.py tests/test_ministry_switcher.py -q` → the new ones FAIL.

- [ ] **Step 3: Implement.** One private helper in `memberships.py` sets `ministry_id`, `updated_at` and the `MEMBERSHIP_MINISTRY` audit row when the value changes; `decide_request` and `change_ministry` both use it. `decide_request` validates before it changes anything and ignores `ministry` when rejecting. The route's permission is `_club_for_manager`; there is no `can_grant_club_role` check, because a ministry gives no authority. The roster resolves the page's ministries with **one** `refs_by_id` call passed to `_member_row`. In `context_for`, load the active membership once and hand it to `_clubs`; its ministry counts only while it is in `available`. Update the module docstring's order: saved choice → membership → principal → `pathfinders`. The CSV export does not change.

- [ ] **Step 4: Run.** `PYTEST tests/test_membership_ministry.py tests/test_ministry_switcher.py tests/test_membership.py tests/test_join_requests.py tests/test_secretary.py tests/test_units.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(membresías): la dirección ve y corrige el ministerio de cada miembro`

---

### Task 6: `GET /sites/resolve` says the ministries and whether the club takes requests (C1)

**Files:**
- Modify: `backend/app/services/ministries.py`, `backend/app/services/ministry_context.py`, `backend/app/services/site_context.py` (`as_site_out`), `backend/app/routers/sites.py` (`resolve_site`), `backend/app/schemas/club_site.py` (`ClubSiteOut`)
- Test: `backend/tests/test_site_resolve.py`

**Interfaces:**
- Produces: `ministries.ORDER` and `ministries.sorted_refs(refs: list[MinistryRef]) -> list[MinistryRef]`, moved from `ministry_context` (`_sorted`), which now imports them; `ClubSiteOut.ministries: list[MinistryRef]`, `ClubSiteOut.accepts_requests: bool`; `as_site_out(resolved, *, requested_host, ministry, ministries: list[MinistryRef], preview)`.

- [ ] **Step 1: Write the failing tests.** Add `ministries` and `accepts_requests` to `BODY_FIELDS`, then:

  - `test_sorted_refs`: a pure test with six refs in any order → `pathfinders, adventurers, master-guides, youth`, then the unknown ones by name.
  - `test_ministries_and_requests`: club with `master-guides` as principal, plus `pathfinders` and `adventurers` → slugs in the order `pathfinders, adventurers, master-guides`; `ministry.slug` is still the principal; `accepts_requests` is true. A club without ministries → `[]`.
  - `test_the_version_follows_them`: closing requests changes `version` and the `ETag`, and so does adding a ministry; with the old `If-None-Match` the answer is 200.
  - `test_a_pending_club_takes_no_requests`: club `pending` with a live site → `accepts_requests` false.

- [ ] **Step 2: Run.** `PYTEST tests/test_site_resolve.py -q` → the new ones and the exact-keys ones FAIL.
- [ ] **Step 3: Implement.** `accepts_requests` = `club.status == "active" and memberships.accepts_requests(club)`: a site also resolves for a pending club, and there a request would be 404. `version_of` hashes the whole answer already: do not touch it. Get both values from one `ministries.list_of` call (its first item is the principal).
- [ ] **Step 4: Run.** `PYTEST tests/test_site_resolve.py tests/test_ministry_switcher.py tests/test_club_sites.py tests/test_site_emails.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(sitios): el sitio del club dice sus ministerios y si recibe solicitudes`

---

### Task 7: Organization nodes without a session, and the status document (C9)

**Files:**
- Modify: `backend/app/schemas/org.py` (`OrgNodeResponse`), `backend/app/routers/org.py` (`_out`, `_outs`, the four reads), `backend/tests/test_club_profile.py`, `docs/ESTADO.md`
- Test: `backend/tests/test_org_public_nodes.py`

**Interfaces:**
- Produces: `OrgNodeResponse.for_strangers(self) -> OrgNodeResponse`; `_out(db, node, *, anonymous: bool = False)`, `_outs(db, nodes, *, anonymous: bool = False)`.

**Closed whitelist of `metadata` keys: none needed.** Checked in the web app (`conquistadores-app`). Its only signed-out reader of these four routes is `lib/home-stats.ts` (`countAssociations`, for the home page), which counts rows. The other signed-out screens use other routes: `components/cq/association-picker.tsx` → `GET /org-nodes/search`; `components/cq/club-combobox.tsx` and `lib/api/club-lookup.ts` → `/org-nodes/clubs/lookup` and `/search`; the director's sign-up → `/director-requests/clubs`. `lib/api/public-relay.ts` relays only `lookup` and `search`, and the proxy `app/api/v1/[...path]/route.ts` answers 401 without a session to anything but `search`. The readers of `metadata` and `address` (`app/(app)/panel/_components/my-club.tsx`, `app/(app)/panel/club/page.tsx`, `app/dash/solicitudes/page.tsx`, `components/admin/clubs/*`) call with a token.

- [ ] **Step 1: Write the failing tests.** A club with `metadata_json` (including `profile.contact`), city, address, coordinates, `place_id`, `maps_url` and a ministry, under an association that also has `metadata_json` and coordinates.

  - `test_strangers_do_not_see_private_data`, parametrized over the four routes: for the club, `metadata == {}`, and `address`, `latitude`, `longitude`, `location`, `place_id` and `maps_url` are present as keys and null; `name`, `city`, `ministry` and `logo_url` are intact; the contact and the address appear nowhere in `response.text`.
  - `test_other_nodes_keep_their_place`: the association → `metadata == {}`, coordinates intact.
  - `test_a_session_sees_what_it_saw`, parametrized over the four routes: any signed-in account gets the full values.
  - `test_a_ministry_declared_only_in_metadata_still_shows`: club with a NULL column and `metadata_json.ministry` → `ministry.slug` is right without a session.

- [ ] **Step 2: Run.** `PYTEST tests/test_org_public_nodes.py -q` → FAIL.
- [ ] **Step 3: Implement.** `for_strangers` returns a `model_copy` with those fields replaced (`type == "CLUB"` for the last six). The four reads pass `anonymous=viewer is None`; every other caller keeps the default. In `tests/test_club_profile.py`, the read that checks the address of the club `direccion` (~line 366) has no session: give it `world["assoc_admin"]["headers"]`. Weaken no other assertion.
- [ ] **Step 4: Update `docs/ESTADO.md`** (Spanish): a new section «Entrada al club — backend implementado y probado en local, sin desplegar» after «Hoja completa de la reunión», with:
  - **Qué hay:** one line per contract item C1–C9, with links to the spec and to this plan.
  - **Orden de publicación:** (1) after 036 and 037, apply `backend/migrations/038_membership_ministry.sql` with `SET lock_timeout = '5s'` (short exclusive lock on `club_memberships`); (2) deploy the API: without 038, every read of memberships fails; (3) the web app; (4) the event nodes, after the cloud: the manual sync compares the columns of `club_memberships` and stops with `SchemaMismatch` until the node has 038.
  - **Vuelta atrás:** previous code first, then drop the table and the two columns.
  - **Decisiones tomadas al construir:** a request without the key `ministry` is accepted from the previous app; `already_member` also covers another club; a ministry the club dropped leaves the request without one; intents over 30 days are purged by later sign-ups.
  - **Queda fuera:** public club page, invitations with a ministry, a minor registered by the guardian without an e-mail, units per ministry, a ministry column in the CSV; «aprobar todas» admits as a member someone who asked to serve.
- [ ] **Step 5: Run.** `PYTEST tests/test_org_public_nodes.py tests/test_org.py tests/test_club_profile.py tests/test_club_signup.py tests/test_club_ministry.py tests/test_admin_clubs.py -q` → PASS. Then the full suite, `PYTEST -q`: only `test_boot` and the intermittent tests already listed in `docs/ESTADO.md` may fail.
- [ ] **Step 6: Commit.** `fix(organización): sin sesión, los clubes no enseñan dirección ni datos internos`, and the document apart: `docs(estado): entrada al club, migración 038 y orden de publicación`

## Spec coverage

| Spec | Task |
| --- | --- |
| Datos, D1 | 1 |
| C4, C5, D2, D3 | 2 |
| C2, D5 | 3 |
| C3, D4 | 4 |
| C6, C7, C8, D6 | 5 |
| C1 | 6 |
| C9, D7, «Orden de publicación» | 7 |
