# Carpeta de la clase (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que el consejero lea y dictamine la carpeta de clase de los miembros de sus unidades, que la carpeta se descargue en un PDF, que la clase salga entre las carpetas y que todo cambio llegue en vivo a quien le toca.

**Architecture:** Una función nueva de `rbac.py`, `can_follow_class`, abre UNA inscripción de clase al consejero, sin tocar `can_review` ni `can_view_portfolio`. El PDF se dibuja en un hilo con las piezas de `honor_sheet.py`, bajando las fotos de R2 de una en una. El canal en vivo es un repartidor en memoria: el servicio anota el cambio en la sesión de SQLAlchemy y un gancho lo publica solo si la transacción se confirma.

**Tech Stack:** FastAPI, SQLAlchemy 2 async + asyncpg, PostgreSQL, Pydantic 2, ReportLab, Pillow, boto3 (R2), PyJWT, pytest + pytest-asyncio + httpx + pypdf. Ninguna dependencia nueva.

**Spec:** `docs/superpowers/specs/2026-12-30-carpeta-de-la-clase-design.md`: D1, D2, D3, D5 a D8 y «Contrato entre el API y la web». Vive en el repositorio de la app web, en esa misma ruta; la tarea 4 la copia a este. D4 («La web») es de otro plan: no se construye aquí.

## Global Constraints

- El código vive en `backend/`; los comandos se ejecutan desde `backend/`. `PYTEST` significa `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas .venv/bin/python -m pytest`: escríbelo entero en la terminal.
- Sin la base local las pruebas se SALTAN (`requires_db`): una corrida con pruebas saltadas no cuenta como verde. No arranques contenedores: para y pregunta. En la corrida completa, `tests/test_boot.py::test_boots_with_only_database_url` falla en local por su entorno: se excluye con `--deselect`.
- Sin migración (D5). No crear ninguna, tampoco 032 ni 033.
- Los nombres del contrato son literales: `include=classes`, `kind` (`"honor"`/`"class"`), `program` (`{id, slug, name, ministry, image_url}`), `can_view_portfolio`, `can_reopen`, `folder.pdf`, `photos`, `locale`, `ticket`, `expires_in`, `stream_url`, `event: change`, `event: bye`; códigos `reopen_not_allowed` (403), `folder_not_available` (404), `too_many_connections` (429), como texto simple en `detail`.
- `can_review`, `can_bulk_sign`, `can_view_portfolio`, `can_issue`, `CLUB_REVIEW_ROLES` y `MEMBER_VIEW_ROLES` no cambian. **`can_view_portfolio` llama a `can_review`**: meter ahí al consejero le abriría el portafolio entero. Su alcance es una función propia que usan `can_view_enrollment`, el dictamen, la cola y el aviso.
- El API nuevo no cambia nada de lo que pide la web publicada. Una prueba existente solo se modifica si la decisión del diseño que la contradice se cita en el commit.
- Todo archivo pasa por R2; el PDF no se guarda en ningún sitio. Ninguna prueba toca la red.
- El servidor es un solo proceso de uvicorn con poca memoria y pocas conexiones a la base: ni el PDF ni el canal retienen una conexión mientras trabajan o esperan.
- El repositorio es PÚBLICO: ni nombres de personas, ni correos, ni rutas de una máquina, ni datos privados en código, pruebas, documentos o commits. Los correos de prueba salen de `factory.email(...)`.
- Router delgado, reglas en el servicio, permisos solo en `rbac.py`, modelos de respuesta cerrados. Código y comentarios en inglés; commits en español, `feat(carpeta): …`, con la línea de atribución de la sesión.
- Nunca `rm -r`, `rsync --delete`, `find -delete`, `git clean -x` ni otro borrado masivo; nunca una ruta hecha con una variable que pueda estar vacía; nunca algo destructivo tras `;`. No leer ni imprimir ningún `.env*`.

## Review Focus

1. **El miembro cambia de unidad, o el consejero deja la suya, con la carpeta abierta.** La siguiente lectura o firma responde 403: la unidad se mira en cada petición. → Tarea 1, `test_the_unit_of_today_decides`.
2. **Una foto enorme, rota o borrada del almacén.** Deja su recuadro y el PDF sale; una imagen de cientos de megapíxeles no se decodifica. → Tarea 3, `test_shrink_photo`, `test_a_failed_photo_leaves_a_placeholder`.
3. **El almacén no contesta.** Hay un tiempo máximo para todas las fotos juntas; pasado ese tiempo se cuentan sin imagen y el PDF sale. → Tarea 3, `test_the_reader_stops_at_its_budget`.
4. **Un niño escribe con emojis, o una respuesta de 2 000 caracteres.** El texto sigue en la página siguiente y lo que la letra no tiene se omite, sin cuadros negros. → Tarea 3, `test_long_answers_and_emojis`.
5. **Un teléfono que desaparece justo al conectarse.** Su plaza de las cinco se libera aunque el flujo no llegara a empezar. → Tarea 4, `test_a_client_that_vanishes_frees_its_place`.

## File Structure

| Archivo | Responsabilidad |
| --- | --- |
| `backend/app/rbac.py` | `can_follow_class` (una inscripción) y `followed_classes` (la misma regla en SQL) |
| `backend/app/people.py` | `minor_condition`: `is_minor_user` en SQL |
| `backend/app/services/portfolio.py` | Dictamen y cola con el consejero; anota los cambios en vivo |
| `backend/app/services/notifications.py` | El aviso en la campana del consejero |
| `backend/app/services/evidence_albums.py`, `backend/app/schemas/portfolio.py` | Carpetas de clase |
| `backend/app/services/private_storage.py`, `storage.py` | Lectura desde el servidor, con tiempos cortos |
| `backend/app/services/class_folder.py` (nuevo) | Datos de la carpeta, fotos (reducir, presupuesto), una carpeta a la vez |
| `backend/app/services/class_folder_pdf.py` (nuevo) | Solo dibujo: `FolderData` → bytes |
| `backend/app/services/live.py` (nuevo) | Repartidor, temas, anotación, gancho de commit, generador SSE |
| `backend/app/routers/live.py` (nuevo) | Pase, flujo y su CORS |
| `backend/app/security.py`, `rate_limit.py`, `main.py`, `backend/Dockerfile` | Pase firmado, límite por persona, registro, cierre ordenado |
| `backend/tests/folder_helpers.py` (nuevo) | `class_world`, `enroll_class`, `FolderR2`, `add_photo` |

---

### Task 1: El alcance del consejero (D1, D8)

**Files:**
- Create: `backend/tests/folder_helpers.py`
- Modify: `backend/app/schemas/portfolio.py` (`RequirementOut` 206, `Permissions` 230), `backend/tests/test_portfolio.py` (líneas 233 y 425), `backend/app/rbac.py` (`can_view_enrollment`, línea 628; funciones nuevas tras `can_bulk_sign`, línea 977), `backend/app/people.py`, `backend/app/services/portfolio.py` (`_detail` 545, `_reviewer_scope` 933, `review_queue` 972, `review_requirement` 1044), `backend/app/services/notifications.py` (`queue_pending_reviews` 1043)
- Test: `backend/tests/test_class_folder_access.py`

