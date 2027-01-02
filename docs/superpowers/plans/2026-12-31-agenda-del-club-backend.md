# Agenda del club (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que la dirección programe reuniones con hora, lugar, «qué llevar» y un plan del día de varios puntos; que cada persona lea su agenda y la suscriba a su calendario; que el consejero firme el requisito programado a los presentes; y que todo cambio llegue en vivo.

**Architecture:** La agenda es la reunión que ya existe (`club_meetings`) con columnas nuevas; el plan pasa a una tabla de puntos (`club_meeting_plan_items`) y las rutas antiguas del plan de unidad quedan como fachada sobre ella. La agenda de una persona y su calendario son lecturas calculadas en cada petición: el calendario es un archivo iCalendar escrito a mano por un módulo puro, detrás de un enlace secreto del que solo se guarda la huella y una copia cifrada. La firma desde la reunión filtra a quién le toca y delega en el núcleo de la firma en bloque, que deja de confirmar la transacción por su cuenta.

**Tech Stack:** FastAPI, SQLAlchemy 2 async + asyncpg, PostgreSQL, Pydantic 2, `zoneinfo`, cryptography (AES-GCM, HKDF), pytest + pytest-asyncio + httpx. Una dependencia nueva: `tzdata`.

**Spec:** `docs/superpowers/specs/2026-12-31-agenda-del-club-design.md`: D1 a D6, D8 a D10, «Contrato entre el API y la web», «Riesgos», «Listo cuando» y «Publicación». D7 («La web») es de otro plan: no se construye aquí.

## Global Constraints

- El código vive en `backend/`; los comandos se ejecutan desde `backend/`. `PYTEST` significa `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas .venv/bin/python -m pytest`: escríbelo entero en la terminal.
- Sin la base local las pruebas se SALTAN (`requires_db`): una corrida con pruebas saltadas no cuenta como verde. No arranques contenedores ni servidores: para y pregunta. En la corrida completa se excluye `tests/test_boot.py::test_boots_with_only_database_url` con `--deselect`. Dos pruebas fallan a veces sin relación con este trabajo (`tests/test_nodo_api.py::test_incremental_then_final_and_idempotent_reuploads`, `tests/test_event_history.py::test_coordination_sees_every_point_newest_first`): si fallan, se repiten solas una vez; si vuelven a fallar, para e informa.
- Una sola migración, `backend/migrations/042_agenda.sql`: SQL plano, idempotente, **solo añade** (el API publicado sigue funcionando con ella puesta), sin `;` dentro de una sentencia ni bloques `DO` (las pruebas la parten por `;`). En la base local de pruebas se aplica con `scripts/db_bootstrap.sh postgresql://test@127.0.0.1:55432/pruebas`. **En producción solo la aplica el propietario, con su palabra**: este plan no toca ninguna base que no sea la local.
- Los nombres del contrato son literales. Códigos, como texto simple en `detail`: `club_time_zone_missing` (409), `meeting_cancelled` (409), `meeting_has_attendance` (409), `meeting_not_yet` (409), `meeting_too_far` (422), `plan_item_not_signable` (422), `feed_not_found` (404); `duplicate_meeting` como `reason` de una fecha saltada. Motivos de salto de la firma: `not_found`, `out_of_reach`, `own_enrollment`, `closed`, `already_complete`, `hours_only`, `not_present`, `not_enrolled`, `not_allowed`.
- Valores del diseño: 30 puntos por reunión; nota de un punto 200 caracteres, lugar 160, «qué llevar» 500, motivo de cancelación 200; `ends_on` posterior a `held_on` y a lo más 30 días después; reuniones hasta 180 días adelante; ventana de la agenda 60 días por defecto y 180 de tope; calendario de 30 días atrás a 180 adelante; 120 lecturas por enlace y hora; `Cache-Control: private, max-age=900`; sin hora de fin, dos horas; renglones plegados a 75 octetos.
- **La web publicada sigue funcionando.** `POST`/`PATCH …/meetings` con los cuerpos de hoy, `PUT` y `DELETE …/units/{unit_id}/plan` y `plans` en el detalle no cambian de forma ni de respuesta. Una prueba existente solo se modifica donde este plan lo dice, citando la decisión en el commit: `tests/test_meeting_plans.py` (un caso de `test_patching_a_meeting`), `tests/test_ministry_contract.py` (`test_the_keys_are_closed`), `tests/test_live.py` (el ayudante `_topics`) y `tests/test_ministry_sweep.py` (filas y tabla nuevas).
- No cambian `meeting_sight`, `on_list`, `entry_refusal`, `is_future`, `can_bulk_sign`, `can_view_roster` ni `_may_read_club_attendance`. «Hoy» sigue siendo la fecha UTC para la lista y el tope de 180 días; la zona del club solo decide el «hoy» de la agenda y del calendario, y los instantes del calendario.
- Las notas de una reunión (`notes`), los asistentes, los puntos y la hoja no salen nunca en la agenda ni en el calendario. El calendario no lleva ningún nombre de persona ni de unidad.
- Todo archivo pasa por R2: V2 no guarda ninguno; el calendario se arma en cada lectura. Ninguna prueba toca la red.
- El repositorio es PÚBLICO: ni nombres de personas, ni correos, ni rutas de una máquina, ni datos privados en código, pruebas, documentos o commits. Los correos de prueba salen de `factory.email(...)`. Quien decide es «el propietario».
- Router delgado, reglas en el servicio, permisos solo en `rbac.py`, modelos de respuesta cerrados. Código y comentarios en inglés; commits en español, `feat(agenda): …`, con la línea de atribución de la sesión.
- Nunca `rm -r`, `rsync --delete`, `find -delete`, `git clean -x` ni otro borrado masivo con un destino hecho con una variable que pueda estar vacía: ruta literal absoluta, o `${VAR:?}` con prefijo fijo, nunca `"$VAR/"`. Las copias para una comprobación van a una ruta fija dentro del directorio temporal de la sesión, nunca a una calculada. Nada destructivo tras `;` detrás de un paso que puede fallar: `&&` y `set -euo pipefail`. Antes de un borrado recursivo se imprime el destino resuelto y se comprueba que está dentro del proyecto o del directorio temporal. Un gancho bloquea los comandos destructivos: si bloquea algo, se corrige la ruta, nunca se rodea. Si una llamada se rechaza una vez pidiendo repetirla idéntica, se repite una vez.
- No leer ni imprimir ningún `.env*`.

## Review Focus

1. **El cambio de horario.** Una reunión a las 16:00 en `America/Matamoros` sale a las 22:00 UTC un sábado y a las 21:00 UTC el siguiente, y en una zona sin horario de verano no se mueve; un campamento que cruza el cambio termina a su hora. → Tarea 7, `test_the_hour_on_both_sides_of_the_change`.
2. **La web publicada contra el API nuevo.** Los cuerpos de hoy (`PATCH` con título, notas y programa; `PUT`/`DELETE` del plan de unidad) responden lo mismo y no pisan la hora ni el lugar. → Tarea 3, `test_the_published_web_still_prepares_a_meeting`; Tarea 4, `test_the_old_routes_work_on_the_new_table`.
3. **Un miembro que cambió de unidad entre el plan y el sábado.** Cuenta, lista y firma van por la unidad de hoy: el consejero anterior no lo ve ni lo firma. → Tarea 6, `test_the_unit_of_today_decides`.
4. **Un consentimiento retirado.** El tutor deja de leer la agenda del hijo (404), deja de oír el tema del club, y la siguiente lectura de su calendario ya no trae esas fechas. → Tarea 7, `test_a_withdrawn_consent_leaves_the_feed`; Tarea 2, `test_a_withdrawn_consent_stops_the_agenda`.
5. **Un enlace regenerado.** El anterior responde 404 en la lectura siguiente, igual que una ruta que no existe, y no gasta el límite de nadie. → Tarea 7, `test_a_regenerated_link_kills_the_old_one`.

## File Structure

| Archivo | Responsabilidad |
| --- | --- |
| `backend/migrations/042_agenda.sql` (nuevo), `backend/app/models.py` | Columnas de la reunión, `organizations.time_zone`, `club_meeting_plan_items`, `agenda_feeds`, la copia de los planes y su marca |
| `backend/app/services/club_time.py` (nuevo) | Puro: validar una zona, «hoy» en una zona, hora de reloj → instante UTC |
| `backend/app/services/live.py` | Aviso `agenda`, tema `agenda:<club>`, `stage_agenda` |
| `backend/app/services/attendance.py` | Campos nuevos de la reunión, mover, cancelar, borrar, repetir, y el rechazo de una cancelada |
| `backend/app/services/meeting_plans.py` | Los puntos del plan; las rutas antiguas como fachada |
| `backend/app/services/plan_sign.py` (nuevo), `club_classes.py` | A quién le toca un punto y en qué estado; firmar a los presentes; `sign_cells`, el núcleo de la firma en bloque, sin commit |
| `backend/app/services/agenda.py` (nuevo) | La agenda de una persona en un club |
| `backend/app/services/ics.py` (nuevo) | Puro: escapado, plegado, instantes, `VEVENT`, `VCALENDAR` |
| `backend/app/services/agenda_feed.py` (nuevo) | El enlace (crear, enseñar, buscar) y el calendario de una persona y sus hijos |
| `backend/app/schemas/agenda.py` (nuevo); `routers/secretaria.py`, `users.py`, `clubs.py`, `agenda.py` (nuevo) | Entradas, salidas y rutas |
| `backend/app/rbac.py`, `monitoring.py`, `rate_limit.py`, `routers/live.py`, `main.py` | Quién pone la zona, los hijos con consentimiento, tapar el secreto, el límite, el registro |
| `backend/tests/agenda_helpers.py` (nuevo) | `agenda_world` y las llamadas compartidas |

---

### Task 1: La migración 042, los modelos y la zona horaria del club (D1, D3, D5)

**Files:**
- Create: `backend/migrations/042_agenda.sql`, `backend/app/services/club_time.py`, `backend/tests/agenda_helpers.py`
- Modify: `backend/app/models.py` (`Organization` 49, `ClubMeeting` 1217, modelos nuevos tras `ClubMeetingUnitPlan` 1284), `backend/app/rbac.py` (tras `can_view_roster` 284), `backend/app/schemas/membership.py` (`ClubProfileUpdate` 142), `backend/app/schemas/secretaria.py` (`ClubPublicProfile` 476), `backend/app/routers/clubs.py` (`update_club_profile` 855), `backend/app/routers/secretaria.py` (`public_profile` 452), `backend/requirements.txt`, `backend/Dockerfile`, `backend/tests/conftest.py` (`Factory.cleanup`, antes del borrado de programas, línea 277)
- Test: `backend/tests/test_agenda_schema.py`, `backend/tests/test_club_time.py`

**Interfaces:**
- Consumes: `reach.Reach`, `require_club_wide`; en pruebas `folder_helpers.class_world`, `reach_helpers.staff`, `join_helpers.execute`, `test_portfolio._honor`, y el patrón de `tests/test_ministry_reach_schema.py` (`_statements`, `run`, `rejected`).
- Produces:
  - Modelos: `ClubMeeting.starts_at: time | None`, `ends_at: time | None`, `ends_on: date | None`, `place`, `bring`, `cancelled_at: datetime | None`, `cancelled_by_id`, `cancel_reason`, `updated_at: datetime`; `Organization.time_zone: str | None`; `ClubMeetingPlanItem` (`club_meeting_plan_items`: `id`, `meeting_id`, `unit_id`, `kind`, `program_id`, `requirement_id`, `honor_id`, `note`, `position`, `created_at`, `updated_at`, `updated_by`); `AgendaFeed` (`agenda_feeds`: `user_id` clave primaria, `secret_hash`, `secret_enc`, `created_at`).
  - `club_time.is_zone(name: str) -> bool` (`name in zoneinfo.available_timezones()`); `club_time.today_in(zone: str | None, now: datetime | None = None) -> date` (sin `now`, el `utcnow()` que importa el módulo; sin zona, la fecha UTC); `club_time.to_utc(day: date, at: time, zone: str) -> datetime`.
  - `rbac.can_set_time_zone(reach: Reach, actor: User) -> bool`: `reach.club_wide and (reach.administration or actor.role == CLUB_DIRECTOR)`. `rbac.TIME_ZONE_FORBIDDEN = "club_direction_only"`.
  - `ClubProfileUpdate.time_zone: str | None` (64; un nombre que no pasa `is_zone`, o `null`, es 422); `ClubPublicProfile.time_zone: str | None`; `ClubProfileOut.profile["time_zone"]`.
  - `tests/agenda_helpers.py`: `DAY` (hoy en UTC); `async agenda_world(factory, label, *, zone: str | None = "America/Matamoros") -> dict`: `class_world` más la zona puesta en el club, `club_name`, `other_club_id` (el club de `x1`), `honor` (`{id, slug, name}`, PUBLISHED y sin ministerio) y `honor_p` (lo mismo, de conquistadores). `url(w, path="")`; `async call(client, w, actor, method, path, body=None, **params)`; `async new_meeting(client, w, actor="director", **body) -> dict` (exige 201; `held_on` = `DAY` y un título distinto en cada llamada si no vienen); `async add_item(client, w, meeting_id, actor="director", **body)`; `async take_list(client, w, meeting_id, statuses: dict[str, str], actor="director")` (`PUT …/attendance`, por clave de persona); `async agenda_of(client, viewer: dict | None, person: dict, club_id: str, **params)`.