**Interfaces:**
- Consumes: `rbac.led_unit_ids`, `member_club`, `may_handle_minors`, `_covers_member`, `can_review`; `reach.reach_of`, `Reach.where_person`; `notifications.stage_inbox`, `portfolio_path`; en pruebas `reach_helpers.world`, `into_unit`, `test_club_classes._program`, `test_portfolio._submit/_review/_enroll/_honor/_add_evidence/r2`.
- Produces:
  - `people.minor_condition(today: date | None = None) -> ColumnElement[bool]` sobre `User`: `is_minor` o nacido después del día de hoy hace 18 años (si hoy es 29 de febrero y aquel año no lo tuvo, el 28).
  - `async rbac.can_follow_class(db, actor: User, enrollment: HonorEnrollment) -> bool`: las condiciones de D1, todas: `program_id` no nulo y `mode == "CLUB"`; no es la suya; el club activo del miembro es el del actor; la `unit_id` de la membresía ACTIVE del miembro **hoy** está en `led_unit_ids(actor, club)`; menor → `may_handle_minors(actor)`; `_covers_member`.
  - `async rbac.followed_classes(db, actor: User, club: Organization) -> ColumnElement[bool] | None`: la misma regla como condición sobre `HonorEnrollment` unido a `User`; `None` si no dirige ninguna unidad. Usa un alias de `ClubMembership`.
  - `portfolio.REOPEN_NOT_ALLOWED = "reopen_not_allowed"`.
  - `Permissions.can_view_portfolio: bool` y `RequirementOut.can_reopen: bool = False` (el de `schemas/portfolio.py`, no el de `schemas/honor.py`).
  - `portfolio.may_reopen(actor: User, enrollment: HonorEnrollment, progress: RequirementProgress, *, reviews: bool, follows: bool, course_reviewer: bool) -> bool`: pura, sin consultas. La usan `_detail` (cada requisito) y `review_requirement`, para que el botón y la respuesta no se contradigan. `reviews` = `can_review`; `follows` = `can_follow_class`; `course_reviewer` = `is_master` o `is_course_instructor`. Los tres se calculan una vez por petición.
  - `async notifications.counselor_pending_reviews(db, counselor: User, club: Organization) -> int`.
  - `tests/folder_helpers.py`: `async class_world(factory, label) -> dict`, `async enroll_class(client, user, program) -> dict` (POST con `program_id`, exige 201, devuelve el detalle).

`class_world` es `reach_helpers.world(factory, label, association)` y añade:

| Clave | Qué |
| --- | --- |
| `admin` | ADMIN_ASSOCIATION de `association` |
| `cou_p` | COUNSELOR de `pathfinders` que dirige `up` |
| `guardian`, `waiting` | PARENT_GUARDIAN de `a1`: consentimiento APPROVED y PENDING. `a1` queda con `is_minor = true` |
| `program` | `_program(factory, f"{label}-clase", sections=(("a", 3), ("b", 1)), evidence_positions=(3,), ministry="adventurers")` |
| `issuer_code` | código de una organización emisora, como en `test_club_classes.world` |

Reglas:

| Dónde | Qué cambia |
| --- | --- |
| `can_view_enrollment` | tercera vía: `or await can_follow_class(...)`. Con eso pasan el detalle, `/evidence` y `/evidences/{id}/url` |
| `_detail` | `permissions.can_review = can_review or can_follow_class`; `can_issue` igual que hoy; `can_view_portfolio = rbac.can_view_portfolio(actor, dueño)`; `can_reopen` de cada requisito = `may_reopen(...)` |
| `may_reopen` | falso si el requisito no está COMPLETE o la inscripción está congelada. Con `reviews`: cierto en CLUB (la regla de hoy, también lo que se cumplió solo); en COURSE, solo quien lo firmó o `course_reviewer`. Solo con `follows`: `reviewed_by_id == actor.id`. Sin ninguna, falso |
| `review_requirement` | entra quien tenga una de las dos. Con `can_review`, todo como hoy. Solo con `can_follow_class`: reabrir sin `may_reopen` es 403 `reopen_not_allowed`. En COURSE, el 409 de hoy no cambia. Una inscripción congelada sigue siendo 409 antes que eso |
| `_reviewer_scope` | brazo nuevo, solo si `club` es `None` (no es revisor del club): `followed_classes(actor, member_club(actor))` |
| Quien dirige una unidad | lo decide `club_units.counselor_id`, no el rol, como en la firma en bloque: una secretaría que dirige una unidad es su consejera; una que no, no ve nada |

El aviso, al final de `queue_pending_reviews` y sin cambiar lo que devuelve: si la inscripción es de clase, a la persona que dirige la unidad del miembro, si `can_follow_class` y **no** `can_review` (esa ya recibe el del club). `stage_inbox(kind=PENDING_REVIEWS, data={"club": club.name, "pending": n}, count=n, link=portfolio_path(enrollment.id), entity_type=ORGANIZATION, entity_id=club.id)` con `n = counselor_pending_reviews(...)`; nada si `n == 0`. Un solo aviso sin leer por consejero, que lleva a la última carpeta enviada. Sin `stage_log` ni correo.

- [ ] **Step 1: Write the failing tests** (`factory = module_factory("folderaccess")`, `requires_db`).