La migración, en este orden, con la cabecera en español de sus vecinas (qué cambia, para qué, «APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 041, también en los nodos de evento», en una sola transacción con `SET LOCAL lock_timeout = '5s'`, y la vuelta atrás):

| Qué | Cómo |
| --- | --- |
| `organizations.time_zone` | `varchar(64) NULL` |
| `club_meetings` | `starts_at time`, `ends_at time`, `ends_on date`, `place varchar(160)`, `bring varchar(500)`, `cancelled_at timestamptz`, `cancelled_by_id uuid REFERENCES users(id) ON DELETE SET NULL`, `cancel_reason varchar(200)`, todas `NULL`; `updated_at timestamptz NOT NULL DEFAULT now()` |
| Reglas de `club_meetings` (`DROP CONSTRAINT IF EXISTS` + `ADD`) | `club_meetings_hours_ck`: `ends_at IS NULL OR starts_at IS NOT NULL`. `club_meetings_ends_on_ck`: `ends_on IS NULL OR (ends_on > held_on AND ends_on <= held_on + 30)`. `club_meetings_cancel_ck`: `cancelled_at IS NOT NULL OR (cancelled_by_id IS NULL AND cancel_reason IS NULL)` |
| `club_meeting_plan_items` | `id uuid` con `gen_random_uuid()`; `meeting_id` → `club_meetings` `ON DELETE CASCADE`; `unit_id` → `club_units` `ON DELETE CASCADE`, NULL = para todos; `kind varchar(8)` en `CLASS`, `HONOR`, `NOTE`; `program_id` → `programs` (sin cascada, como la tabla antigua); `requirement_id` → `program_requirements` `ON DELETE SET NULL`; `honor_id` → `honors`; `note varchar(200)`; `position smallint NOT NULL DEFAULT 0`; `created_at`, `updated_at`; `updated_by` → `users` `ON DELETE SET NULL`. Índice `ix_club_meeting_plan_items_meeting (meeting_id, position)` |
| `club_meeting_plan_items_shape_ck` | `CLASS`: `program_id` puesto y `honor_id` vacío. `HONOR`: `honor_id` puesto, `program_id` y `requirement_id` vacíos. `NOTE`: los tres vacíos y `note` puesta |
| `agenda_feeds` | `user_id uuid PRIMARY KEY` → `users` `ON DELETE CASCADE`; `secret_hash varchar(64) NOT NULL UNIQUE`; `secret_enc text NOT NULL`; `created_at timestamptz NOT NULL DEFAULT now()` |
| La marca | `INSERT INTO audit_log (action, entity_type, entity_id, details) SELECT 'MIGRATION_042', 'SCHEMA', '042_agenda', …` solo si no existe ya una fila con esa acción. Su `created_at` es el instante de la copia: producción no tiene `schema_migrations`, y la consulta de la tarea 8 lo necesita |
| La copia | `INSERT … SELECT` de cada fila de `club_meeting_unit_plans` como punto `CLASS` de su unidad (`program_id`, `requirement_id`, `note`, `updated_by`, `position = 0`, `created_at = now()`, `updated_at` el de la fila antigua), **solo** `WHERE NOT EXISTS` un punto `CLASS` de esa unidad en esa reunión |

La marca y la copia comparten `now()` porque van en la misma transacción: la cabecera lo dice. Ninguna fila se borra ni se reescribe; la tabla antigua se queda.

Decisiones:

- **Quién pone la zona.** El `PATCH /clubs/{id}/profile` conserva sus permisos y su orden; si `time_zone` viene entre los cambios se pide además, al final, `can_set_time_zone`: 403 `club_direction_only`. Así la secretaría de todo el club sigue editando el perfil y no pone la zona, que es lo que dice D1. `time_zone` es una columna, como `logo_url`: no entra en `metadata_json.profile` y sale en `profile` de la respuesta. Una vez puesta no se vacía.
- **`tzdata`.** Se añade a `requirements.txt` fijada a la versión que instala `.venv/bin/pip install tzdata` ese día. El `Dockerfile` gana `PYTHONTZPATH=""` en su `ENV`: la imagen resuelve las zonas solo con el paquete, no con las del sistema.
- **`conftest.cleanup`** borra `club_meeting_plan_items` cuyo `program_id` u `honor_id` sea de la corrida antes de borrar programas y especialidades (los guarda sin cascada); lo demás cae con la reunión o con la cuenta.

- [ ] **Step 1: Write the failing tests** (`factory = module_factory("agendaschema")`, `requires_db`; `test_club_time.py` no necesita base), con estas aserciones:
  - `test_today_is_the_day_of_the_zone`: con `now` = domingo 14 de marzo de 2027, 04:30 UTC, `today_in("America/Matamoros", now) == date(2027, 3, 13)` y `today_in(None, now) == date(2027, 3, 14)`; `to_utc(date(2027, 3, 20), time(16, 0), "America/Matamoros")` es las 21:00 UTC de ese día.
  - `test_zone_names`: `is_zone` es cierto para `America/Matamoros` y `America/Mexico_City`, y falso para `""`, `"Mars/Olympus"`, `"../etc/passwd"` y `"america/matamoros"`; `import tzdata` no falla.
  - `test_the_copy_runs_twice_without_doubling`: una reunión con un plan antiguo (por SQL) para dos unidades, y la segunda con un punto `CLASS` ya puesto a mano. Tras ejecutar dos veces todas las sentencias del archivo (`_statements`): la reunión tiene exactamente dos puntos; el de la primera unidad es `CLASS`, `position == 0`, con el `program_id`, `requirement_id`, `note` y `updated_by` del plan antiguo; el de la segunda es el que ya estaba; y hay una sola fila de `audit_log` con `action = 'MIGRATION_042'`.
  - `test_old_rows_keep_working`: un `INSERT` en `club_meetings` con solo las columnas de antes (el del API publicado) entra, con `updated_at` puesto y lo demás NULL.
  - `test_the_rules_of_a_meeting`: `ends_at` sin `starts_at` → `club_meetings_hours_ck`; `ends_on = held_on` y `held_on + 31` → `club_meetings_ends_on_ck` (`held_on + 30` entra); `cancel_reason` sin `cancelled_at` → `club_meetings_cancel_ck`.
  - `test_the_shape_of_an_item`: una fila válida de cada tipo entra; `CLASS` sin programa, `HONOR` con programa, `NOTE` sin nota y un `kind` desconocido se rechazan. Borrar la reunión borra sus puntos.
  - `test_one_feed_per_person`: segunda fila del mismo `user_id` → `agenda_feeds_pkey`; la misma huella en dos cuentas se rechaza; borrar la cuenta borra el enlace.
  - `test_the_direction_of_the_club_sets_the_time_zone` (`agenda_world(…, zone=None)`): `PATCH …/profile {"time_zone": "America/Matamoros"}` como `director` y como `admin` → 200 con `profile["time_zone"]`, y `GET …/profile` lo trae; `sec_a` y `dir_a` → 403 `club_wide_only` (la respuesta de hoy); una secretaría sin ministerio → 403 `club_direction_only`, y aun así guarda `{"meeting_day": "Sábado"}`; `ins_a`, `cou_a`, `a1` → 403 con el texto de hoy; `"Mars/Olympus"` y `null` → 422. `metadata_json.profile` no contiene `time_zone`.

- [ ] **Step 2: Run them.** `PYTEST tests/test_agenda_schema.py tests/test_club_time.py -q` → FAIL (no existe el archivo de la migración ni `club_time`).
- [ ] **Step 3: Write the migration and apply it to the local test database.** `scripts/db_bootstrap.sh postgresql://test@127.0.0.1:55432/pruebas` → `applied  migrations/042_agenda.sql`. Si el archivo cambia después de aplicarlo, el guion lo dará por «changed» y no lo repetirá: se aplica a mano (`psql -X -v ON_ERROR_STOP=1 -1 -f migrations/042_agenda.sql postgresql://test@127.0.0.1:55432/pruebas`, es idempotente) y se pone su huella nueva en su fila de `schema_migrations`.
- [ ] **Step 4: Implement** los modelos, `club_time.py`, `can_set_time_zone`, el perfil, `tzdata`, el `Dockerfile`, `conftest.cleanup` y `agenda_helpers.py`.
- [ ] **Step 5: Run.** `PYTEST tests/test_agenda_schema.py tests/test_club_time.py tests/test_club_wide.py tests/test_club_profile.py tests/test_secretaria.py tests/test_meeting_sheet_schema.py tests/test_ministry_reach_schema.py -q` → PASS, ninguna saltada.
- [ ] **Step 6: Commit.** `feat(agenda): la migración 042 y la zona horaria del club`

---

### Task 2: El aviso en vivo de la agenda (D9)

**Files:**
- Modify: `backend/app/services/live.py` (`ENROLLMENT` 37, `topics_for` 165, `_STAGED` 212, `stage_enrollment` 215, `_publish_staged` 222, `_forget_staged` 233), `backend/app/rbac.py` (tras `member_club` 416), `backend/tests/test_live.py` (`_topics` 54, `listening` 60)
- Test: `backend/tests/test_live_agenda.py`

**Interfaces:**
- Consumes: `rbac.member_club`, `CONSENT_GRANTED`; `people.minor_condition`; `agenda_world` (tarea 1).
- Produces:
  - `rbac.consented_children(guardian_id: uuid.UUID) -> Select`: los ids de los menores (o sin fecha de nacimiento) de los que esa persona es tutora con consentimiento APPROVED. Es la consulta que hoy escribe `topics_for`, que pasa a usarla; la usa también la tarea 7.
  - `async rbac.club_of_person(db, person: User) -> Organization | None`: el club activo de su membresía ACTIVE; sin ella, `member_club(person)`.
  - `live.AGENDA = "agenda"`; `live.agenda_topic(club_id) -> str` (`f"agenda:{club_id}"`); `live.stage_agenda(db: AsyncSession, club_id: uuid.UUID) -> None` (síncrona: no consulta nada).
  - En `tests/test_live.py`: `async _all_topics(person) -> frozenset[str]` (todo lo que da `topics_for`; la usa `listening`).

Decisiones:

- **Quién oye `agenda:<club>`**, calculado al abrir la conexión: la propia persona si `club_of_person` da ese club, y el tutor por el club de cada hijo de `consented_children`. No se pide carta de la iglesia ni buen estado: el aviso no lleva contenido. La jerarquía, un tutor con el consentimiento pendiente y quien ya no es del club no lo oyen.
- **Anotar y publicar.** Lo anotado en la sesión pasa a ser un solo diccionario `{(kind, id): temas}`; `stage_enrollment` escribe `(ENROLLMENT, enrollment.id)` y `stage_agenda`, `(AGENDA, club_id)`. Los dos ganchos no cambian de regla: publican al confirmar, nunca en un punto de guardado, y olvidan al deshacer.
- **`tests/test_live.py`** (D9): `_topics` pasa a ser `_all_topics` sin los temas `agenda:`, para que las comparaciones exactas de hoy no cambien; `listening` suscribe con `_all_topics`. Ninguna otra línea de ese archivo cambia.

- [ ] **Step 1: Write the failing tests** (`factory = module_factory("liveagenda")`; `_all_topics` y `listening` se importan de `tests/test_live.py`).

```python
async def test_the_agenda_is_told_once_and_only_on_commit(client, factory):
    w = await agenda_world(factory, "staged")
    club = uuid.UUID(w["club"]["id"])
    async with listening(w, "a1", "x1") as subs, SessionLocal() as db:
        await db.execute(text("SELECT 1"))
        live.stage_agenda(db, club); live.stage_agenda(db, club)
        await db.rollback()
        await db.execute(text("SELECT 1")); await db.commit()
        assert subs["a1"].take() == []                     # forgotten with the rollback
        async with db.begin_nested():
            live.stage_agenda(db, club); live.stage_agenda(db, club)
        assert subs["a1"].take() == []                     # a savepoint is not a commit
        await db.commit()
        assert subs["a1"].take() == [{"kind": "agenda", "id": str(club)}] and subs["x1"].take() == []
```

  - `test_who_hears_the_agenda_of_a_club`: de los temas de `_all_topics` que empiezan por `agenda:`, tienen exactamente `{agenda:<club>}` `a1`, `a2`, `p1`, `n1`, `cou_a`, `cou_p`, `ins_a`, `sec_a`, `dir_a`, `director` y `guardian`; ninguno `waiting` ni `admin`; y `x1`, `{agenda:<other_club_id>}`.
  - `test_the_change_is_written_as_the_contract_says` (sin base): una suscripción a `agenda:c` recibe por `live.events` exactamente `event: change\ndata: {"kind":"agenda","id":"<club>"}\n\n`.
  - `test_the_agenda_needs_no_church_letter`: con `LEADER_VERIFICATION_ENFORCED_FROM` = ayer y sin carta, `cou_a` conserva `agenda:<club>` y no tiene `unit:`.
  - `test_a_withdrawn_consent_stops_the_agenda`: con `consent_status = 'REJECTED'`, y aparte con `a1` nacido hace 20 años y `is_minor = false`, `guardian` solo tiene el suyo.
  - `test_whoever_left_the_club_hears_nothing`: `a2` con la membresía `ENDED` y `organization_id` NULL → solo el suyo.
  - `test_an_enrollment_is_still_told`: un requisito enviado por `a1` deja a `a1` exactamente `[{"kind": "enrollment", "id": …}]`, sin aviso de agenda.

- [ ] **Step 2: Run them.** `PYTEST tests/test_live_agenda.py -q` → FAIL (`live.stage_agenda` no existe).
- [ ] **Step 3: Implement** las dos funciones de `rbac.py`, los cambios de `live.py` y el ayudante de `tests/test_live.py`.
- [ ] **Step 4: Run.** `PYTEST tests/test_live_agenda.py tests/test_live.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(agenda): el aviso en vivo de la agenda de un club`

---

### Task 3: La reunión con hora y lugar; mover, cancelar, borrar y repetir (D1, D2)

**Files:**
- Create: `backend/app/schemas/agenda.py`
- Modify: `backend/app/schemas/secretaria.py` (`MeetingCreate` 119, `MeetingUpdate` 133, `MeetingOut` 154), `backend/app/services/attendance.py` (constantes 79–95, `as_out` 298, `cards` 315, `create_meeting` 374, `update_meeting` 441, `record` 678, `save_sheet` 756, `lock_meeting` 851), `backend/app/routers/secretaria.py` (`create_meeting` 208, `update_meeting` 263 y dos rutas nuevas tras ella), `backend/tests/test_meeting_plans.py` (línea 269), `backend/tests/test_ministry_contract.py` (`test_the_keys_are_closed` 131), `backend/tests/test_ministry_sweep.py` (`TABLE`)
- Test: `backend/tests/test_agenda_meetings.py`

**Interfaces:**
- Consumes: `live.stage_agenda` (tarea 2); `agenda_world` y sus llamadas (tarea 1).
- Produces:
  - `attendance.MEETING_CANCELLED = "meeting_cancelled"`, `CLUB_TIME_ZONE_MISSING = "club_time_zone_missing"`, `INVALID_HOURS = "invalid_hours"`, `INVALID_ENDS_ON = "invalid_ends_on"`, `NOT_CANCELLED = "not_cancelled"`, `INVALID_RANGE = "invalid_range"`, `DUPLICATE_SKIP = "duplicate_meeting"`, `MAX_OUTING_DAYS = 30`.
  - `attendance.touch_meeting(db, meeting: ClubMeeting) -> None`: `updated_at = utcnow()` y `live.stage_agenda(db, meeting.club_id)`. La llama todo cambio de la reunión o de su plan.
  - `attendance.require_active(meeting: ClubMeeting) -> None`: 409 `meeting_cancelled`.
  - `async attendance.delete_meeting(db, *, club, meeting, actor, sight, request=None) -> None`.
  - `async attendance.repeat_meeting(db, *, club, meeting, actor, sight, until: date, request=None) -> tuple[list[ClubMeeting], list[date]]` (creadas, saltadas).
  - `async attendance.cards(db, meetings, *, time_zone: str | None) -> list[MeetingOut]`; `as_out` gana el mismo argumento.
  - `MeetingOut` gana `starts_at: str | None`, `ends_at: str | None` (`"HH:MM"`), `ends_on`, `place`, `bring`, `cancelled_at`, `cancel_reason`, `updated_at`, `time_zone`. `MeetingCreate` gana `starts_at`, `ends_at`, `ends_on`, `place`, `bring`; `MeetingUpdate`, esos y `held_on`, `cancelled: bool`, `cancel_reason`. Los dos siguen con `extra: forbid`.
  - `schemas/agenda.py`: `RepeatIn(until: date)`, `RepeatSkipped(held_on: date, reason: Literal["duplicate_meeting"])`, `RepeatOut(created: list[MeetingOut], skipped: list[RepeatSkipped])`.
  - Rutas: `DELETE /{club_id}/meetings/{meeting_id}` (204) y `POST /{club_id}/meetings/{meeting_id}/repeat` (200, `RepeatOut`).

Las reglas se comprueban en el servicio sobre la reunión **que resulta**, porque un `PATCH` puede traer solo una parte:

| Campo | Regla |
| --- | --- |
| `starts_at`, `ends_at` | `"HH:MM"` (el patrón de `ProgrammeLine.time`). `ends_at` solo con `starts_at`, y posterior a ella salvo que haya `ends_on`: 422 `invalid_hours`. Un `starts_at` nulo vacía también `ends_at`. Guardar una hora en un club sin `time_zone`: 409 `club_time_zone_missing`, también al crear y para quien dirige una unidad |
| `ends_on` | posterior a `held_on` y a lo más 30 días después: 422 `invalid_ends_on` |
| `place`, `bring` | 160 y 500. `place` en un renglón; `bring` conserva sus saltos de línea |
| `held_on` (solo `PATCH`) | solo sin renglones en la lista: 409 `meeting_has_attendance`. Valen el tope (422 `meeting_too_far`) y la regla de duplicados con la fecha nueva. Si `ends_on` no viene, se corre los mismos días |
| `cancelled: true` | solo sin renglones: 409 `meeting_has_attendance`. Pone `cancelled_at`, `cancelled_by_id` y `cancel_reason` (200, opcional). Sobre una ya cancelada solo cambia el motivo |
| `cancelled: false` | vacía los tres |
| `cancel_reason` sin `cancelled` | solo en una reunión cancelada; si no, 422 `not_cancelled` |

- **Permisos:** los del `PATCH` de hoy, sin tocar: `recording_scope`, y quien solo dirige unidades recibe 403 (`attendance.FORBIDDEN`). Valen igual para borrar y repetir. Crear no cambia.
- **Cancelada:** `record` y `save_sheet` llaman a `require_active` justo después de `lock_meeting`, que pasa a refrescar también `cancelled_at` y `held_on`. Editar una cancelada y tocar su plan sigue permitido.
- **Borrar:** solo sin renglones (409 `meeting_has_attendance`); se lleva sus puntos por cascada. Auditoría `MEETING_DELETE`.
- **Repetir:** fechas `held_on + 7·k` hasta `until`. `until` más allá de hoy + 180 → 422 `meeting_too_far`; `until` que no deja ninguna fecha → 422 `invalid_range`. Copia `kind`, `ministry_id`, `title`, horas, `place`, `bring`, `programme` y `ends_on` corrido los mismos días; no el plan, las notas, la hoja ni la cancelación. Una fecha con una reunión igual (`_title_taken`) se salta. Cada copia va en su punto de guardado (`begin_nested`): si el índice único la rechaza por una carrera, también se salta. Auditoría `MEETING_CREATE` por copia, con `repeated_from`.
- **Auditoría:** `MEETING_UPDATE` como hoy; cancelar y reactivar escriben además `MEETING_CANCEL` y `MEETING_REACTIVATE`.
- **En vivo:** crear, editar, mover, cancelar, reactivar y repetir llaman a `touch_meeting`; borrar, a `stage_agenda`. Pasar lista no avisa.

Pruebas existentes: en `test_patching_a_meeting`, `{"held_on": …}` sale de la lista de cuerpos que responden 422 (D2). `test_the_keys_are_closed` suma a `MeetingOut` los nueve campos nuevos (contrato). En `tests/test_ministry_sweep.py`, `TABLE` gana `Row(ROW, "POST", f"{MEETING}/repeat", body=<until = hoy + 7>, expected=NO_MEETING)` y, la última de las que usan la reunión, `Row(ROW, "DELETE", MEETING, expected=NO_MEETING, director=(409, "meeting_has_attendance"))`.

- [ ] **Step 1: Write the failing tests** (`factory = module_factory("agendameet")`).

```python
async def test_the_published_web_still_prepares_a_meeting(client, factory):
    w = await agenda_world(factory, "oldweb")
    made = await new_meeting(client, w, starts_at="16:00", place="Templo")
    lines = [{"time": "17:30", "title": "Marchas"}]
    old = await call(client, w, "director", "PATCH", f"/meetings/{made['id']}",
                     {"title": "Investidura", "notes": "Interna", "programme": lines})
    assert old.status_code == 200 and (old.json()["starts_at"], old.json()["place"]) == ("16:00", "Templo")
    assert old.json()["programme"] == lines and old.json()["updated_at"] > made["updated_at"]
    plain = await call(client, w, "director", "POST", "/meetings", {"held_on": DAY.isoformat(), "title": "Sin hora"})
    assert plain.status_code == 201 and plain.json()["starts_at"] is None
```

  Las demás:
  - `test_a_meeting_carries_hour_place_and_what_to_bring`: creada con `starts_at="16:00"`, `ends_at="18:00"`, `place=" Templo  central "` y `bring="Biblia\nPañoleta"`, la respuesta del `POST`, el detalle y su fila en la lista traen los tres lo mismo: `"16:00"`, `"18:00"`, `ends_on`, `cancelled_at` y `cancel_reason` nulos, `place == "Templo central"`, `bring` con su salto de línea, `time_zone == "America/Matamoros"` y el mismo `updated_at`.
  - `test_an_hour_needs_the_time_zone_of_the_club` (`zone=None`): `POST` con `starts_at` como `director`, `sec_a` y `cou_a` → 409 `club_time_zone_missing`; sin hora → 201 con `time_zone is None`; `PATCH {"starts_at": "16:00"}` → 409; `PATCH {"place": "Templo"}` → 200. Con la zona puesta, 201.
  - `test_hours_and_last_day_are_validated`: `ends_at` sin `starts_at`, y `ends_at` ≤ `starts_at` sin `ends_on` → 422 `invalid_hours`; con `ends_on` al día siguiente, un `ends_at` anterior entra; `"24:00"` y `"7:5"` → 422; `ends_on = held_on` y `held_on + 31` → 422 `invalid_ends_on`; `place` de 161 y `bring` de 501 → 422; `{"starts_at": null}` deja las dos horas vacías.
  - `test_moving_a_meeting`: `PATCH {"held_on": DAY + 7}` → 200 y el detalle lo trae; con `ends_on = held_on + 2`, moverla 7 días deja `ends_on` 7 días después; a `DAY + 181` → 422 `meeting_too_far`; a la fecha de otra igual → 409 con el texto de duplicado de hoy; con un renglón en la lista → 409 `meeting_has_attendance`.
  - `test_cancelling_and_reactivating`: `{"cancelled": true, "cancel_reason": "Lluvia"}` → `cancelled_at` puesto y el motivo; `PUT …/attendance` y `PUT …/sheet` → 409 `meeting_cancelled`; `{"cancel_reason": "Otra"}` cambia solo el motivo y `cancelled_at` no se mueve; `{"cancelled": false}` vacía los dos y la lista vuelve a admitirse; `cancel_reason` en una reunión activa → 422 `not_cancelled`; cancelar con un renglón → 409 `meeting_has_attendance`. Auditoría: una fila `MEETING_CANCEL` y una `MEETING_REACTIVATE`.
  - `test_deleting_a_meeting`: 204, y después 404 en el detalle; con un punto de plan puesto por SQL, ninguna fila queda en `club_meeting_plan_items`; con un renglón → 409 `meeting_has_attendance`; una que no existe → 404.
  - `test_repeating_a_meeting`: una reunión con hora, lugar, «qué llevar», programa, notas y un punto de plan por SQL, repetida con `until = held_on + 28` cuando ya existe una igual en `held_on + 14`: `created` son tres, en `+7`, `+21` y `+28`, con los mismos `kind`, `ministry`, `title`, horas, `place`, `bring` y `programme`, con `notes is None` y sin ninguna fila en `club_meeting_plan_items`; `skipped == [{"held_on": <+14>, "reason": "duplicate_meeting"}]`. `until = held_on + 6` → 422 `invalid_range`; `until = DAY + 181` → 422 `meeting_too_far`. Repetirla otra vez crea cero y salta cuatro.
  - `test_who_changes_a_meeting` (D10): mover, cancelar, repetir y borrar una reunión de aventureros → 2xx para `director`, `dir_a`, `sec_a`; 403 para `cou_a`, `ins_a`, `a1`, `guardian`, `admin`, `x1`; 401 sin sesión. Sobre una de conquistadores, `dir_a` y `sec_a` → 404. `cou_a` sí crea (201).
  - `test_every_change_of_a_meeting_is_told`: con `a1` y `x1` escuchando (`listening` de `tests/test_live.py`), crear, editar, mover, cancelar, reactivar, repetir y borrar dejan cada uno a `a1` exactamente `[{"kind": "agenda", "id": <club>}]` y a `x1` nada; pasar lista y un `PATCH` que responde 409 no dejan aviso de agenda.