```python
ENROLLMENTS, QUEUE = "/api/v1/portfolio/enrollments", "/api/v1/portfolio/review/queue"

async def _reads(client, viewer, enrollment_id, evidence_id) -> set[int]:
    paths = (f"{ENROLLMENTS}/{enrollment_id}", f"{ENROLLMENTS}/{enrollment_id}/evidence",
             f"/api/v1/portfolio/evidences/{evidence_id}/url")
    headers = viewer["headers"] if viewer else None
    return {(await client.get(path, headers=headers)).status_code for path in paths}

async def test_who_reads_a_class_folder(client, factory, r2):
    w = await class_world(factory, "reads")
    card = await enroll_class(client, w["a1"], w["program"])
    photo = await _add_evidence(client, r2, w["a1"], card["id"], 1)
    for key in ("a1", "guardian", "cou_a", "ins_a", "dir_a", "director", "admin"):
        assert await _reads(client, w[key], card["id"], photo["id"]) == {200}, key
    for key in ("a2", "waiting", "cou_p", "sec_a", "x1"):
        assert await _reads(client, w[key], card["id"], photo["id"]) == {403}, key
    assert await _reads(client, None, card["id"], photo["id"]) == {401}

async def test_who_gives_a_verdict(client, factory):
    w = await class_world(factory, "verdicts")
    card = await enroll_class(client, w["a1"], w["program"])
    assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
    for key in ("a1", "guardian", "a2", "cou_p", "sec_a", "admin", "x1"):
        assert (await _review(client, w[key], card["id"], 1)).status_code == 403, key
    back = await _review(client, w["cou_a"], card["id"], 1, "INCOMPLETE", "Falta la fecha")
    assert back.status_code == 200
    assert back.json()["permissions"] == {"is_owner": False, "can_review": True, "can_issue": False,
                                          "can_view_portfolio": False}
    mine = (await client.get(f"{ENROLLMENTS}/{card['id']}", headers=w["a1"]["headers"])).json()
    assert mine["requirements"][0]["review_note"] == "Falta la fecha"
    assert (await _review(client, w["cou_a"], card["id"], 1, "INCOMPLETE")).status_code == 422
    for key in ("cou_a", "ins_a", "dir_a"):
        assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
        assert (await _review(client, w[key], card["id"], 1)).status_code == 200, key
        assert (await _review(client, w["director"], card["id"], 1, "INCOMPLETE", "x")).status_code == 200

async def test_a_counselor_reopens_only_what_they_signed(client, factory):
    w = await class_world(factory, "reopen")
    card = await enroll_class(client, w["a1"], w["program"])
    for position, signer in ((1, "cou_a"), (2, "director")):
        assert (await _submit(client, w["a1"], card["id"], position)).status_code == 200
        assert (await _review(client, w[signer], card["id"], position)).status_code == 200
    # position 4 completed itself: no reviewer
    await execute("UPDATE requirement_progress SET status = 'COMPLETE', completed_via = 'HOURS'"
                  " WHERE enrollment_id = :e AND requirement_position = 4", e=uuid.UUID(card["id"]))
    # positions 1-4: signed by the counselor, by the director, still pending, completed itself
    for key, expected in (("cou_a", [True, False, False, False]), ("ins_a", [True, True, False, True]),
                          ("director", [True, True, False, True]), ("a1", [False] * 4),
                          ("guardian", [False] * 4), ("admin", [False] * 4)):
        seen = (await client.get(f"{ENROLLMENTS}/{card['id']}", headers=w[key]["headers"])).json()
        assert [r["can_reopen"] for r in seen["requirements"]] == expected, key
    assert (await _review(client, w["cou_a"], card["id"], 1, "INCOMPLETE", "x")).status_code == 200
    for position in (2, 4):
        denied = await _review(client, w["cou_a"], card["id"], position, "INCOMPLETE", "x")
        assert (denied.status_code, denied.json()["detail"]) == (403, "reopen_not_allowed")
    assert (await _review(client, w["ins_a"], card["id"], 2, "INCOMPLETE", "x")).status_code == 200
```

  Las demás, con estas aserciones exactas:
  - `test_the_rest_of_the_portfolio_stays_closed`: `a1` tiene además una especialidad con un requisito enviado. Como `cou_a`: detalle de la clase → 200 y, aun así, `GET /portfolio/users/{a1}` → 403 (la ruta del portafolio de una persona; antes y después de que `cou_a` firme un requisito); detalle y dictamen de la especialidad → 403; `GET /portfolio/albums?user_id={a1}` → 404; `POST …/{clase}/certificate` → 403; `POST /clubs/{club}/classes/{program}/invest` → 403.
  - `test_who_may_open_the_whole_portfolio`: `permissions.can_view_portfolio` en la clase de `a1` es falso para `cou_a` y cierto para `a1`, `guardian`, `ins_a`, `dir_a`, `director` y `admin`; para cada uno coincide con que `GET /portfolio/users/{a1}` responda 200.
  - `test_nobody_reopens_a_frozen_folder`: con la inscripción en CERTIFIED, `can_reopen` es falso en todos los requisitos también para `director`, y el dictamen responde 409.
  - `test_may_reopen_in_a_course` (sin base de datos, objetos sin guardar): en modo COURSE y COMPLETE, un revisor del club que no lo firmó → falso; quien lo firmó → cierto; `course_reviewer=True` → cierto.
  - `test_nobody_signs_their_own_folder`: `into_unit(cou_a, ua)`, `cou_a` se inscribe y envía → su `permissions` es `{"is_owner": True, "can_review": False, "can_issue": False, "can_view_portfolio": True}`, su dictamen es 403 y su cola no la trae.
  - `test_a_minor_needs_the_church_letter`: `LEADER_VERIFICATION_ENFORCED_FROM` = ayer; `a2` (adulto) entra en `ua`. Sin carta, `cou_a` recibe 403 al leer y al dictaminar `a1`, 200 en `a2`, y su cola solo trae `a2`; con `child_protection_completed = true` y `leader_verified_until` mañana, 200 en los dos y la cola trae ambos.
  - `test_the_unit_of_today_decides`: `cou_a` lee (200); `a1` pasa a `u0` → 403 al leer y al firmar; vuelve a `ua` → 200; `counselor_id = NULL` en `ua` → 403.
  - `test_whoever_leads_the_unit_is_its_counselor`: `sec_a` puesta como `counselor_id` de `ua` → 200 al leer y al dictaminar; un INSTRUCTOR sin verificar en ese puesto, también.
  - `test_the_queue_of_a_counselor`: con una clase y una especialidad enviadas por `a1`, una clase por `a2` (sin unidad) y otra por `p1`: `GET QUEUE` como `cou_a` da exactamente la clase de `a1`; como `cou_p`, la de `p1`; `sec_a` → 403 con el texto de hoy; `director` → las cuatro. Con la clase de `a1` READY, `?status=READY` como `cou_a` → una fila con `can_issue is False`.
  - `test_the_condition_and_the_function_agree`: para `cou_a`, `cou_p`, `sec_a` y `director` sobre todas las inscripciones del mundo, los ids que devuelve `followed_classes` son los de `can_follow_class`.
  - `test_minor_condition_is_is_minor_user`: para cumpleaños de ayer, hoy y mañana hace 18 años, sin fecha, `is_minor` marcado, y hoy = 29 de febrero de 2028, la condición SQL y `is_minor_user(user, today)` coinciden.
  - `test_the_counselor_hears_in_the_bell_only` (con `mails` de `test_notifications`): `a1` envía dos requisitos → `cou_a` tiene UN aviso sin leer con `kind == "PENDING_REVIEWS"`, `count == 2`, `data == {"club": <club>, "pending": 2}`, `link == f"/portfolio/enrollments/{id}"`; `cou_p` ninguno; ninguna fila de `notification_log` ni correo a `cou_a`. La dirección recibe su correo, su cuenta y `link == "/panel"` como hoy. Una especialidad de `a1` no avisa a `cou_a`. Si quien dirige `ua` es `ins_a`, tiene un solo aviso, el del club.

- [ ] **Step 2: Run them.** `PYTEST tests/test_class_folder_access.py -q` → FAIL (403 donde se espera 200).
- [ ] **Step 3: Implement** `minor_condition`, `can_follow_class`, `followed_classes`, `may_reopen` y los dos campos nuevos, y conéctalos según la tabla. En `test_portfolio.py`, las dos comparaciones exactas de `permissions` ganan `"can_view_portfolio": True` (lo pide el contrato); nada más cambia en ese archivo.
- [ ] **Step 4: Implement** `counselor_pending_reviews` y el aviso.
- [ ] **Step 5: Run.** `PYTEST tests/test_class_folder_access.py tests/test_portfolio.py tests/test_club_classes.py tests/test_notifications.py tests/test_ministry_notices.py tests/test_reach_person.py tests/test_leader_verification.py tests/test_evidence_albums.py -q` → PASS, ninguna saltada.
- [ ] **Step 6: Commit.** `feat(carpeta): el consejero lee y dictamina las clases de sus unidades`

---

### Task 2: La clase entre las carpetas (D3)

**Files:**
- Modify: `backend/app/schemas/portfolio.py` (tras `EvidenceAlbum`), `backend/app/services/evidence_albums.py` (`albums_of` y la cabecera del módulo), `backend/app/routers/portfolio.py` (`evidence_album_list`, línea 163)
- Test: `backend/tests/test_class_albums.py`

**Interfaces:**
- Consumes: `programs.program_refs(db, enrollments) -> dict[UUID, ProgramRef]`; `class_world`, `enroll_class` (tarea 1).
- Produces:
  - `AlbumProgram(id: str, slug: str, name: str, ministry: str | None, image_url: str | None)`; `ministry` es el slug, y los cinco valores son los de `ProgramRef` (que además trae `kind`: aquí no se copia, para no confundirlo con el de la carpeta).
  - `EvidenceFolder(EvidenceAlbum)`: `kind: Literal["honor", "class"]`, `honor: AlbumHonor | None`, `program: AlbumProgram | None`. `EvidenceAlbum` no cambia.
  - `async albums_of(db, actor, user_id, *, classes: bool = False) -> list[EvidenceAlbum]`.
  - `GET /portfolio/albums`: `include: Literal["classes"] | None = Query(None)`, `response_model=list[EvidenceFolder] | list[EvidenceAlbum]`, en ese orden: FastAPI valida diccionarios contra la unión, y sin `kind` solo encaja el segundo.

Sin `include`, la consulta conserva su `join` con `Honor`; con él pasa a `outerjoin`. Mismo orden (`updated_at` descendente), mismo tope y mismos permisos: que las clases salgan primero es cosa de la web.

- [ ] **Step 1: Write the failing tests** (fixture `r2` de `tests/test_evidence_albums.py`).

```python
OLD_KEYS = {"enrollment_id", "honor", "status", "requirements_total", "requirements_done",
            "evidence_count", "latest", "certificate", "updated_at"}

async def test_the_default_answer_is_the_one_of_today(client, factory, r2):
    w = await class_world(factory, "default")
    honor = await _enroll(client, w["a1"], await _honor(factory, "nudos"))
    await enroll_class(client, w["a1"], w["program"])
    [album] = (await client.get(ALBUMS, headers=w["a1"]["headers"])).json()
    assert album["enrollment_id"] == honor["id"] and set(album) == OLD_KEYS

async def test_classes_join_the_folders(client, factory, r2):
    w = await class_world(factory, "joined")
    honor = await _enroll(client, w["a1"], await _honor(factory, "fogatas"))
    card = await enroll_class(client, w["a1"], w["program"])
    photo = await _add_evidence(client, r2, w["a1"], card["id"], 1)
    response = await client.get(ALBUMS, params={"include": "classes"}, headers=w["a1"]["headers"])
    assert response.headers["cache-control"] == "no-store"
    folders = {f["enrollment_id"]: f for f in response.json()}
    assert set(folders) == {honor["id"], card["id"]}
    assert all(set(f) == OLD_KEYS | {"kind", "program"} for f in folders.values())
    mine, other = folders[card["id"]], folders[honor["id"]]
    assert (mine["kind"], mine["honor"]) == ("class", None)
    assert mine["program"] == {"id": w["program"]["id"], "slug": w["program"]["slug"],
                               "name": w["program"]["name"], "ministry": "adventurers", "image_url": None}
    assert (mine["requirements_total"], mine["requirements_done"], mine["evidence_count"]) == (4, 0, 1)
    assert [p["id"] for p in mine["latest"]] == [photo["id"]]
    assert (other["kind"], other["program"]) == ("honor", None) and other["honor"]["id"]
```

  - `test_include_accepts_only_classes`: `include=todo` → 422; una persona sin inscripciones con `include=classes` → `[]`.
  - `test_who_sees_the_class_folders_of_another`: con `include=classes&user_id={a1}`: `guardian`, `ins_a`, `dir_a` → 200 con la clase; `cou_a`, `cou_p`, `sec_a`, `a2` → 404.
  - `test_a_withdrawn_class_is_not_a_folder`: tras `DELETE` de la inscripción → `[]`.
  - `test_the_folders_cost_the_same_queries`: con una clase y con tres, todas en español, el mismo número de consultas.

- [ ] **Step 2: Run them.** `PYTEST tests/test_class_albums.py -q` → FAIL (`kind` no existe).
- [ ] **Step 3: Implement** los modelos, `albums_of` y el parámetro.
- [ ] **Step 4: Run.** `PYTEST tests/test_class_albums.py tests/test_evidence_albums.py -q` → PASS; `test_evidence_albums.py` sin modificar.
- [ ] **Step 5: Commit.** `feat(carpeta): las clases entre las carpetas del portafolio`

---

### Task 3: La carpeta en PDF (D2, D7)

**Files:**
- Create: `backend/app/services/class_folder.py`, `backend/app/services/class_folder_pdf.py`
- Modify: `backend/app/services/storage.py` (`get_client`, línea 140), `backend/app/services/private_storage.py`, `backend/app/rate_limit.py`, `backend/app/routers/portfolio.py`, `backend/tests/folder_helpers.py`, `docs/RATE_LIMITS.md`
- Test: `backend/tests/test_class_folder_pdf.py`, `backend/tests/test_private_storage.py`