- [ ] **Step 2: Run them.** `PYTEST tests/test_agenda_meetings.py -q` → FAIL (422 por campos que el esquema no admite).
- [ ] **Step 3: Implement** los esquemas, `touch_meeting`, `require_active`, `as_out`/`cards` y las reglas de crear y editar; después `delete_meeting`, `repeat_meeting` y sus dos rutas.
- [ ] **Step 4: Run.** `PYTEST tests/test_agenda_meetings.py tests/test_meeting_plans.py tests/test_ministry_meetings.py tests/test_ministry_contract.py tests/test_ministry_sweep.py tests/test_meeting_sheet.py tests/test_secretaria.py tests/test_live.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(agenda): la reunión gana hora y lugar, y se mueve, cancela, borra y repite`

---

### Task 4: El plan del día (D3)

**Files:**
- Create: `backend/app/services/plan_sign.py`
- Modify: `backend/app/services/meeting_plans.py` (`require_plans_fit` 72, `set_plan` 88, `clear_plan` 135, `plans_of` 165), `backend/app/services/attendance.py` (`meeting_detail` 576, línea 661), `backend/app/schemas/agenda.py`, `backend/app/schemas/secretaria.py` (`MeetingDetail` 233), `backend/app/routers/secretaria.py` (tras `clear_unit_plan` 316), `backend/tests/test_ministry_sweep.py` (`TABLE`, `_SNAPSHOT` 506, `_sweep_world` 408)
- Test: `backend/tests/test_agenda_plan.py`

**Interfaces:**
- Consumes: `ClubMeetingPlanItem` (tarea 1); `attendance.touch_meeting` (tarea 3), `lock_meeting`, `recording_scope`, `reading_scope`, `narrowed`, `on_list`, `is_future`; `club_classes.club_program`, `PROGRAM_OTHER_MINISTRY`; `unit_service.takes`, `UNIT_MINISTRY_MISMATCH`; `rbac.can_bulk_sign`, `led_unit_ids`, `may_sign_in_club`; `reach.with_people`.
- Produces:
  - `schemas/agenda.py`: `PlanItemIn(unit_id: UUID | None, kind: Literal["CLASS", "HONOR", "NOTE"], program_id?, requirement_id?, honor_id?, note? (200), position? (1–999))`, `extra: forbid`; `PlanItemUpdate`, los mismos campos, todos opcionales; `PlanRef(id, name)`, `PlanRequirementRef(id, label)`, `PlanHonorRef(id, slug, name, image_url)`; `PlanItemOut(id, kind, unit: UnitRef | None, program, requirement, honor, note, position, members: int, signed: int, ready: int, can_edit: bool, can_sign: bool)`. `MeetingDetail.plan_items: list[PlanItemOut] = []`.
  - `meeting_plans.MAX_ITEMS = 30`, `PLAN_FULL = "plan_full"` (409), `PLAN_ITEM_SHAPE = "plan_item_shape"` (422), `HONOR_NOT_AVAILABLE = "honor_not_available"` (422), `PLAN_ITEM_NOT_FOUND = "Punto del plan no encontrado en esta reunión"` (404).
  - `async meeting_plans.get_item(db, meeting, item_id) -> ClubMeetingPlanItem`; `async create_item(db, *, club, meeting, actor, sight, payload: PlanItemIn, request=None) -> ClubMeetingPlanItem`; `async update_item(db, *, club, meeting, item, actor, sight, changes: dict, request=None) -> ClubMeetingPlanItem`; `async delete_item(db, *, club, meeting, item, actor, sight, request=None) -> None`; `async items_of(db, actor, club, meeting, reading, *, only: uuid.UUID | None = None) -> list[PlanItemOut]`. `set_plan`, `clear_plan`, `plans_of` y `require_plans_fit` conservan su firma.
  - `plan_sign.py`: `is_signable(item) -> bool` (`CLASS` con `requirement_id`); `Candidate` (dataclass congelada: `membership`, `member`, `unit: ClubUnit | None`, `attendance: str | None`, `enrollment: HonorEnrollment | None`, `state: str`, `reason: str | None`); `candidate_state(*, enrolled: bool, complete: bool, present: bool, own: bool, frozen: bool, hours_only: bool, may_sign: bool) -> tuple[str, str | None]` (pura); `async roll(db, actor, club, meeting, items: Sequence[ClubMeetingPlanItem], reading) -> dict[uuid.UUID, list[Candidate]]`.
  - Rutas: `POST /{club_id}/meetings/{meeting_id}/plan` (201), `PATCH` y `DELETE …/plan/{item_id}` (200, 204), por `_meeting_to_record`.

Quién escribe y qué encaja:

| Punto | Quién | Encaje en una reunión de un ministerio |
| --- | --- | --- |
| De una unidad | `_plannable_unit`, sin cambios: dirección y secretaría dentro de su alcance, y quien la dirige; 403 para quien dirige otra, 404 fuera de alcance | la unidad es de ese ministerio o de ninguno: 409 `unit_ministry_mismatch` |
| Para todos (`unit_id` nulo) | `recording_scope(...).units is None`: dirección y secretaría; quien solo dirige unidades, 403 (`attendance.FORBIDDEN`) | — |
| `CLASS` | — | `program.ministry_id` es el de la reunión: 409 `program_not_in_club_ministry` |
| `HONOR` | — | especialidad `PUBLISHED` y activa (si no, 422 `honor_not_available`); si tiene ministerio, el de la reunión: 409 `program_not_in_club_ministry` |

Decisiones:

- **Forma.** La de `club_meeting_plan_items_shape_ck`, comprobada antes en el servicio: 422 `plan_item_shape`. El requisito tiene que ser de esa clase: 422 `requirement_not_in_program` (el código de hoy). Un programa en borrador: 404, como hoy.
- **`PATCH`.** El punto que resulta de mezclar lo guardado con lo que viene se valida como uno nuevo, y quien lo cambia tiene que poder escribir el alcance que tenía **y** el que le queda. Al cambiar `kind`, los campos del tipo anterior que no vinieron se vacían.
- **Tope y orden.** El punto 31 de una reunión: 409 `plan_full`. Orden: `position`, `created_at`, `id`. `position`, en el `POST` y en el `PATCH`, es **el lugar** (1 = el primero) que el punto debe ocupar en ese orden, contando todos los puntos de la reunión: el servicio lo coloca ahí y renumera los puntos de la reunión de 1 a N en la misma transacción (un lugar mayor que N es el último). Sin `position`, un punto nuevo va al final. Así reordenar es un solo `PATCH`, y dos puntos con la misma `position` (los copiados por la 042 llevan 0) no lo estorban. Mover un punto renumera los demás aunque quien lo mueve no pueda editarlos: solo cambia el orden.
- **Fachada.** `set_plan` crea o sustituye (mismo `id`) el primer punto `CLASS` de esa unidad; `clear_plan` lo borra, y es idempotente. Ninguna escribe ya en `club_meeting_unit_plans`. `plans_of` conserva sus dos consultas y su cuenta de hoy (los miembros activos de la unidad), leyendo el primer punto `CLASS` de cada unidad (`DISTINCT ON (unit_id)`). `require_plans_fit` recorre todos los puntos con la tabla de arriba.
- **A quién le toca un punto** (`roll`): los miembros ACTIVE en la lista de la reunión (`on_list`) que quien pregunta puede leer (`narrowed`, y los menores ocultos fuera), por nombre; de una unidad, los que hoy tienen esa `unit_id`. Consultas fijas, sea cual sea el número de puntos: miembros con su renglón de asistencia, inscripciones vivas en las clases de los puntos firmables con su progreso en esos requisitos, y `with_people` para que `can_bulk_sign` no consulte por miembro.
- **Estado de cada uno**, por la primera condición que se cumpla (`reason` es el motivo de salto de la tarea 6):

  | Condición | `state` | `reason` |
  | --- | --- | --- |
  | sin inscripción viva en esa clase | `not_enrolled` | `not_enrolled` |
  | el requisito ya está COMPLETE | `done` | `already_complete` |
  | sin renglón `PRESENT` o `LATE` en esa reunión | `not_present` | `not_present` |
  | es la propia tarjeta | `not_allowed` | `own_enrollment` |
  | inscripción congelada (`portfolio.FROZEN`) | `not_allowed` | `closed` |
  | requisito de horas | `not_allowed` | `hours_only` |
  | `can_bulk_sign` dice que no | `not_allowed` | `not_allowed` |
  | ninguna | `ready` | — |

- **Cuentas.** `members`, `signed` (los `done`) y `ready` salen de `roll` y solo en un punto firmable; en los demás, 0. `can_edit`: quien pregunta puede escribir ese punto. `can_sign`: punto firmable, reunión ni cancelada ni futura (`is_future`) y `may_sign_in_club`.
- Cada alta, cambio o baja llama a `attendance.touch_meeting` y deja la auditoría de hoy (`MEETING_PLAN_SET`, `MEETING_PLAN_CLEAR`) con sus metadatos más `item_id` y `kind`.

En `tests/test_ministry_sweep.py`: el destino gana `plan_item_id` (un punto `NOTE` para todos de su reunión, por SQL); `ITEM = f"{MEETING}/plan/{{plan_item_id}}"`; filas `ROW` con `expected=NO_MEETING` para `POST {MEETING}/plan` (cuerpo: una nota para todos) y `PATCH ITEM`, y al final de las que usan el punto, `DELETE ITEM`; en `_SNAPSHOT`, `club_meeting_unit_plans` se sustituye por `club_meeting_plan_items` (`t.meeting_id IN` las reuniones del club que no son del ministerio).

- [ ] **Step 1: Write the failing tests** (`factory = module_factory("agendaplan")`).

```python
async def test_a_plan_of_several_items(client, factory):
    w = await agenda_world(factory, "several")
    m = await new_meeting(client, w)
    req = w["program"]["requirements"][0]
    bodies = ({"unit_id": None, "kind": "NOTE", "note": "Traer cuerda"},
              {"unit_id": None, "kind": "HONOR", "honor_id": w["honor"]["id"]},
              {"unit_id": w["ua"], "kind": "CLASS", "program_id": w["program"]["id"], "requirement_id": req,
               "note": "requisitos 1 a 3"})
    assert [(await add_item(client, w, m["id"], **body)).status_code for body in bodies] == [201, 201, 201]
    detail = (await call(client, w, "director", "GET", f"/meetings/{m['id']}")).json()
    assert [(i["kind"], i["position"]) for i in detail["plan_items"]] == [("NOTE", 1), ("HONOR", 2), ("CLASS", 3)]
    assert set(detail["plan_items"][0]) == {"id", "kind", "unit", "program", "requirement", "honor", "note",
                                            "position", "members", "signed", "ready", "can_edit", "can_sign"}
    honor, klass = detail["plan_items"][1:]
    assert honor["honor"] == {**w["honor"], "image_url": None} and (honor["members"], honor["can_sign"]) == (0, False)
    assert klass["unit"]["id"] == w["ua"] and klass["program"] == {"id": w["program"]["id"], "name": w["program"]["name"]}
    assert (klass["requirement"], klass["note"]) == ({"id": req, "label": "1.1"}, "requisitos 1 a 3")
    assert [p["unit_id"] for p in detail["plans"]] == [w["ua"]]          # the shape of today, untouched
```

  Las demás:
  - `test_who_writes_which_item` (D10). En una reunión de aventureros: un punto de `ua` → 201 para `director`, `dir_a`, `sec_a`, `cou_a`; 403 para `ins_a`, `a1`, `guardian`, `admin`, `x1`; 404 para `cou_p` (no ve esa reunión); para todos → 201 para `director`, `dir_a`, `sec_a` y 403 para `cou_a`. En una de todo el club: `cou_a` escribe el de `ua` (201), no el de `u0` (403), ni el de `up` (404), ni uno para todos (403), ni pasa el suyo a «para todos» (403); `dir_a` y `sec_a` → 404. Cambiar y borrar siguen la misma tabla. Sin sesión, 401.
  - `test_items_are_validated`: `CLASS` sin `program_id`, `HONOR` con `program_id`, `NOTE` sin `note` → 422 `plan_item_shape`; nota de 201 caracteres → 422; requisito de otra clase → 422 `requirement_not_in_program`; especialidad en borrador → 422 `honor_not_available`; clase en borrador → 404; un campo de más → 422; el punto 31 → 409 `plan_full`; un `item_id` de otra reunión → 404.
  - `test_items_follow_the_ministry_of_the_meeting`: en una reunión de aventureros, una clase de conquistadores → 409 `program_not_in_club_ministry`; un punto de `up` → 409 `unit_ministry_mismatch`; `honor_p` → 409 `program_not_in_club_ministry`, y `honor` entra. Con `honor_p` para todos en una reunión de todo el club, `PATCH {"ministry": "adventurers"}` de la reunión → 409 `program_not_in_club_ministry`.
  - `test_the_old_routes_work_on_the_new_table`: `PUT …/units/{ua}/plan` con el cuerpo de hoy → 200 con las ocho claves de hoy; `plan_items` trae un punto `CLASS` de `ua`; un segundo `PUT` con otra clase conserva el `id` del punto; un `POST …/plan` añade otro `CLASS` para `ua` y `plans` sigue enseñando el primero; `DELETE …/units/{ua}/plan` quita solo el primero y repetido responde 204; `club_meeting_unit_plans` no tiene ninguna fila de esa reunión.
  - `test_the_counts_of_an_item`: punto de `ua` con requisito; `a1` inscrito y PRESENT, `a2` (pasado a `ua`) inscrito y ABSENT, un tercero de `ua` sin inscribir y PRESENT. Como `director`: `(members, signed, ready) == (3, 0, 1)`, y `can_edit` y `can_sign` ciertos; tras firmarle a `a1` por la firma en bloque de hoy, `(3, 1, 0)`. En una reunión de pasado mañana, `can_sign is False`. Un punto `CLASS` sin requisito: tres ceros y `can_sign is False`.
  - `test_moving_an_item_makes_room`: con tres puntos `a`, `b`, `c` (lugares 1, 2, 3), `PATCH c {"position": 1}` deja el detalle en `c`, `a`, `b` con `position` 1, 2, 3; `PATCH c {"position": 99}` lo devuelve al final; un `POST` con `position: 1` entra el primero. Con dos puntos puestos por SQL en `position = 0` (los de la copia), `PATCH` del segundo con `position: 1` lo deja el primero y los dos quedan en 1 y 2. `position: 0` → 422.
  - `test_plan_items_add_no_query_per_item`: el detalle con dos puntos firmables y con seis cuesta las mismas consultas (el contador de `test_plans_add_no_query_per_unit`).
  - `test_every_change_of_the_plan_is_told`: alta, cambio y baja de un punto, y el `PUT` y el `DELETE` antiguos, dejan a `a1` `[{"kind": "agenda", "id": <club>}]` y mueven `updated_at` de la reunión.

- [ ] **Step 2: Run them.** `PYTEST tests/test_agenda_plan.py -q` → FAIL (404: la ruta `…/plan` no existe).
- [ ] **Step 3: Implement** `plan_sign.py` (`is_signable`, `candidate_state`, `roll`).
- [ ] **Step 4: Implement** los puntos en `meeting_plans.py`, la fachada, `plan_items` en el detalle y las tres rutas.
- [ ] **Step 5: Run.** `PYTEST tests/test_agenda_plan.py tests/test_meeting_plans.py tests/test_ministry_meetings.py tests/test_ministry_sweep.py tests/test_meeting_sheet.py tests/test_agenda_meetings.py -q` → PASS; `tests/test_meeting_plans.py` y `tests/test_ministry_meetings.py` sin más cambios que el de la tarea 3.
- [ ] **Step 6: Commit.** `feat(agenda): el plan del día, con puntos para todos y por unidad`

---

### Task 5: La agenda de una persona (D4)

**Files:**
- Create: `backend/app/services/agenda.py`
- Modify: `backend/app/schemas/agenda.py`, `backend/app/routers/users.py` (tras `get_user_attendance` 553), `backend/tests/test_ministry_sweep.py` (`TABLE`)
- Test: `backend/tests/test_agenda_person.py`

**Interfaces:**
- Consumes: `_get_portfolio_user_or_404`, `_may_read_club_attendance` (sin cambios); `attendance.meeting_sight`, `on_list`; `unit_service.counselor_unit_ids`; `rbac.PROFILE_STAFF_ROLES`; `club_time.today_in`; `locales.best_locale`, `LOCALE_PATTERN`; `ministry_service.refs_by_id`; `PlanRef`, `PlanHonorRef` (tarea 4).
- Produces:
  - `schemas/agenda.py`: `AgendaClub(id, name, time_zone)`; `AgendaRequirement(id, label, text)`; `AgendaPlanItem(id, kind, scope: Literal["all", "unit"], unit: UnitRef | None, program: PlanRef | None, requirement: AgendaRequirement | None, honor: PlanHonorRef | None, note, enrollment_id: str | None, done: bool)`; `AgendaEntry(id, held_on, ends_on, starts_at, ends_at, kind, title, place, bring, programme, ministry, cancelled: bool, cancel_reason, updated_at, plan: list[AgendaPlanItem])`; `AgendaOut(club: AgendaClub, entries: list[AgendaEntry])`.
  - `agenda.DEFAULT_DAYS = 60`, `MAX_DAYS = 180`.
  - `agenda.window(today: date, starts_on: date | None, ends_on: date | None) -> tuple[date, date]` (pura; 422 `invalid_range` si `to` es anterior a `from`; un `to` más lejano que el tope se recorta).
  - `async agenda.entries_for(db, person: User, club: Organization, starts_on: date, ends_on: date, *, locale: str | None = None) -> list[AgendaEntry]`: no mira quién pregunta; la usa también la tarea 7.
  - `async agenda.person_agenda(db, person, club, *, starts_on, ends_on, locale) -> AgendaOut`.
  - `GET /api/v1/users/{user_id}/agenda`: `club_id: uuid.UUID`, `from`, `to`, `locale` (patrón `LOCALE_PATTERN`, 35).

Decisiones:

- **Quién lee:** `_get_portfolio_user_or_404` y `_may_read_club_attendance`, tal cual; si falla una, 404 `user_not_found`. Un club que no existe, 404 como hoy.
- **Qué reuniones,** siempre respecto de la persona **de la agenda**, no de quien pregunta:

  | La persona… | Ve las reuniones… |
  | --- | --- |
  | tiene membresía ACTIVE en ese club | de todo el club y del ministerio de su membresía (`on_list`) |
  | dirige unidades de ese club | de todo el club y de los ministerios de esas unidades |
  | es personal (cuenta ACTIVE de ese club con un rol de `PROFILE_STAFF_ROLES`) | de todo el club y las de su `meeting_sight` |
  | nada de lo anterior | ninguna: `entries` vacío |

- **Qué puntos:** los «para todos» (`scope: "all"`) y los de la unidad de su membresía o de las que dirige (`scope: "unit"`). En un `CLASS`: `enrollment_id` de su inscripción viva en esa clase, o nulo; `done` si ese requisito está COMPLETE; `requirement.text` en el idioma pedido (`best_locale`; sin `locale`, español). Los nombres de clase y especialidad, los de origen.
- **Ventana:** `from` por defecto es hoy en la zona del club; `to`, `from` + 60 días. `to` anterior a `from` → 422 `invalid_range`. `to` a más de 180 días de `from` **se recorta** a `from` + 180, sin error: el diseño habla de un tope, y la web calcula `to` con el día del aparato, que puede ir uno o dos días por delante del día del club. Entra toda reunión que toque la ventana: `held_on <= to` y `coalesce(ends_on, held_on) >= from`. Orden: `held_on`, `starts_at` (sin hora primero), `created_at`.
- **Canceladas:** salen, con `cancelled: true` y su motivo. **Nunca:** `notes`, cuentas, asistentes, hoja, quién la creó, ni puntos de otras unidades; los modelos son cerrados.
- Consultas fijas, sea cual sea el número de reuniones: reuniones, puntos, enunciados, inscripciones con su progreso.

En `tests/test_ministry_sweep.py`, `TABLE` gana `Row(PERSON, "GET", f"{API}/users/{{user_id}}/agenda", params=<club_id>)`.

- [ ] **Step 1: Write the failing tests** (`factory = module_factory("agendaperson")`).