**Interfaces:**
- Consumes: `portfolio.get_detail(db, actor, enrollment_id) -> EnrollmentDetail` (aplica el permiso de lectura, 403/404); de `honor_sheet`: `_SheetRenderer` (`new_page`, `ensure`, `text`, `pill`), `_NumberedCanvas`, `sheet_fonts`, `wrap`, `ellipsize`, `clean_text`, colores; `text.slugify`.
- Produces:
  - `storage.get_reader_client()`: como `get_client`, en caché aparte, con `connect_timeout=3`, `read_timeout=8` y un solo intento. El cliente de hoy espera hasta 60 segundos y reintenta.
  - `private_storage.get_reader()` (las pruebas lo sustituyen) y `private_storage.get_object(key: str, limit: int) -> bytes`: bloqueante; `PrivateStorageError` si falta, no contesta o pesa más de `limit` (lee `limit + 1` bytes como mucho).
  - `rate_limit.PersonLimit(KeyedLimit)` con `hit(user_id) -> None`; `FOLDER_PDF_LIMIT = PersonLimit("folder-pdf", "10/hour")`.
  - `class_folder.py`:
    - `PHOTO_MAX_PX = 1000`, `PHOTO_JPEG_QUALITY = 72`, `PHOTO_MAX_PIXELS = 24_000_000`, `MAX_PHOTOS = 200`, `PHOTOS_PER_REQUIREMENT = 6`, `PHOTO_BUDGET_SECONDS = 45.0`, `FOLDER_NOT_AVAILABLE = "folder_not_available"`.
    - Dataclasses congeladas: `FolderPhoto(storage_key, caption, taken_on, place)`; `FolderRequirement(label, description, status, signed_by, signed_on, note, review_note, hours: tuple[float, float] | None, satisfied_by: str | None, completed_via, photos: tuple[FolderPhoto, ...], documents: tuple[str, ...])`; `FolderSection(name, requirements)`; `FolderData(language, club, member, class_name, ministry, unit, started_on, complete, total, invested_on, generated_on, sections, with_photos)`.
    - `async load_folder(db, actor: User, enrollment_id: uuid.UUID, *, locale: str | None, photos: bool) -> FolderData`
    - `shrink_photo(raw: bytes) -> bytes` (JPEG RGB; `ValueError` si no es una imagen o es demasiado grande)
    - `class PhotoReader(read=private_storage.get_object, clock=time.monotonic)`: `__call__(key: str) -> bytes | None` (None = no se pudo) y `exhausted: bool` (200 fotos pedidas, o 45 s desde la primera).
    - `async build_folder(db, data: FolderData) -> bytes`; `folder_filename(data: FolderData) -> str`.
  - `class_folder_pdf.render_folder_pdf(data: FolderData, photos: PhotoReader) -> bytes`: síncrona, sin base de datos.
  - En `folder_helpers`: `FolderR2(FakePrivateR2)` con `bodies: dict[str, bytes]`, `reads: list[str]` y `get_object(Bucket, Key)`; fixture `folder_r2` que sustituye `get_client` y `get_reader`; `jpeg(width, height) -> bytes`; `async add_photo(client, r2, user, enrollment_id, position, raw, **meta) -> dict`.

Decisiones:

| Tema | Decisión |
| --- | --- |
| Orden de respuestas | 401 sin sesión, 403 de `get_detail`, 404 `folder_not_available` si `type != "program"`, 429, y después se arma |
| `photos` | booleano (`1`/`0`), por defecto sí. Con `0` no se lee nada del almacén; cada requisito dice «3 fotos en la plataforma» |
| Idioma | `locale` decide los rótulos del PDF (es, en, pt; otro → español; sin él, el de la inscripción). Los textos de la clase salen en el idioma de la inscripción, como en pantalla. `honor_sheet.LABELS` no tiene portugués: los rótulos y los meses son propios, en `class_folder_pdf.py` |
| Unidad | la de la membresía ACTIVE del miembro, si es del club de la carpeta; si no, no sale |
| Evidencias | las que enseña el álbum (`evidence_albums._shown_evidence`). Un PDF se nombra por su descripción o «Documento PDF» |
| Conexión a la base | `build_folder` hace `await db.rollback()` antes de esperar turno: nadie retiene una conexión mientras se bajan fotos |
| Memoria | un `asyncio.Semaphore(1)` del proceso: una carpeta a la vez; el dibujo entero en un `asyncio.to_thread`; dentro, cada foto se baja, reduce, dibuja y suelta antes de la siguiente |
| Reducir | `Image.open`, `draft("RGB", (1000, 1000))`, y **entonces** se comprueba `width * height <= PHOTO_MAX_PIXELS` antes de decodificar; orientación EXIF; transparencia sobre blanco; `thumbnail` |
| Lo que no se dibuja | falla una → recuadro «No se pudo cargar la foto». `exhausted` o más de `PHOTOS_PER_REQUIREMENT` → «2 más en la plataforma» |
| Letra | se quitan los caracteres que la fuente activa no tiene (Noto Sans por su tabla; Helvetica, si se usa, por cp1252). Los saltos de línea del miembro se respetan |
| Página | carta vertical; ninguna fila de fotos ni título de sección queda partido o solo al final. Pie: «adventist.club» y «3 / 12» |
| Cabeceras | `application/pdf`, `Cache-Control: no-store`, `Content-Disposition: attachment; filename="carpeta-<clase>-<nombre>.pdf"` con `slugify` (respaldos `clase` y `miembro`) |

- [ ] **Step 1: Write the failing tests: piezas sin base de datos.**

```python
def test_shrink_photo():
    small = Image.open(BytesIO(shrink_photo(jpeg(4000, 3000))))
    assert (small.format, small.mode, small.size) == ("JPEG", "RGB", (1000, 750))
    for raw in (b"not an image", _png(6000, 5000)):     # 30 MP, and PNG has no cheap draft
        with pytest.raises(ValueError):
            shrink_photo(raw)

def test_the_reader_stops_at_its_budget():
    now = [0.0]
    reader = PhotoReader(read=lambda key, limit: jpeg(40, 30), clock=lambda: now[0])
    assert reader("a") and not reader.exhausted
    now[0] = 45.1
    assert reader.exhausted

def test_the_reader_stops_at_200_and_survives_failures():
    def broken(key, limit):
        raise private_storage.PrivateStorageError("down")
    reader = PhotoReader(read=broken, clock=lambda: 0.0)
    assert [reader(str(n)) for n in range(200)] == [None] * 200 and reader.exhausted
```

  - `test_get_object_reads_the_private_bucket` (en `test_private_storage.py`): devuelve los bytes y pide `Bucket == "evidence-test"`; con `limit` un byte menor, con la clave ausente y sin almacén configurado, lanza (`PrivateStorageNotConfigured` en el último).
  - `test_long_answers_and_emojis`: `FolderData` a mano con una nota de 400 palabras numeradas `p0 … p399` y «Fuimos al río 😀 y volvimos»: el PDF tiene más de una página, el texto extraído con pypdf contiene cada `pN`, contiene «Fuimos al río» y «y volvimos», y no contiene `■`, `\x00` ni `😀`.
  - `test_labels_in_three_languages`: la misma carpeta en `es`, `en`, `pt` dice «Completo», «Complete», «Completo»; `fr` sale en español; ninguna lanza.

- [ ] **Step 2: Write the failing tests: el endpoint.**