```python
ENTRY = {"id", "held_on", "ends_on", "starts_at", "ends_at", "kind", "title", "place", "bring", "programme",
         "ministry", "cancelled", "cancel_reason", "updated_at", "plan"}
ITEM = {"id", "kind", "scope", "unit", "program", "requirement", "honor", "note", "enrollment_id", "done"}

async def test_what_a_member_sees(client, factory):
    w = await agenda_world(factory, "member")
    club, req = w["club"]["id"], w["program"]["requirements"][0]
    whole = await new_meeting(client, w, starts_at="16:00", place="Templo", bring="Biblia", notes="Solo personal",
                              programme=[{"time": "16:00", "title": "Marchas"}])
    await new_meeting(client, w, actor="cou_p", held_on=(DAY + timedelta(days=7)).isoformat())   # pathfinders
    for body in ({"unit_id": None, "kind": "HONOR", "honor_id": w["honor"]["id"]},
                 {"unit_id": w["ua"], "kind": "CLASS", "program_id": w["program"]["id"], "requirement_id": req},
                 {"unit_id": w["u0"], "kind": "NOTE", "note": "De otra unidad"}):
        assert (await add_item(client, w, whole["id"], **body)).status_code == 201
    card = await enroll_class(client, w["a1"], w["program"])
    seen = (await agenda_of(client, w["a1"], w["a1"], club)).json()
    assert seen["club"] == {"id": club, "name": w["club_name"], "time_zone": "America/Matamoros"}
    [entry] = seen["entries"]
    assert set(entry) == ENTRY and all(set(item) == ITEM for item in entry["plan"])
    assert (entry["starts_at"], entry["place"], entry["bring"], entry["cancelled"]) == ("16:00", "Templo", "Biblia", False)
    assert [(i["kind"], i["scope"]) for i in entry["plan"]] == [("HONOR", "all"), ("CLASS", "unit")]
    assert entry["plan"][1]["requirement"] == {"id": req, "label": "1.1", "text": "Requisito 1"}
    assert (entry["plan"][1]["enrollment_id"], entry["plan"][1]["done"]) == (card["id"], False)
    assert "Solo personal" not in json.dumps(seen)
    assert (await agenda_of(client, w["guardian"], w["a1"], club)).json() == seen
```

  Las demás:
  - `test_which_meetings_each_person_gets`: con una reunión de todo el club, una de aventureros y una de conquistadores, cada quien pide la suya: `a1`, `a2`, `sec_a`, `ins_a`, `dir_a`, `cou_a` → todo el club y aventureros; `p1`, `cou_p` → todo el club y conquistadores; `n1` → solo la de todo el club; `director` → las tres. Puesto `cou_p` además al frente de `ua`, las tres.
  - `test_who_reads_the_agenda_of_a_person` (D10): la de `a1` → 200 para `a1`, `guardian`, `director`, `dir_a`, `ins_a`, `admin`; 404 `user_not_found` para `waiting`, `a2`, `cou_a`, `cou_p`, `sec_a`, `x1`; 401 sin sesión. Con `consent_status = 'REJECTED'`, `guardian` → 404. Con `a1` nacido hace 20 años y `is_minor = false`, `guardian` → 404.
  - `test_another_club_is_an_empty_agenda`: `x1` pide la suya con el `club_id` del club de `w` → 200 con `entries == []`; con un `club_id` que no existe → 404.
  - `test_the_card_of_a_class_item`: firmado el requisito, `done is True`; sin inscripción, `enrollment_id is None` y `done is False`; una inscripción retirada no cuenta; con `locale=en` y un enunciado en inglés puesto por SQL, `text` es el inglés, y con `locale=fr` vuelve al español; `locale=x` → 422.
  - `test_what_never_leaves`: con la lista pasada, puntos y hoja congelada, el JSON de la agenda de `a1` no contiene el nombre ni el id de `a2`, ni `membership_id`, `attendees`, `counts`, `notes`, `sheet`, `unit_points`, `created_at`.
  - `test_a_cancelled_meeting_stays`: sale con `cancelled is True` y `cancel_reason == "Lluvia"`; borrada, deja de salir.
  - `test_the_window` (`agenda.window` pura y la ruta): sin parámetros, de hoy a hoy + 60; solo `to`; solo `from` → `from` + 60; `to < from` → 422 `invalid_range`; 180 días entra tal cual, y 181 o 400 se recortan a 180 (200, y una reunión puesta por SQL en `from` + 181 no sale). Una salida que empezó ayer y acaba mañana (`ends_on`, por SQL) sale hoy.
  - `test_today_is_the_day_of_the_club`: con `club_time.utcnow` sustituido por el domingo 14 de marzo de 2027 a las 04:30 UTC, una reunión con `held_on` sábado 13 puesta por SQL sale en un club de `America/Matamoros` y no en uno sin zona.
  - `test_the_agenda_costs_the_same_queries`: con dos reuniones y con ocho, cada una con tres puntos, las mismas consultas.

- [ ] **Step 2: Run them.** `PYTEST tests/test_agenda_person.py -q` → FAIL (404: la ruta no existe).
- [ ] **Step 3: Implement** los modelos, `agenda.py` y la ruta.
- [ ] **Step 4: Run.** `PYTEST tests/test_agenda_person.py tests/test_person_reads.py tests/test_ministry_sweep.py -q` → PASS.
- [ ] **Step 5: Commit.** `feat(agenda): la agenda de una persona en su club`

---

### Task 6: Firmar a los presentes (D6)

**Files:**
- Modify: `backend/app/services/club_classes.py` (`block_sign` 502), `backend/app/services/plan_sign.py`, `backend/app/schemas/agenda.py`, `backend/app/routers/secretaria.py`, `backend/tests/test_ministry_sweep.py` (`TABLE`)
- Test: `backend/tests/test_agenda_sign.py`

**Interfaces:**
- Consumes: `plan_sign.roll`, `is_signable`, `Candidate` y `meeting_plans.get_item` (tarea 4); `attendance.require_active` (tarea 3), `is_future`, `lock_meeting`, `meeting_sight`, `reading_scope`; `notifications.queue_block_signed`; `rbac.may_sign_in_club`, `led_unit_ids`.
- Produces:
  - `async club_classes.sign_cells(db, actor, club, program: Program, cells: list[tuple[uuid.UUID, uuid.UUID]], *, note: str | None, request, audit: dict | None = None) -> BlockSignOut`: el cuerpo de `block_sign` desde la carga de inscripciones; **no confirma** y suma `audit` a los metadatos de cada fila `REQUIREMENT_REVIEW`. `block_sign` queda en: permiso, `club_program`, `sign_cells` y `commit` si firmó algo.
  - `schemas/agenda.py`: `PlanCandidate(membership_id, name, unit: UnitRef | None, attendance: AttendanceStatus | None, state: Literal["ready", "done", "not_present", "not_enrolled", "not_allowed"])`; `PlanCandidates(members: list[PlanCandidate])`; `PlanSignIn(membership_ids: list[UUID] | None (1–500, sin repetir), note: str | None (200))`, `extra: forbid`; `PlanSkipReason` (los nueve motivos); `PlanSkipped(membership_id, reason)`; `PlanSignOut(signed: int, skipped: list[PlanSkipped])`.
  - `plan_sign.MEETING_NOT_YET = "meeting_not_yet"`, `PLAN_ITEM_NOT_SIGNABLE = "plan_item_not_signable"`.
  - `async plan_sign.candidates(db, actor, club, meeting, item) -> PlanCandidates`.
  - `async plan_sign.sign_present(db, actor, club, meeting, item, sight, payload: PlanSignIn, request) -> tuple[PlanSignOut, dict[uuid.UUID, int]]` (lo segundo: firmas por inscripción, para los avisos). No confirma.
  - Rutas: `GET /{club_id}/meetings/{meeting_id}/plan/{item_id}/candidates` y `POST …/plan/{item_id}/sign`.

Decisiones:

- **Quién entra.** Las dos rutas pasan por `_club_for_reader` y `meeting_sight` (un instructor no pasa lista y aun así firma): 403 sin nómina, 404 si no ve la reunión o el punto no es de ella. El `POST` pide además `may_sign_in_club`: 403 con el texto de la firma en bloque (`SIGN_FORBIDDEN`). La secretaría que no dirige ninguna unidad lee la lista, con todos en `not_allowed`, y no firma.
- **Orden de rechazos del `POST`:** 401, 403, 404, 422 `plan_item_not_signable`, y ya con la reunión bloqueada (`lock_meeting`, para que una lista que se está guardando termine antes) 409 `meeting_cancelled` y 409 `meeting_not_yet`. El `GET` de un punto no firmable también responde 422; de una reunión cancelada o futura responde 200.
- **A quién se firma.** `roll` da los candidatos. Sin `membership_ids`, todos; con ella, solo esos. Los `ready` de la selección van a `sign_cells` con `audit={"meeting_id": …, "plan_item_id": …}`; los demás salen en `skipped`, en el orden de la lista, con el `reason` de la tabla de la tarea 4. Un id pedido que no es candidato (de otra unidad, de otro club, fuera de la lista o de lo que se puede leer) sale al final con `not_found`. Lo que `sign_cells` salte por una carrera se pasa tal cual, por miembro.
- **Avisos y en vivo.** La ruta hace lo que la de la firma en bloque: `since = utcnow()`, `sign_present`, `notifications.queue_block_signed` con las firmas por inscripción, y un solo `commit`. El aviso en vivo es el `enrollment` que ya anota `portfolio.touch`; no hay aviso de agenda.

En `tests/test_ministry_sweep.py`, antes de la fila que borra el punto: `Row(ROW, "GET", f"{ITEM}/candidates", expected=NO_MEETING, director=(422, "plan_item_not_signable"))` y la misma para `POST f"{ITEM}/sign"` con cuerpo `{}`.

- [ ] **Step 1: Write the failing tests** (`factory = module_factory("agendasign")`). `_saturday(client, w)` es un ayudante del archivo: pasa `a2` a `ua`, inscribe a `a1` y a `a2` en `w["program"]`, crea una reunión de aventureros de hoy con un punto `CLASS` para `ua` con el primer requisito, y devuelve `(meeting, item)`.

```python
async def test_signing_those_present(client, factory):
    w = await agenda_world(factory, "present")
    meeting, item = await _saturday(client, w)
    base, (a1, a2) = f"/meetings/{meeting['id']}/plan/{item['id']}", (w["a1"]["membership_id"], w["a2"]["membership_id"])
    empty = await call(client, w, "cou_a", "POST", f"{base}/sign", {})
    assert empty.json() == {"signed": 0, "skipped": [{"membership_id": m, "reason": "not_present"} for m in (a1, a2)]}
    await take_list(client, w, meeting["id"], {"a1": "LATE", "a2": "ABSENT"})
    listed = (await call(client, w, "cou_a", "GET", f"{base}/candidates")).json()["members"]
    assert [(m["membership_id"], m["attendance"], m["state"]) for m in listed] == [
        (a1, "LATE", "ready"), (a2, "ABSENT", "not_present")]
    assert set(listed[0]) == {"membership_id", "name", "unit", "attendance", "state"}
    done = await call(client, w, "cou_a", "POST", f"{base}/sign", {"note": "Visto en la reunión"})
    assert done.json() == {"signed": 1, "skipped": [{"membership_id": a2, "reason": "not_present"}]}
    again = await call(client, w, "cou_a", "POST", f"{base}/sign", {})
    assert again.json()["skipped"][0] == {"membership_id": a1, "reason": "already_complete"}
    [trail] = await fetch_all("SELECT metadata_json FROM audit_log WHERE action = 'REQUIREMENT_REVIEW'"
                              " AND metadata_json->>'meeting_id' = :m", m=meeting["id"])
    assert (trail["metadata_json"]["plan_item_id"], trail["metadata_json"]["decided_via"]) == (item["id"], "block_sign")
```

  Las demás:
  - `test_only_the_chosen_ones`: con `a1` y `a2` PRESENT, `{"membership_ids": [a1]}` firma uno y `skipped == []`; pedir a `p1` (fuera de la lista) y un id inventado → los dos `not_found`; pedir a `a2` cuando está ABSENT → `not_present`; ninguno es un error (200).
  - `test_who_signs_whom` (D10), con `a1` PRESENT: `ready` para `cou_a`, `ins_a`, `dir_a` y `director`; `not_allowed` para `sec_a` y para `admin`, y el `POST` de los dos → 403; `cou_p` → 404 (no ve esa reunión); `a1`, `guardian`, `x1` → 403; 401 sin sesión. Con un punto para todos, la lista de `cou_a` solo trae a los de `ua`. `cou_a`, puesto en su propia unidad e inscrito, sale `not_allowed` para sí mismo y `own_enrollment` al firmar. Con la carta de la iglesia exigida y sin ella, `cou_a` no tiene a `a1` (menor) en la lista, pedirlo da `not_found`, y `a2` (adulto) sigue `ready`.
  - `test_the_unit_of_today_decides`: pasada la lista con `a1` PRESENT, `a1` pasa a `u0`: para `cou_a` y para `director` deja de estar en la lista de ese punto, `members` baja en uno y pedirlo da `not_found`. De vuelta en `ua`, `ready`.
  - `test_when_nothing_is_signed`: reunión cancelada → 409 `meeting_cancelled`; de pasado mañana → 409 `meeting_not_yet`; punto `CLASS` sin requisito, `HONOR` y `NOTE` → 422 `plan_item_not_signable` en las dos rutas; clase cuyo requisito es de horas (`hours_positions`) → `not_allowed` en la lista y `hours_only` al firmar; inscripción CERTIFIED → `closed`.
  - `test_signing_tells_like_the_block_sign` (`mails` de `tests/join_helpers.py`, `listening`): `a1` recibe en la campana el aviso de requisitos aprobados de la firma en bloque; firmado el último requisito, el aviso y el correo de «lista»; `a1`, `guardian` y `cou_a` oyen `[{"kind": "enrollment", "id": …}]` y nadie oye `agenda`.
  - `test_the_core_does_not_commit`: `sign_cells` dentro de una sesión que se deshace no deja nada firmado; `tests/test_club_classes.py` pasa sin modificar.

- [ ] **Step 2: Run them.** `PYTEST tests/test_agenda_sign.py -q` → FAIL (404: las rutas no existen).
- [ ] **Step 3: Implement** `sign_cells` y deja `block_sign` sobre él. `PYTEST tests/test_club_classes.py tests/test_live.py -q` → PASS sin tocar esos archivos.
- [ ] **Step 4: Implement** `candidates`, `sign_present` y las dos rutas.
- [ ] **Step 5: Run.** `PYTEST tests/test_agenda_sign.py tests/test_agenda_plan.py tests/test_club_classes.py tests/test_notifications.py tests/test_ministry_sweep.py tests/test_leader_verification.py -q` → PASS.
- [ ] **Step 6: Commit.** `feat(agenda): firmar el requisito del día a los presentes`

---

### Task 7: El calendario (D5)

**Files:**
- Create: `backend/app/services/ics.py`, `backend/app/services/agenda_feed.py`, `backend/app/routers/agenda.py`
- Modify: `backend/app/routers/users.py` (tras la ruta de la tarea 5), `backend/app/main.py` (registro, línea 87), `backend/app/monitoring.py` (`before_send` 41), `backend/app/routers/live.py` (`NoTicketInAccessLog.filter` 75), `backend/app/rate_limit.py` (tras `FOLDER_PDF_LIMIT` 238), `docs/RATE_LIMITS.md`
- Test: `backend/tests/test_ics.py`, `backend/tests/test_agenda_feed.py`

**Interfaces:**
- Consumes: `agenda.entries_for` (tarea 5); `rbac.consented_children`, `club_of_person` (tarea 2); `club_time.to_utc`, `today_in`; `AgendaFeed` (tarea 1); `security.generate_url_token`, `sha256_hex`; `attendance.KIND_LABELS`; `rate_limit.PersonLimit`.
- Produces:
  - `ics.py` (sin base de datos ni FastAPI): `IcsEvent` (dataclass congelada: `uid`, `summary`, `day: date`, `last_day: date | None`, `starts_at: time | None`, `ends_at: time | None`, `zone: str | None`, `location: str | None`, `description: str | None`, `cancelled: bool`, `stamp: datetime`); `DEFAULT_HOURS = 2`; `escape(text: str) -> str`; `fold(line: str) -> str`; `event_lines(event: IcsEvent) -> list[str]` (sin plegar); `calendar(name: str, events: Iterable[IcsEvent]) -> bytes`.
  - `agenda_feed.py`: `BACK_DAYS = 30`, `AHEAD_DAYS = 180`, `FEED_PATH = "/api/v1/agenda/feed/"`, `FEED_NOT_FOUND = "feed_not_found"`; `seal(secret: str) -> str`, `unseal(value: str) -> str | None`; `feed_url(secret: str) -> str`; `async create(db, user: User) -> tuple[str, datetime]` (url, `created_at`); `async show(db, user: User) -> tuple[str, datetime] | None`; `async owner_of(db, secret: str) -> User | None`; `summary(entry: AgendaEntry, club_name: str) -> str`, `description(entry: AgendaEntry) -> str | None` (puras); `async calendar_of(db, person: User) -> bytes`.
  - `schemas/agenda.py`: `FeedOut(url: str, created_at: datetime)`.
  - `rate_limit.AGENDA_FEED_LIMIT = PersonLimit("agenda-feed", "120/hour")`.
  - `monitoring.hide_feed_secret(text: str) -> str`: lo que sigue a `/agenda/feed/` hasta `?`, `#` o un espacio pasa a `[REDACTED]`.
  - Rutas: `POST` y `GET /api/v1/users/{user_id}/agenda/feed`; `GET /api/v1/agenda/feed/{secret}.ics` en `routers/agenda.py` (prefijo `/api/v1/agenda`), sin sesión.

Decisiones:

- **El enlace.** Solo la propia persona: otro `user_id` → 404 `user_not_found`, sea quien sea quien pregunta. `POST` (200) crea o sustituye la fila (`INSERT … ON CONFLICT (user_id) DO UPDATE`) con un secreto nuevo de `generate_url_token`: el anterior deja de encontrarse en ese instante. `GET` sin fila, o con una copia que ya no se puede abrir, → 404 `feed_not_found`. Las dos respuestas llevan `Cache-Control: no-store`. `url` = `settings.PUBLIC_BASE_URL` sin barra final + `FEED_PATH` + secreto + `.ics`.
- **La copia cifrada** es la del pase de evento (AES-GCM con una clave HKDF-SHA256) con su propio `info`, `adventist.club/agenda-feed/v1`, derivada de `JWT_SECRET`: un pase y un enlace nunca comparten clave, y no hay variable nueva.
- **La lectura.** Se busca por `sha256_hex`; si no hay fila o la cuenta no está ACTIVE: `HTTPException(404, "Not Found")`, el mismo cuerpo que una ruta que no existe. Después `AGENDA_FEED_LIMIT.hit(user.id)` (un 404 no gasta) y se arma. Respuesta: `text/calendar; charset=utf-8`, `Cache-Control: private, max-age=900`.
- **Qué trae** (`calendar_of`): la agenda de la persona en `club_of_person` y la de cada hijo de `consented_children` en el suyo, cada una de 30 días atrás a 180 adelante contando desde el hoy de su club. Una reunión que sale por varios es un solo evento, con la unión de sus puntos (por `id`). Sin club y sin hijos, un calendario válido sin eventos.
- **El texto,** fijo y en español. Título: `Cancelada: ` si lo está + el título (o `KIND_LABELS[kind]` si no tiene) + ` (<club>)`. Descripción, por bloques separados por un renglón en blanco y solo los que tienen algo: `Motivo: <motivo>` (solo cancelada); `Qué llevar: <bring>`; `Programa:` y un renglón por línea (`16:00 Marchas`, o solo el título); `Plan del día:` y un renglón por punto, `• <clase> · <etiqueta del requisito>`, `• <clase>`, `• Especialidad: <nombre>` o `• <nota>`, con ` — <nota>` detrás cuando un punto de clase o especialidad la lleva. Nunca un nombre de persona ni de unidad, ni `notes`.
- **El archivo.** Cabecera: `BEGIN:VCALENDAR`, `VERSION:2.0`, `PRODID:-//adventist.club//Agenda del club//ES`, `CALSCALE:GREGORIAN`, `METHOD:PUBLISH`, `X-WR-CALNAME:Agenda del club`. Evento, en este orden: `UID` (`<id de la reunión>@adventist.club`, que `IcsEvent.uid` ya trae entero), `DTSTAMP` y `LAST-MODIFIED` (`updated_at` en UTC), `DTSTART`, `DTEND`, `SUMMARY`, `LOCATION` y `DESCRIPTION` si hay, `STATUS:CANCELLED` o `STATUS:CONFIRMED`. Renglones con CRLF.

  | Caso | `DTSTART` / `DTEND` |
  | --- | --- |
  | Sin hora (o sin zona) | `;VALUE=DATE:` el día, y el día siguiente al último (`last_day` o `day`) |
  | Con hora | instantes UTC `AAAAMMDDTHHMMSSZ` por `club_time.to_utc`. Fin: `ends_at` del último día; sin `ends_at`, inicio + 2 horas; sin `ends_at` y con `last_day`, las 00:00 locales del día siguiente al último |

- **Escapado y plegado.** `\` → `\\`, `;` → `\;`, `,` → `\,`, salto de línea → `\n`, y `\r` fuera. Ningún renglón pasa de 75 octetos; los de continuación empiezan con un espacio, que cuenta; nunca se parte un carácter de varios octetos.
- **El secreto fuera de los registros.** `NoTicketInAccessLog.filter` pasa además la dirección por `hide_feed_secret`. `before_send` (también como `before_send_transaction`) la aplica a `request.url`, a `transaction` y al `message` de cada miga.
- **`docs/RATE_LIMITS.md`:** `| (sin variable) | 120/hour | Por enlace (id de la cuenta dueña): GET /agenda/feed/{secreto}.ics |`.

- [ ] **Step 1: Write the failing tests: el módulo puro** (`tests/test_ics.py`, sin base).

```python
def _event(day, zone="America/Matamoros", **more):
    return ics.IcsEvent(**{"uid": "m1@adventist.club", "summary": "Reunión (Club)", "day": day, "last_day": None,
                           "starts_at": time(16, 0), "ends_at": None, "zone": zone, "location": None,
                           "description": None, "cancelled": False,
                           "stamp": datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc), **more})

def _times(event):
    lines = ics.event_lines(event)
    return next(l for l in lines if l.startswith("DTSTART")), next(l for l in lines if l.startswith("DTEND"))

def test_the_hour_on_both_sides_of_the_change():
    dst = {date(2027, 3, 13): "22", date(2027, 3, 20): "21", date(2027, 11, 6): "21", date(2027, 11, 13): "22"}
    for day, hour in dst.items():
        assert _times(_event(day))[0] == f"DTSTART:{day:%Y%m%d}T{hour}0000Z", day
        assert _times(_event(day, "America/Mexico_City"))[0] == f"DTSTART:{day:%Y%m%d}T220000Z", day
    assert _times(_event(date(2027, 3, 20))) == ("DTSTART:20270320T210000Z", "DTEND:20270320T230000Z")
    camp = _event(date(2027, 3, 13), last_day=date(2027, 3, 14), ends_at=time(12, 0))   # ends after the change
    assert _times(camp) == ("DTSTART:20270313T220000Z", "DTEND:20270314T170000Z")
    assert _times(_event(date(2027, 3, 13), last_day=date(2027, 3, 14)))[1] == "DTEND:20270315T050000Z"