```python
def _pdf(response) -> tuple[str, list]:
    assert response.status_code == 200, response.text
    pages = PdfReader(BytesIO(response.content)).pages
    return "\n".join(p.extract_text() for p in pages), [i for p in pages for i in p.images]

async def test_the_folder_carries_answer_photo_and_signature(client, factory, folder_r2):
    w = await class_world(factory, "content")
    card = await enroll_class(client, w["a1"], w["program"])
    await add_photo(client, folder_r2, w["a1"], card["id"], 1, jpeg(1600, 1200), caption="La fogata", place="Cola")
    await _add_evidence(client, folder_r2, w["a1"], card["id"], 1, content_type="application/pdf", caption="Permiso")
    await _submit(client, w["a1"], card["id"], 1, member_note="Aprendí tres nudos")
    await _review(client, w["cou_a"], card["id"], 1)
    await _submit(client, w["a1"], card["id"], 2, member_note="Otra")
    await _review(client, w["cou_a"], card["id"], 2, "INCOMPLETE", "Falta la fecha")
    response = await client.get(f"{ENROLLMENTS}/{card['id']}/folder.pdf", headers=w["a1"]["headers"])
    text, images = _pdf(response)
    for expected in ("Aprendí tres nudos", "La fogata", "Permiso", "Falta la fecha", "1 de 4", "Requisito 1",
                     "Sección a", "Sección b", "adventist.club"):
        assert expected in text, expected
    assert [image.image.size for image in images] == [(1000, 750)] and len(folder_r2.reads) == 1
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert re.fullmatch(r'attachment; filename="carpeta-[a-z0-9-]+\.pdf"', response.headers["content-disposition"])
```

  - En esa misma prueba, el nombre del miembro, el de la clase, el de la unidad y el de quien firmó están en el texto con los espacios normalizados (los nombres de prueba son largos y se parten en renglones).
  - `test_who_downloads_the_folder` (D8): `a1`, `guardian`, `cou_a`, `ins_a`, `dir_a`, `director`, `admin` → 200; `a2`, `waiting`, `cou_p`, `sec_a`, `x1` → 403; sin sesión → 401. Ninguna de las negadas lee del almacén.
  - `test_an_honor_has_no_folder`: su dueño → 404 `folder_not_available`; un extraño → 403; un id que no existe → 404 «Inscripción no encontrada».
  - `test_without_photos`: `photos=0` → `folder_r2.reads == []`, ninguna imagen, y «1 foto en la plataforma».
  - `test_a_failed_photo_leaves_a_placeholder`: tres fotos, una sin cuerpo en el almacén y otra con bytes que no son imagen → 200, una imagen y dos veces «No se pudo cargar la foto». Sin almacén configurado al descargar → 200 y tres recuadros.
  - `test_hours_and_linked_requirements`: una clase con un requisito de horas (`hours_positions=(1,)`) y 3 horas aprobadas dice «3 / 5»; un requisito con `satisfied_by_enrollment_id` de una especialidad certificada dice su nombre.
  - `test_the_database_is_free_while_the_folder_is_drawn`: `render_folder_pdf` sustituida por una que apunta `engine.pool.checkedout()` y devuelve `b"%PDF-"` → apuntó 0.
  - `test_one_folder_at_a_time`: dos descargas con `asyncio.gather` y una `render_folder_pdf` que cuenta cuántas están dentro (espera un `threading.Event` con `timeout=0.05`) → máximo 1, las dos 200.
  - `test_ten_downloads_an_hour_per_person` (límites encendidos como `limits_on` de `test_rate_limit.py`, `build_folder` sustituida): diez 200, la undécima 429 con `Retry-After`; `guardian` descarga la misma carpeta con 200; un 403 o un 404 no gastan.

- [ ] **Step 3: Run them.** `PYTEST tests/test_class_folder_pdf.py tests/test_private_storage.py -q` → FAIL (módulos inexistentes).
- [ ] **Step 4: Implement** la lectura del almacén y `PersonLimit`.
- [ ] **Step 5: Implement** `class_folder.py`.
- [ ] **Step 6: Implement** `class_folder_pdf.py`: un renderizador que hereda de `_SheetRenderer` con su propio `__init__` (sin `SheetData`) y su propio pie.
- [ ] **Step 7: Implement** `GET /enrollments/{enrollment_id}/folder.pdf` en `routers/portfolio.py`: `locale` con `LOCALE_PATTERN` y `max_length=35`, `photos: bool = True`.
- [ ] **Step 8: Run.** Mismo comando más `tests/test_rate_limit.py tests/test_honor_sheet.py` → PASS.
- [ ] **Step 9: Measure.** Con un guion en el directorio temporal de la sesión (no se guarda en el repositorio): `render_folder_pdf` con 60 fotos JPEG de 4000 × 3000 servidas de memoria; apunta segundos, tamaño del PDF y memoria máxima (`resource.getrusage`). Si tarda más de 5 s en local o sube más de 200 MB, pon `PHOTOS_PER_REQUIREMENT = 3` (la salida que da D2) y vuelve a medir. Las cifras van a `docs/ESTADO.md` en la tarea 4.
- [ ] **Step 10: Document the limit.** En la tabla de `docs/RATE_LIMITS.md`: `| (sin variable) | 10/hour | Por persona (id de la cuenta): GET /portfolio/enrollments/{id}/folder.pdf |`.
- [ ] **Step 11: Commit.** `feat(carpeta): la carpeta de la clase en PDF`

---

### Task 4: El canal en vivo (D6) y el estado

**Files:**
- Create: `backend/app/services/live.py`, `backend/app/routers/live.py`, `docs/superpowers/specs/2026-12-30-carpeta-de-la-clase-design.md` (copia)
- Modify: `backend/app/security.py` (tras `create_temp_mfa_token`), `backend/app/services/portfolio.py` (`_touch` 184, `add_evidence` 840, `recompute_ready` 1400), `backend/app/main.py`, `backend/Dockerfile`, `docs/ESTADO.md`
- Test: `backend/tests/test_live.py`

**Interfaces:**
- Consumes: `rbac.member_club`, `club_staff_in_good_standing`, `led_unit_ids`, `may_handle_minors`; `is_minor_user`; `db.SessionLocal`; `class_world`, `enroll_class`.
- Produces:
  - `security.TOKEN_LIVE = "live"`, `LIVE_TICKET_SECONDS = 60`, `create_live_ticket(user_id, *, lifetime: timedelta | None = None) -> str`.
  - `services/live.py`:
    - `HEARTBEAT_SECONDS = 20.0`, `LIFETIME_SECONDS = 600.0`, `MAX_CONNECTIONS = 5` (se leen al usarse: las pruebas los sustituyen).
    - `class TooManyConnections(Exception)`.
    - `class Subscription`: `user_id`, `topics: frozenset[str]`, `take() -> list[dict]` (vacía lo pendiente), `async wait(timeout: float) -> bool`. Lo pendiente se guarda por (kind, id) sin repetir: un cliente lento no acumula.
    - `class Broker`: `subscribe(user_id, topics) -> Subscription`, `unsubscribe(sub) -> None` (idempotente), `publish(topics, kind: str, entity_id) -> None` (una vez por conexión aunque coincidan varios temas), `connections(user_id) -> int`. Instancia del proceso: `broker`.
    - `async topics_for(db, user: User) -> frozenset[str]`; `async stage_enrollment(db, enrollment: HonorEnrollment) -> None`; `async events(sub: Subscription) -> AsyncIterator[bytes]`.
  - `routers/live.py`: `router` (prefijo `/api/v1/live`), `STREAM_PATH = "/api/v1/live/stream"`, `class LiveTicket(ticket: str, expires_in: int, stream_url: str)`, `class LiveStream(StreamingResponse)`, `class AppCORS(CORSMiddleware)`.