```

  - `test_lines_fold_at_75_octets`: `fold("SUMMARY:" + "ñ" * 100)` partido por `\r\n` da varios renglones, ninguno de más de 75 octetos (`len(line.encode())`), todos menos el primero empiezan por un espacio, y quitando ese espacio y uniéndolos vuelve el texto entero; un renglón corto no cambia.
  - `test_all_day_and_outings`: sin hora, `DTSTART;VALUE=DATE:20270313` y `DTEND;VALUE=DATE:20270314`; con `last_day` 15 de marzo, `DTEND;VALUE=DATE:20270316`; con hora y `zone=None`, también de día completo.
  - `test_text_is_escaped`: `escape("Biblia; pañoleta, cuerda\r\ny \\ agua") == "Biblia\\; pañoleta\\, cuerda\\ny \\\\ agua"`.
  - `test_a_cancelled_event`: `cancelled=True` → `STATUS:CANCELLED`; si no, `STATUS:CONFIRMED`.
  - `test_the_calendar_wrapper`: `calendar("Agenda del club", [])` empieza por `BEGIN:VCALENDAR\r\nVERSION:2.0\r\n`, acaba en `END:VCALENDAR\r\n` y no tiene ningún `\n` sin `\r`; con dos eventos hay dos `BEGIN:VEVENT`; las propiedades de un evento salen en el orden fijado, con `DTSTAMP:20270102T030405Z`.

- [ ] **Step 2: Write the failing tests: el enlace y la lectura** (`factory = module_factory("agendafeed")`). `_link(client, person)` hace el `POST` y devuelve la ruta del enlace; `_events(body)` desdobla los renglones y devuelve un diccionario por `VEVENT`.

```python
async def test_a_regenerated_link_kills_the_old_one(client, factory, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://api.test/")
    w = await agenda_world(factory, "regen")
    mine, headers = f"/api/v1/users/{w['a1']['id']}/agenda/feed", w["a1"]["headers"]
    first = await client.post(mine, headers=headers)
    assert first.status_code == 200 and set(first.json()) == {"url", "created_at"}
    url = first.json()["url"]
    assert re.fullmatch(r"https://api\.test/api/v1/agenda/feed/[A-Za-z0-9_-]{43}\.ics", url)
    shown = await client.get(mine, headers=headers)
    assert shown.json() == first.json() and shown.headers["cache-control"] == "no-store"
    read = await client.get(url.removeprefix("https://api.test"))
    assert (read.status_code, read.headers["content-type"], read.headers["cache-control"]) == (
        200, "text/calendar; charset=utf-8", "private, max-age=900")
    second = (await client.post(mine, headers=headers)).json()["url"]
    gone, unknown = await client.get(url.removeprefix("https://api.test")), await client.get("/api/v1/agenda/nothing")
    assert second != url and (gone.status_code, gone.json()) == (unknown.status_code, unknown.json()) == (
        404, {"detail": "Not Found"})
    row = await fetch_one("SELECT secret_hash, secret_enc FROM agenda_feeds WHERE user_id = :u", u=uuid.UUID(w["a1"]["id"]))
    secret = second.rsplit("/", 1)[1].removesuffix(".ics")
    assert row["secret_hash"] == sha256_hex(secret) and secret not in row["secret_enc"]
```

  Las demás:
  - `test_the_link_is_only_ones_own`: `GET` antes de crearlo → 404 `feed_not_found`; `guardian`, `director` y `admin` sobre el de `a1`, `POST` y `GET` → 404 `user_not_found`; sin sesión → 401; con la cuenta `SUSPENDED`, la lectura pública → 404.
  - `test_the_feed_of_a_member`: la reunión de `test_what_a_member_sees` sale como un evento con `SUMMARY` = título + ` (<club_name>)`, `LOCATION:Templo`, `DTSTART` igual al instante UTC de las 16:00 de Matamoros de ese día, y una descripción que contiene `Qué llevar: Biblia`, `Programa:`, `16:00 Marchas`, `Plan del día:`, `• Especialidad: <nombre>` y `• <clase> · 1.1`; no contiene `Solo personal`, `De otra unidad` ni el nombre de la unidad. Una reunión sin título se llama `Reunión (<club_name>)`. Cancelada: `STATUS:CANCELLED`, `SUMMARY` empieza por `Cancelada: ` y la descripción por `Motivo: Lluvia`. Borrada, deja de salir.
  - `test_the_feed_of_a_guardian_names_nobody`: `guardian` tutela a `a1` y, en otro club con zona `America/Mexico_City`, a otro menor: el calendario trae las reuniones de los dos clubes, cada una con su club entre paréntesis y su hora según su zona. Tutelando además a `a2` (menor, en `u0`), una reunión con un punto de `ua` y otro de `u0` sale una sola vez, con los dos puntos. El cuerpo no contiene el nombre de ningún hijo, de ninguna unidad ni de `guardian`.
  - `test_a_withdrawn_consent_leaves_the_feed`: con `consent_status = 'REJECTED'`, la lectura siguiente del mismo enlace no trae ningún evento; lo mismo con la membresía de `a1` en `ENDED`, y con `a1` ya mayor de edad.
  - `test_the_feed_window`: por SQL, reuniones a −31, −30, +180 y +181 días de hoy: salen las de −30 y +180.
  - `test_the_hierarchy_gets_no_club_in_its_feed`: el calendario de `admin` no tiene eventos aunque el club de su territorio tenga reuniones.
  - `test_120_reads_an_hour_per_link` (`limits_on` de `tests/test_rate_limit.py`): 120 lecturas con 200, la 121 con 429 y `Retry-After`; el enlace de otra persona, 200; un secreto que no existe, 404 las veces que sea.
  - `test_the_secret_stays_out_of_logs_and_sentry` (sin base): por `NoTicketInAccessLog`, la línea de `GET /api/v1/agenda/feed/SECRETO.ics` (con y sin consulta) sale como `/api/v1/agenda/feed/[REDACTED]`, y las de otras rutas, igual que hoy; `before_send` sobre `{"request": {"url": "https://api.test/api/v1/agenda/feed/SECRETO.ics"}, "transaction": "/api/v1/agenda/feed/SECRETO.ics", "breadcrumbs": {"values": [{"message": "GET /api/v1/agenda/feed/SECRETO.ics"}]}}` no deja `SECRETO` en `str(evento)`, tampoco por `before_send_transaction`.
  - `test_the_copy_opens_only_with_its_key`: `unseal(seal("abc")) == "abc"`; con otro `JWT_SECRET`, con el valor retocado y con un pase de `event_pass.encrypt` → `None`.

- [ ] **Step 3: Run them.** `PYTEST tests/test_ics.py tests/test_agenda_feed.py -q` → FAIL (`app.services.ics` no existe).
- [ ] **Step 4: Implement** `ics.py`.
- [ ] **Step 5: Implement** `agenda_feed.py`, el límite, las tres rutas y su registro en `main.py`; después `hide_feed_secret`, su uso en el filtro del registro y en `before_send`, y la fila de `docs/RATE_LIMITS.md`.
- [ ] **Step 6: Run.** `PYTEST tests/test_ics.py tests/test_agenda_feed.py tests/test_live.py tests/test_core.py tests/test_rate_limit.py tests/test_agenda_person.py -q` → PASS.
- [ ] **Step 7: Commit.** `feat(agenda): el calendario de cada persona, por un enlace secreto`

---

### Task 8: Qué ve cada rol, la consulta de la copia y el estado (D10, Riesgos, Publicación)

**Files:**
- Create: `backend/tests/test_agenda_roles.py`
- Modify: `docs/ESTADO.md` (antes de «Pendiente — backend»)

**Interfaces:**
- Consumes: todo lo anterior; `agenda_world` y las llamadas de `agenda_helpers`.
- Produces: nada que otra tarea use.

Cada fila de D10 tiene lo que se permite y lo que se niega en una prueba con nombre (T3 = tarea 3). Las que faltan se escriben aquí:

| Fila de D10 | Se permite | Se niega |
| --- | --- | --- |
| El miembro | T5 `test_what_a_member_sees`; T7 `test_the_feed_of_a_member`; T2 `test_who_hears_the_agenda_of_a_club` | T3 `test_who_changes_a_meeting`; T4 `test_who_writes_which_item`; T6 `test_who_signs_whom`; T5 `test_what_never_leaves` |
| Tutor con consentimiento | T5 `test_who_reads_the_agenda_of_a_person`; T7 `test_the_feed_of_a_guardian_names_nobody` | T5 (`waiting`, consentimiento retirado, hijo mayor); T7 `test_a_withdrawn_consent_leaves_the_feed`; T3 y T6 (403) |
| Quien dirige una unidad | T3 (crea); T4 (puntos de su unidad); T6 (firma a los suyos); T5 `test_which_meetings_each_person_gets` | T3 (no mueve, cancela, borra ni repite); T4 (ni para todos ni otra unidad); T6 `test_the_unit_of_today_decides` |
| Instructor del club | T6 (`ready`); aquí `test_an_instructor_reads_and_signs` | T3 y T4 (403) |
| Secretaría | T3, T4 (su alcance) | T3 y T4 (404 en otro ministerio); T6 (no firma); T1 (no pone la zona) |
| Dirección de todo el club | T1, T3, T4, T6 | aquí `test_the_direction_does_not_reach_another_club` |
| Dirección de un ministerio | T3, T4, T6 (las suyas); aquí `test_a_ministry_direction_reads_the_whole_club_dates` | T3 y T4 (404 en las de otro ministerio y en las de todo el club); T1 (no pone la zona) |
| Asociación y jerarquía | aquí `test_the_hierarchy_reads_as_before` | T3, T4, T6 (403); T2 (sin tema); T7 `test_the_hierarchy_gets_no_club_in_its_feed` |
| Otro club, o sin sesión | T7 (la lectura pública con un secreto) | aquí `test_another_club_and_no_session` |

- [ ] **Step 1: Write the tests** (`factory = module_factory("agendaroles")`).
  - `test_an_instructor_reads_and_signs`: `ins_a` lee su agenda (200, con las reuniones de todo el club y de aventureros), crea su enlace y firma a un presente (`signed == 1`); su `PATCH` de la reunión y su `POST …/plan` → 403.
  - `test_a_ministry_direction_reads_the_whole_club_dates`: `dir_a` no encuentra una reunión de todo el club en `GET …/meetings/{id}` (404, como hoy) y sí la trae su propia agenda, con `plan` y sin `notes`; su `PATCH` sobre ella → 404.
  - `test_the_direction_does_not_reach_another_club`: `director` sobre el club de `x1`: crear una reunión y leer sus reuniones → 403; la agenda de `x1` → 404.
  - `test_the_hierarchy_reads_as_before`: `admin` → 200 en `GET …/meetings` y en el detalle, con `plan_items`, y en la agenda de `a1`; 403 al crear, editar, borrar, repetir, planificar y firmar.
  - `test_another_club_and_no_session`: cada ruta nueva de `/clubs/{club}/meetings/…` (borrar, repetir, las tres del plan, candidatos, firmar) → 403 para `x1` y 401 sin sesión; la agenda de `a1` y su enlace → 404 para `x1` y 401 sin sesión.
- [ ] **Step 2: Run them.** `PYTEST tests/test_agenda_roles.py -q` → PASS. Si una falla, el fallo es del código de su tarea: se corrige allí y se dice en el commit.
- [ ] **Step 3: Add to `docs/ESTADO.md`** la sección «Agenda del club — en la rama, sin desplegar», en español:
  - Qué hay: la tabla de D10; los campos nuevos de la reunión y sus códigos; el plan por puntos y que las rutas antiguas son una fachada; la agenda de una persona; el calendario, con su límite y lo que tapan el registro y Sentry; la firma a los presentes y sus nueve motivos; el aviso `agenda`.
  - Lo que decidió este plan y el diseño dejaba abierto: quién pone la zona (`club_direction_only`), `plan_full`, `invalid_range` y el recorte de la ventana a 180 días, que `position` es un lugar y renumera, que `ends_on` se corre al mover y al repetir, y cuándo termina en el calendario una salida sin hora de fin.
  - Cómo se publica: primero la 042 (ensayada antes en una rama de la base; en producción, solo con la palabra del propietario; en una sola transacción; también en los nodos de evento antes de llevarles el código), después el API, después la consulta de abajo, y al final la web. `PUBLIC_BASE_URL` tiene que ser la dirección pública del API con https: de ella sale el enlace del calendario. Vuelta atrás: publicar el API anterior; la 042 se queda.
  - **La consulta de la copia**, para correr tras desplegar el API. Las dos vacías: no hay nada que pasar. La copia no se repite a ciegas: resucitaría puntos borrados ya con el API nuevo. Los cinco minutos cubren la diferencia de reloj entre el servidor y la base; una fila de esa franja puede estar ya copiada.

```sql
-- 1. Legacy plans the previous API saved after 042 copied them: move each one by hand.
SELECT p.meeting_id, p.unit_id, p.program_id, p.requirement_id, p.note, p.updated_at
FROM club_meeting_unit_plans p
WHERE p.updated_at > (SELECT created_at - interval '5 minutes' FROM audit_log WHERE action = 'MIGRATION_042');
-- 2. Copied items whose legacy plan the previous API removed afterwards: delete each one by hand.
SELECT i.id, i.meeting_id, i.unit_id
FROM club_meeting_plan_items i
WHERE i.kind = 'CLASS' AND i.unit_id IS NOT NULL
  AND i.created_at = (SELECT created_at FROM audit_log WHERE action = 'MIGRATION_042')
  AND NOT EXISTS (SELECT 1 FROM club_meeting_unit_plans p
                  WHERE p.meeting_id = i.meeting_id AND p.unit_id = i.unit_id);
```

  - Límites: el tema `agenda:<club>` lo oye todo el club (más conexiones en un solo proceso); los calendarios ajenos refrescan cada varias horas; los registros de la plataforma de alojamiento guardan la dirección entera del calendario, secreto incluido; rotar `JWT_SECRET` deja los enlaces funcionando pero sin poder volver a enseñarlos (se regeneran).
  - Sin verificar: suscribir el enlace en un teléfono real y ver la hora; una lectura desde un calendario en la nube; el cierre de un despliegue con el tema nuevo abierto; la 042 en una rama de la base de producción.
- [ ] **Step 4: Check the public repository rules** en lo que añadió la rama: ni nombres de personas, ni correos, ni rutas de una máquina. `git diff main --stat` y una lectura de los documentos tocados.
- [ ] **Step 5: Run the whole suite.** `PYTEST -q --deselect tests/test_boot.py::test_boots_with_only_database_url` → PASS, ninguna saltada (las dos pruebas inestables, como dice Global Constraints).
- [ ] **Step 6: Commit.** `feat(agenda): qué ve cada rol y el estado de la agenda del club`

---

## Cobertura del diseño

| Diseño | Tarea |
| --- | --- |
| D1 (columnas, zona horaria, `tzdata`) y D2 | 1 y 3 |
| D3 (puntos, encaje, copia, fachada) | 1 (tabla y copia) y 4 |
| D4 | 5 |
| D5 y D8 (ningún archivo guardado) | 1 (tabla) y 7 |
| D6 | 4 (a quién le toca) y 6 |
| D9 | 2; lo disparan 3 y 4 |
| D10 | 8, con las pruebas de 1 a 7 |
| Contrato, Riesgos, «Listo cuando» (lado del API) y Publicación | 1 a 8 |
| D7 | plan de la web |