Temas de una conexión, calculados al abrirla:

| Tema | Quién |
| --- | --- |
| `user:<propio>` | todos |
| `user:<hijo>` | tutela APPROVED sobre un menor (o sin fecha de nacimiento), la regla de `can_view_portfolio` |
| `unit:<id>` | cada unidad de `led_unit_ids`, si `may_handle_minors` |
| `club:<id>` | `club_staff_in_good_standing` (dirección o instructor verificado) y `may_handle_minors` |

La jerarquía y la secretaría solo tienen el suyo. Quien no puede tratar con menores no recibe unidad ni club: la pantalla se actualiza por el respaldo de la web.

A dónde va un cambio: `user:<dueño>` y `club:<su club de hoy>`; y `unit:<su unidad>` solo si es una clase en modo CLUB, porque el consejero no lee especialidades.

Decisiones:

- **Anotar.** `stage_enrollment` calcula los temas (necesita la base, así que va antes del commit) y los guarda en `db.sync_session.info`, una vez por inscripción. Se llama en `_touch(db, enrollment, *, announce: bool = True)` y en `recompute_ready`. Así quedan cubiertos guardar, enviar, evidencias, dictamen, firma en bloque, investidura, la especialidad elegida para un hueco y las clases que se completan solas. `add_evidence` pasa `announce=False`: reservar una subida todavía no cambia nada.
- **Publicar.** `event.listens_for(sqlalchemy.orm.Session, "after_commit")` publica y vacía; `"after_rollback"` vacía. **Los dos eventos saltan también con los puntos de guardado** (`begin_nested`, que usa la inscripción en grupo): si `session.in_nested_transaction()`, no hacen nada.
- **El flujo no usa `Depends(get_db)`**: la dependencia vive hasta que termina la respuesta y diez minutos por persona agotarían las conexiones. Abre `SessionLocal()`, carga la cuenta y los temas, y la cierra antes de responder.
- **401**: pase vacío, inválido, caducado, de otro tipo, o de una cuenta que no está ACTIVE. **429** `too_many_connections` al suscribir. Las dos llevan `Access-Control-Allow-Origin: *`.
- **Lo que se escribe**, exacto: `: ping\n\n` al abrir (para que ningún intermediario retenga la cabecera) y tras cada `HEARTBEAT_SECONDS` sin nada; `event: change\ndata: {"kind":"enrollment","id":"<uuid>"}\n\n`; al cumplirse `LIFETIME_SECONDS`, `event: bye\ndata: {}\n\n`. El `data` de `bye` es obligatorio: un navegador descarta un evento sin datos.
- **Liberar la plaza.** `LiveStream.__call__` envuelve al de la clase base en `try/finally: broker.unsubscribe(sub)`: el `finally` de un generador que no empezó no se ejecuta.
- **Cabeceras del flujo**: `text/event-stream`, `Cache-Control: no-store, no-transform`, `X-Accel-Buffering: no`, `Access-Control-Allow-Origin: *`.
- **CORS.** `CORSMiddleware` cambiaría ese `*` por el origen y añadiría `Allow-Credentials`. `AppCORS` lo sustituye en `main.py` con los mismos argumentos y deja pasar `STREAM_PATH` sin tocar.
- **`stream_url`** = `settings.PUBLIC_BASE_URL` sin barra final + `STREAM_PATH`. El pase lleva `Cache-Control: no-store`.
- **Cierre.** `backend/Dockerfile` arranca uvicorn con `--timeout-graceful-shutdown 10`: sin eso, un despliegue espera a que se cierren conexiones de diez minutos.

- [ ] **Step 1: Write the failing tests: repartidor y generador, sin base de datos.**

```python
@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(live, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(live, "LIFETIME_SECONDS", 0.05)

async def test_the_stream_pings_tells_and_says_goodbye(fast):
    person, entity = uuid.uuid4(), uuid.uuid4()
    sub = live.Broker().subscribe(person, frozenset({"user:a"}))
    stream = live.events(sub)
    assert await anext(stream) == b": ping\n\n"
    assert await anext(stream) == b": ping\n\n"
    rest = [chunk async for chunk in stream]
    assert rest[-1] == b"event: bye\ndata: {}\n\n" and set(rest[:-1]) <= {b": ping\n\n"}

async def test_a_change_is_written_as_the_contract_says():
    broker, entity = live.Broker(), uuid.uuid4()
    sub = broker.subscribe(uuid.uuid4(), frozenset({"user:a", "club:c"}))
    stream = live.events(sub)
    await anext(stream)
    broker.publish({"user:a", "club:c"}, "enrollment", entity)
    broker.publish({"user:b"}, "enrollment", uuid.uuid4())
    assert await anext(stream) == (
        f'event: change\ndata: {{"kind":"enrollment","id":"{entity}"}}\n\n').encode()
    assert sub.take() == []
    await stream.aclose()

def test_five_connections_per_person():
    broker, person = live.Broker(), uuid.uuid4()
    subs = [broker.subscribe(person, frozenset()) for _ in range(5)]
    with pytest.raises(live.TooManyConnections):
        broker.subscribe(person, frozenset())
    broker.subscribe(uuid.uuid4(), frozenset())
    broker.unsubscribe(subs[0]); broker.unsubscribe(subs[0])
    assert broker.connections(person) == 4
```

  - `test_a_client_that_vanishes_frees_its_place`: `LiveStream` sobre una suscripción de `live.broker`, llamada con un `send` que lanza `OSError` en `http.response.start` → `connections(person) == 0`.

- [ ] **Step 2: Write the failing tests: temas, pase, flujo y mutaciones.** Las pruebas de mutación no abren el flujo (el transporte de httpx entrega la respuesta entera al final): se suscriben con los temas reales y miran `take()`.

```python
async def _topics(person) -> frozenset[str]:
    async with SessionLocal() as db:
        return await live.topics_for(db, await db.get(User, uuid.UUID(person["id"])))

async def test_the_topics_of_each_role(client, factory):
    w = await class_world(factory, "topics")
    own = {key: f"user:{w[key]['id']}" for key in w if isinstance(w[key], dict) and "headers" in w[key]}
    club, ua, up = f"club:{w['club']['id']}", f"unit:{w['ua']}", f"unit:{w['up']}"
    expected = {"a1": set(), "a2": set(), "waiting": set(), "sec_a": set(), "admin": set(),
                "guardian": {own["a1"]}, "cou_a": {ua}, "cou_p": {up},
                "ins_a": {club}, "dir_a": {club}, "director": {club}}
    for key, extra in expected.items():
        assert await _topics(w[key]) == {own[key]} | extra, key

async def test_a_change_reaches_whom_it_concerns(client, factory):
    w = await class_world(factory, "reach")
    card = await enroll_class(client, w["a1"], w["program"])
    async with listening(w, "a1", "guardian", "cou_a", "ins_a", "director", "cou_p", "a2", "sec_a", "waiting",
                         "admin", "x1") as subs:
        assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
        event = {"kind": "enrollment", "id": card["id"]}
        assert {key for key, sub in subs.items() if sub.take() == [event]} == {
            "a1", "guardian", "cou_a", "ins_a", "director"}

async def test_nothing_is_told_when_the_transaction_rolls_back(client, factory):
    w = await class_world(factory, "rollback")
    card = await enroll_class(client, w["a1"], w["program"])
    async with listening(w, "a1") as subs, SessionLocal() as db:
        enrollment = await db.get(HonorEnrollment, uuid.UUID(card["id"]))
        await portfolio.touch(db, enrollment)
        await db.rollback()
        assert subs["a1"].take() == []
        async with db.begin_nested():
            await portfolio.touch(db, await db.get(HonorEnrollment, uuid.UUID(card["id"])))
        assert subs["a1"].take() == []          # a savepoint is not a commit
        await db.commit()
        assert subs["a1"].take() == [{"kind": "enrollment", "id": card["id"]}]
        await db.commit()
        assert subs["a1"].take() == []
```

  (`listening(w, *keys)` es un gestor de contexto asíncrono de este archivo: suscribe a cada uno en `live.broker` con `_topics` y lo suelta al salir.)

  - `test_every_mutation_of_the_folder_is_told`: con `cou_a` escuchando, cada uno de estos actos deja exactamente `[{"kind": "enrollment", "id": …}]`: guardar un borrador (PUT solo con `member_note`), enviar, deshacer el envío, confirmar una evidencia, quitarla, dictaminar, y la firma en bloque de `a1` por `director`. Reservar una evidencia (el primer POST) deja `[]`, y un dictamen que responde 409 también.
  - `test_an_investiture_is_told` (`ISSUER_ORGANIZATION_CODE` = `issuer_code`): firma en bloque de los cuatro requisitos y `POST …/invest` por `director` → `a1`, `guardian` y `cou_a` reciben la inscripción en cada paso.
  - `test_an_honor_is_not_told_to_the_unit`: `a1` envía un requisito de especialidad → `a1` y `director` lo reciben; `cou_a`, no.
  - `test_topics_ask_for_the_church_letter`: `LEADER_VERIFICATION_ENFORCED_FROM` = ayer, sin carta → `cou_a` e `ins_a` solo tienen el suyo.
  - `test_a_guardianship_ends_at_18`: `a1` con `is_minor = false` y nacido hace 20 años → `guardian` solo tiene el suyo.
  - `test_the_ticket`: sin sesión 401; con ella, exactamente `{"ticket", "expires_in", "stream_url"}`, `expires_in == 60`, `stream_url == "https://api.test/api/v1/live/stream"` con `PUBLIC_BASE_URL = "https://api.test/"`, y `cache-control: no-store`. El pase como `Bearer` en `GET /portfolio/me` → 401.
  - `test_the_stream_refuses_a_bad_ticket`: sin `ticket`, `"x"`, un token de acceso, `create_live_ticket(id, lifetime=timedelta(seconds=-1))` y el de una cuenta `SUSPENDED` → 401.
  - `test_the_stream_over_http` (`fast`): 200, `content-type` empieza por `text/event-stream`, `cache-control` contiene `no-store`; el cuerpo empieza por `: ping\n\n` y acaba en `event: bye\ndata: {}\n\n`; después `connections == 0` y `engine.pool.checkedout() == 0`. Con cinco suscripciones previas → 429 `too_many_connections`.
  - `test_only_the_stream_is_open_to_any_origin` (`fast`): con `Origin: https://club.test` y con un origen de `CORS_ORIGINS`, el flujo responde `access-control-allow-origin: *` y sin `access-control-allow-credentials`; `POST /live/ticket` con `https://club.test` no lleva `access-control-allow-origin`, y con el origen permitido lleva ese origen.

- [ ] **Step 3: Run them.** `PYTEST tests/test_live.py -q` → FAIL (`app.services.live` no existe).
- [ ] **Step 4: Implement** `security.create_live_ticket` y `services/live.py`.
- [ ] **Step 5: Implement** la anotación en `portfolio._touch`, `add_evidence` y `recompute_ready`.
- [ ] **Step 6: Implement** `routers/live.py`, su registro y `AppCORS` en `main.py`, y la opción del `Dockerfile`.
- [ ] **Step 7: Run.** `PYTEST tests/test_live.py tests/test_portfolio.py tests/test_club_classes.py tests/test_course_enrollment.py tests/test_core.py -q` → PASS.
- [ ] **Step 8: Copy the design** aprobado, tal cual, a `docs/superpowers/specs/2026-12-30-carpeta-de-la-clase-design.md`. Antes del commit, compruébalo: ni nombres de personas, ni correos, ni rutas de una máquina.
- [ ] **Step 9: Add to `docs/ESTADO.md`** la sección «Carpeta de la clase — en la rama, sin desplegar», antes de «Pendiente — backend», en español:
  - Qué hay: el alcance del consejero (la tabla de D8), qué reabre (`can_reopen`, `reopen_not_allowed`) y `permissions.can_view_portfolio`; que quien dirige la unidad es su consejero sea cual sea su rol; el aviso sin correo; `include=classes`; el PDF con sus topes, `folder_not_available` y el límite de 10 por hora; el canal, sus temas y `too_many_connections`.
  - Cómo se publica: sin migración; API primero, web después; `PUBLIC_BASE_URL` tiene que ser la dirección pública del API, porque de ella sale `stream_url`. Vuelta atrás: publicar la API anterior; no queda nada que deshacer en la base.
  - Límites: el repartidor vive en la memoria de UN proceso (con dos instancias, o mientras un despliegue solapa la vieja y la nueva, hay avisos que no llegan; con más de una hay que pasarlo a un repartidor compartido); una carpeta PDF a la vez; un club recibe los avisos de todos sus ministerios (solo un id); el pase viaja en la dirección y queda 60 segundos utilizable en los registros del servidor; la «Vista previa» (031) no obtiene pase.
  - Las cifras del paso 9 de la tarea 3, y dónde se midieron.
  - Sin verificar: una sesión real en producción; subir una foto desde un teléfono; el PDF leyendo de R2 y su tiempo en el servidor; qué letra usa el PDF allí; una conexión larga detrás de Cloudflare y Render.
- [ ] **Step 10: Run the whole suite.** `PYTEST -q --deselect tests/test_boot.py::test_boots_with_only_database_url` → PASS, ninguna saltada.
- [ ] **Step 11: Commit.** `feat(carpeta): el canal en vivo y el estado de la carpeta de la clase`

---

## Cobertura del diseño

| Diseño | Tarea |
| --- | --- |
| D1 y las columnas Lee, Dictamina e Inviste de D8 | 1 |
| D3 | 2 |
| D2, D7 y la columna PDF de D8 | 3 |
| D6 y la columna Avisos en vivo de D8 | 4 |
| D5 (sin migración) | todas |
| D4 | plan de la web |
