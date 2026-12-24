# Hoja completa de la reunión · backend — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que la lista de una reunión sea la hoja completa: estado «tarde», marcas por miembro configurables por club, puntos que salen de la hoja sin duplicarse, un guardado que fusiona por miembro en vez de reemplazar, programa y plan por unidad, y sesión de 30 días para quien no es administración.

**Architecture:** Los puntos se guardan en la fila de asistencia (`club_attendance.points`), calculados por el API con una copia de la configuración del club congelada en la reunión (`club_meetings.sheet`). Un endpoint nuevo, `PUT …/sheet`, escribe solo los miembros que vienen y compara cada uno contra lo que el cliente veía (`base`); el `PUT …/attendance` de hoy se queda para la app anterior. Las reglas puras (puntos de una fila, validación de la configuración, comparación con `base`) viven en un módulo sin base de datos, `app/services/meeting_sheet.py`, y `attendance.py` las usa.

**Tech Stack:** FastAPI 0.116, SQLAlchemy 2 async + asyncpg, PostgreSQL (Neon en producción), Pydantic 2, pytest + pytest-asyncio + httpx.

**Spec:** `docs/superpowers/specs/2026-12-22-hoja-reunion-design.md` (copia de la del repositorio de la app web). Este plan construye §1 a §10, §12d y el paso 1–2 de §13. El plan hermano, para la app web, es `docs/superpowers/plans/2026-12-23-hoja-reunion-web.md` en `conquistadores-app`; el **contrato** entre los dos es la sección «Contrato con la app web» de abajo.

## Global Constraints

- Todo vive en `backend/`. Comandos desde `backend/` con el entorno de la Tarea 0. Delante de **cada** `pytest` van `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas`; abajo se abrevia como `pytest`.
- Migración: un solo archivo `migrations/036_meeting_sheet.sql`, **idempotente** (`IF NOT EXISTS`, bloques `DO $$`), con cabecera «qué cambia / aplicar antes de desplegar / vuelta atrás» como `035_club_sites.sql`. Los «enums» siguen siendo `varchar` con `CHECK`.
- **Nada cambia para la app anterior**: con la migración aplicada y este código publicado, `PUT …/attendance` con PRESENT / ABSENT / JUSTIFIED responde lo mismo que hoy salvo los campos añadidos, y `tests/test_secretaria.py` pasa sin tocar sus aserciones (solo se le añaden pruebas).
- Valores fijos del diseño, copiados tal cual:
  - Estados: `PRESENT`, `LATE`, `ABSENT`, `JUSTIFIED`. **Asistió** = `PRESENT` o `LATE`.
  - Asistir vale `xp.XP_ATTENDANCE` (5) y no es configurable.
  - `punctuality_points` 0 a 10, de inicio 2; solo la gana `PRESENT`.
  - Marcas: 0 a 6 por club; `label` hasta 24 letras; `points` 0 a 10. Claves reservadas `uniforme` (2, pide asistir), `biblia` (2, pide asistir), `cuota` (0, no pide asistir).
  - Tope por reunión: puntualidad + marcas activas ≤ **20**.
  - Tope por semana: puntos de hoja de un miembro en un club ≤ **50** de lunes a domingo, sin contar los 5 de asistir.
  - Programa: hasta 20 renglones; hora opcional `HH:MM`; título hasta 80 letras.
  - Reunión futura para pasar lista: `held_on` posterior a **mañana** en UTC. Crear una reunión: hasta 180 días adelante.
  - Sesión: token de renovación de **30** días para cuentas que no son de administración; **7** (el valor de hoy) para las de administración.
- El cliente **nunca** envía puntos: los calcula el API con la copia congelada.
- Nadie se borra de una hoja por no venir en un envío.
- Detalles de error nuevos = códigos en `snake_case` que la app lee (lista en el contrato). Los textos en español que ya devuelve `attendance.py` no cambian.
- Cada cambio deja fila en la auditoría con `record_audit`: `ATTENDANCE_RECORD` (uno por miembro cambiado, ahora con marcas), `CLUB_SHEET_UPDATE`, `MEETING_UPDATE`, `MEETING_PLAN_SET`, `MEETING_PLAN_CLEAR`.
- Código y comentarios en inglés; textos al usuario y cabecera de la migración en español: la convención del repositorio.
- Este repositorio es **público**: ningún documento ni comentario lleva rutas de una máquina, correos ni datos personales.
- Reglas del propietario para comandos destructivos (obligatorias, también en cada encargo a un subagente): nunca `rm -r`, `rsync --delete`, `find -delete` ni `git clean -x` con un destino armado con una variable que pueda estar vacía; usar rutas absolutas literales o `${VAR:?}` con prefijo fijo. Copias para comprobar, a una ruta fija del scratchpad de la sesión. Nunca encadenar un comando destructivo tras `;` detrás de un paso que pueda fallar: `&&` y `set -euo pipefail`. Antes de un borrado recursivo, imprimir el destino resuelto y comprobar que está dentro del proyecto o del scratchpad. Si el gancho `guard-destructive.py` bloquea un comando, se arregla la ruta; no se rodea. Los worktrees van dentro del repositorio (`<repo>/.worktrees/<nombre>`).
- No se hace `push`, ni PR, ni se aplica nada a Neon ni a Render sin que el propietario lo pida. La migración contra producción la aplica el propietario (o la pide expresamente).

## Decisiones de este plan que el diseño no fijaba

1. **Al congelar la configuración se recalculan las filas que ya existían en esa reunión** (guardadas por el `PUT …/attendance` anterior, que no pone puntos). Sin esto, una lista empezada con la app vieja y terminada con la nueva quedaría con media unidad sin puntualidad, que es lo que §3 del diseño prohíbe.
2. **La copia «heredada» se pone a las reuniones con fecha anterior al día de la migración o que ya tienen filas.** Una reunión preparada a futuro y aún sin lista se queda sin copia y usará la configuración vigente el día que se pase lista. La marca se hace una sola vez, dentro del bloque que añade la columna.
3. **`unit_id` de las filas anteriores** se rellena una sola vez, en ese mismo bloque, con la unidad actual del miembro: es el mejor dato que hay.
4. **`base` ausente y `base: null` no son lo mismo.** Sin la clave `base`, la entrada se aplica sobre lo que haya (para un cliente que no guarda `base`; la app nueva siempre la envía, también en «Usar lo mío», que reenvía con la `base` puesta al día). Con `base: null`, el cliente dice «yo no veía fila».
5. **Una marca que la copia congelada no tiene rechaza la entrada** (`unknown_mark`), no se descarta en silencio: quien guarda tiene que enterarse.
6. **Tope semanal:** la fila guarda `min(lo calculado, 50 − lo que el miembro ya tiene en otras reuniones del club esa semana)`, y `conduct_points` nunca pasa de `points`.
7. **«Cuenta de administración»** = `user.role` en `security.ADMIN_ROLES`, o cualquier rol vigente de `rbac.effective_roles` en esa lista.
8. **El límite de 180 días** se valida también en `POST /meetings`, no solo en la pantalla.
9. **`editable`** en cada asistente del detalle dice si el guardado aceptaría una entrada de quien pregunta para ese miembro. Lo calcula la misma función que rechaza entradas, para que pantalla y guardado no se contradigan.

## Contrato con la app web

Lo que la app web da por cierto. Cambiar algo de aquí obliga a cambiar el plan hermano. Todas las rutas cuelgan de `/api/v1/clubs/{club_id}` y piden sesión.

### Configuración de la hoja

`GET /sheet-settings` — quien ve el listado del club (`can_view_roster`). `PUT /sheet-settings` — dirección y secretaría del club (`can_record_attendance` sin unidad); 403 para los demás, administración incluida.

```json
{
  "points_enabled": true,
  "punctuality_points": 2,
  "marks": [
    {"key": "uniforme", "label": "Uniforme", "points": 2, "requires_attendance": true, "enabled": true, "reserved": true},
    {"key": "biblia", "label": "Biblia", "points": 2, "requires_attendance": true, "enabled": true, "reserved": true},
    {"key": "cuota", "label": "Cuota", "points": 0, "requires_attendance": false, "enabled": true, "reserved": true}
  ],
  "attendance_points": 5,
  "max_marks": 6,
  "max_mark_points": 10,
  "max_meeting_points": 20,
  "weekly_cap": 50,
  "covered_categories": ["puntualidad", "uniforme"],
  "is_default": true
}
```

- Sin fila guardada, la respuesta son los valores de inicio y `is_default: true`. Un club cuyo ministerio principal es `adventurers` empieza con `points_enabled: false`.
- `covered_categories`: categorías de puntos manuales que la hoja ya da (ver «Puntos manuales»). Trae las que la configuración vigente da y solo si el club ya guardó al menos una hoja con puntos (una reunión con la copia congelada, no heredada y con puntos encendidos); antes de eso `covered_categories` es `[]` y los puntos manuales entran como siempre. Vacía con `points_enabled: false`.
- Cuerpo del `PUT`: `{"points_enabled", "punctuality_points", "marks": [{"key"?, "label", "points", "requires_attendance"?, "enabled"}]}`. La lista **es** el estado nuevo: una marca propia que no viene se quita; una sin `key` es nueva y el API le pone clave (`m-` + 8 hexadecimales). Las tres reservadas tienen que venir; su `requires_attendance` no se cambia (se ignora lo enviado). Respuesta: el mismo objeto de arriba.
- Una marca nueva enviada sin `requires_attendance` queda con `true`. Una `key` repetida en el `PUT` es un 422 genérico de validación.
- Errores 422, `detail`: `sheet_points_over_limit` (puntualidad + activas > 20), `sheet_too_many_marks`, `sheet_reserved_mark_missing`, `sheet_unknown_mark` (una `key` que no es reservada ni existe), `sheet_duplicate_label` (dos nombres iguales sin mirar mayúsculas).

### Reuniones

`POST /meetings` acepta además `programme`. 422 `meeting_too_far` si `held_on` pasa de hoy + 180 días.

`PATCH /meetings/{meeting_id}` — dirección y secretaría. Cuerpo: cualquiera de `title`, `notes`, `programme`. 400 sin nada que cambiar, 409 si el título choca con otra reunión del mismo día y tipo. Respuesta: `MeetingOut`.

`MeetingOut` (listado, creación y detalle) gana:

```json
{"counts": {"present": 9, "late": 2, "absent": 1, "justified": 0},
 "programme": [{"time": "16:00", "title": "Apertura y formación"}, {"time": null, "title": "Clases"}]}
```

`counts.late` viene siempre, también en 0.

`GET /meetings/{meeting_id}` (`MeetingDetail`) gana:

```json
{
  "sheet": {
    "points_enabled": true, "punctuality_points": 2, "attendance_points": 5,
    "marks": [{"key": "uniforme", "label": "Uniforme", "points": 2, "requires_attendance": true}],
    "frozen": true, "legacy": false
  },
  "attendees": [{
    "membership_id": "…", "user_id": "…", "name": "…",
    "unit": {"id": "…", "name": "Águilas"},
    "status": "PRESENT", "marks": ["uniforme", "biblia"], "points": 6,
    "recorded_by_name": "…", "recorded_at": "2026-12-26T22:10:00Z",
    "editable": true
  }],
  "unit_points": [{"unit_id": "…", "name": "Águilas", "points": 61}],
  "plans": [{
    "unit_id": "…", "program_id": "…", "program_name": "Amigo",
    "requirement_id": "…", "requirement_label": "II.3", "note": null,
    "signed": 7, "members": 8
  }]
}
```

- `sheet`: la copia congelada si la reunión ya la tiene (`frozen: true`); si no, la configuración vigente del club, que es la que se congelará al primer guardado. `marks` trae solo las activas. `legacy: true` = reunión anterior a esta función: sin marcas ni puntos de hoja. Una reunión con más de 90 días de antigüedad se congela con los puntos apagados (misma ventana que los puntos manuales).
- `attendees[].points`: los puntos de la fila **además** de los 5 de asistir. 0 sin fila.
- `attendees[].unit`: la unidad guardada en la fila si hay fila; si no, la actual del miembro.
- `attendees[].editable`: si quien pregunta puede guardar a ese miembro (su propia fila, una membresía que ya no está activa, otra unidad o un menor sin la carta → `false`). No depende de la fecha: una reunión posterior a mañana la rechaza entera el guardado (422), y la app decide con la fecha si enseña la hoja.
- Para quien gestiona miembros (`can_manage_members`), `attendees` incluye también las filas de quienes ya no están activos, con `editable: false`. Los demás no las reciben.
- `unit_points`: por unidad guardada en la fila, `5 × asistió + points`. Lista vacía con `sheet.points_enabled: false`. `unit_id: null` agrupa las filas sin unidad.
- `plans`: uno por unidad que lo tenga, **entre las unidades que quien pregunta puede leer** (un consejero: las suyas). `signed` = miembros activos de la unidad con ese requisito firmado; `members` = miembros activos de la unidad. Para quien no puede ver menores, `signed` y `members` no los cuentan. Sin `requirement_id`, `signed` es 0.

### Guardar la hoja

`PUT /meetings/{meeting_id}/sheet`

```json
{"entries": [
  {"membership_id": "…", "status": "PRESENT", "marks": ["uniforme"], "base": {"status": "ABSENT", "marks": []}},
  {"membership_id": "…", "status": "LATE", "marks": [], "base": null}
]}
```

- `base`: lo que el cliente veía para ese miembro (`null` = no tenía fila). Sin la clave, la entrada se aplica sobre lo que haya.
- `entries`, y `marks` en cada entrada, son claves obligatorias. Una marca repetida, más de 6 marcas o un campo desconocido en el cuerpo son un 422 de toda la petición (una marca que la reunión no tiene rechaza solo esa entrada: `unknown_mark`).
- Con `entries: []` responde 200, no escribe nada y no congela la reunión.
- Respuesta 200: `MeetingDetail` (como arriba) más

```json
{"conflicts": [{"membership_id": "…", "current": {"status": "LATE", "marks": ["uniforme"]},
                "recorded_by_name": "…", "recorded_at": "…"}],
 "rejected": [{"membership_id": "…", "reason": "outside_unit"}]}
```

- `conflicts[].current` es `null` si la fila ya no existe.
- `rejected[].reason`: `not_found`, `own_entry`, `not_active`, `outside_unit`, `minor_without_letter`, `unknown_mark`.
- Fallan enteros: 403 (quien guarda no pasa lista en este club), 404 (reunión de otro club), 422 con el texto de hoy (reunión posterior a mañana), 422 de validación (más de 500 entradas, miembro repetido, estado desconocido).
- Repetir el mismo envío no cambia nada: ni filas, ni puntos, ni auditoría.

`PUT /meetings/{meeting_id}/attendance` (el de hoy) sigue igual y acepta `LATE`. En una reunión cuya hoja ya está congelada, puntúa cada fila que escribe con las mismas reglas y el mismo tope semanal.

### Plan por unidad

`PUT /meetings/{meeting_id}/units/{unit_id}/plan` — cuerpo `{"program_id": "…", "requirement_id": "…" | null, "note": "…" | null}` (`note` hasta 120 letras). Dirección, secretaría o el consejero de esa unidad. Respuesta: el objeto de `plans`. 404 unidad o reunión de otro club, 404 programa desconocido, 422 `requirement_not_in_program`.

`DELETE` de la misma ruta → 204, también si no había plan.

### Puntos manuales

`POST /members/{membership_id}/xp` responde 409 `category_on_sheet` a un punto **positivo** de categoría `puntualidad` cuando la configuración vigente tiene `points_enabled` y `punctuality_points > 0`, y de categoría `uniforme` cuando la configuración vigente tiene `points_enabled` y la marca `uniforme` está activa con `points > 0`, sin importar la puntualidad; en los dos casos, solo si el club ya guardó al menos una hoja con puntos (una reunión con la copia congelada, no heredada y con puntos encendidos); antes de eso `covered_categories` es `[]` y los puntos manuales entran como siempre. Las dos categorías son exactamente las de `covered_categories`. Los negativos entran como hoy.

### Sesión

`POST /auth/login`, el registro y la verificación del segundo factor devuelven un `refresh_token` cuyo `exp` queda a 30 días para cuentas que no son de administración y a 7 para las de administración. La app lee `exp` del token para la duración de su cookie; ningún campo nuevo.

`POST /auth/refresh` responde 401 (el mismo texto que un token inválido) cuando el token de renovación es más viejo que los días que se permiten hoy a la cuenta, y cuando la cuenta restableció su contraseña después de que empezara esa sesión. La app pide entonces iniciar sesión de nuevo.

## Review Focus

Lo que el diseño implica y más fácil se escapa. Cada línea tiene su prueba en la tarea que se indica.

1. **Dos personas guardan al mismo miembro con la misma `base`**: la segunda recibe un conflicto con lo que puso la primera y la fila no cambia. (Tarea 5, `test_a_stale_base_is_a_conflict_not_an_overwrite`.)
2. **Lista empezada con la app vieja y terminada con la nueva**: las filas que entraron por `PUT …/attendance` reciben su puntualidad cuando el primer `PUT …/sheet` congela la configuración. (Tarea 5, `test_freezing_recomputes_rows_saved_by_the_old_endpoint`.)
3. **Un miembro cambia de unidad después de la reunión**: `unit_points` y la unidad de su fila en esa reunión no se mueven. (Tarea 4, `test_a_past_meeting_keeps_the_unit_of_the_day`.)
4. **Tres reuniones el mismo día con títulos distintos**: los puntos de hoja de un miembro se detienen en 50 esa semana; los 5 por asistir a cada una siguen. (Tarea 5, `test_the_weekly_cap_holds_across_meetings`.)
5. **La app vieja vuelve a guardar una hoja y no envía a quien ya salió del club ni al menor que no ve**: esas filas siguen ahí. (Tarea 3, `test_the_old_save_never_deletes_what_the_caller_cannot_send`.)

---

## Estructura de archivos

| Archivo | Responsabilidad |
|---|---|
| `migrations/036_meeting_sheet.sql` (nuevo) | Columnas y tablas nuevas, `LATE` en el `CHECK`, marca «heredada» |
| `app/models.py` | Columnas nuevas de `ClubMeeting` y `ClubAttendance`; `ClubSheetSettings`, `ClubMeetingUnitPlan` |
| `app/services/meeting_sheet.py` (nuevo) | Reglas puras (valores de inicio, validar, congelar, puntos de una fila, decidir una entrada contra `base`) y lectura/escritura de la configuración del club |
| `app/services/attendance.py` | `LATE`, correcciones del guardado viejo, guardado nuevo `save_sheet`, detalle ampliado, `update_meeting` |
| `app/services/meeting_plans.py` (nuevo) | Plan por unidad: fijar, quitar, leer con su conteo |
| `app/services/xp.py`, `app/services/club_score.py` | Los puntos de la hoja en el nivel, la barra de conducta y la puntuación del club; rechazo de puntos manuales cubiertos |
| `app/schemas/secretaria.py` | Formas de todo lo anterior |
| `app/routers/secretaria.py` | Rutas nuevas |
| `app/security.py`, `app/config.py`, `app/routers/auth.py` | Duración del token de renovación según la cuenta |
| `tests/test_meeting_sheet_schema.py`, `tests/test_meeting_sheet_rules.py`, `tests/test_meeting_sheet.py`, `tests/test_meeting_plans.py`, `tests/test_session_lifetime.py` (nuevos) | Pruebas |
| `docs/ESTADO.md` | Qué quedó, qué falta, orden de publicación |

`tests/test_meeting_sheet.py` y `tests/test_meeting_plans.py` arman su propio mundo con `module_factory`, copiando los ayudantes `_exec`, `_set`, `_membership`, `_unit`, `_url`, `_meeting`, `_attendance` de `tests/test_secretaria.py` (mismo club con director, secretaría, consejero de la unidad 1, instructor, dos alumnos en unidades distintas, un menor con tutor, y gente de otro club). Añaden `_sheet(client, world, meeting_id, actor, entries)` para el guardado nuevo, donde `entries` es una lista de diccionarios ya con `membership_id`. Una prueba que cambia la configuración de la hoja del club la deja como estaba al terminar (o usa un club propio): las demás cuentan con los valores de inicio.

---

### Task 0: Entorno

**Files:** ninguno.

- [ ] **Step 1:** Comprobar que el árbol de trabajo está en la rama `feat/hoja-reunion`, nacida de `origin/main`, y limpio (`git status --short` vacío salvo este plan y la copia del diseño).
- [ ] **Step 2:** Entorno: `backend/.venv` con Python 3.12 (`python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt` si no existe).
- [ ] **Step 3:** Base de pruebas local en `127.0.0.1:55432`, base `pruebas`. Si el contenedor `adventist-test-pg` no está: `docker run -d --name adventist-test-pg -e POSTGRES_USER=test -e POSTGRES_HOST_AUTH_METHOD=trust -p 55432:5432 postgres:16` y `scripts/db_bootstrap.sh --create --test-fixtures postgresql://test@127.0.0.1:55432/pruebas`. Si está, `scripts/db_bootstrap.sh postgresql://test@127.0.0.1:55432/pruebas` y esperar `0 changed`.
- [ ] **Step 4:** Línea base: `pytest -q`. Expected: todo pasa. Anotar en el informe el número de pruebas y de saltadas; una prueba que ya falla en `main` se anota y no se arregla aquí.

### Task 1: Migración 036 y modelos

**Files:**
- Create: `migrations/036_meeting_sheet.sql`, `tests/test_meeting_sheet_schema.py`
- Modify: `app/models.py` (`ClubMeeting`, `ClubAttendance`; clases nuevas junto a ellas)

**Interfaces:**
- Produces (columnas y tablas que usan todas las tareas siguientes):
  - `club_attendance`: `status` admite `LATE`; `marks jsonb NOT NULL DEFAULT '[]'`; `points smallint NOT NULL DEFAULT 0 CHECK (points BETWEEN 0 AND 20)`; `conduct_points smallint NOT NULL DEFAULT 0 CHECK (conduct_points BETWEEN 0 AND points)`; `unit_id uuid NULL REFERENCES club_units(id) ON DELETE SET NULL`.
  - `club_meetings`: `sheet jsonb NULL`; `programme jsonb NOT NULL DEFAULT '[]'`.
  - `club_sheet_settings`: `club_id uuid PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE`, `points_enabled boolean NOT NULL DEFAULT true`, `punctuality_points smallint NOT NULL DEFAULT 2 CHECK (punctuality_points BETWEEN 0 AND 10)`, `marks jsonb NOT NULL`, `updated_at timestamptz NOT NULL DEFAULT now()`, `updated_by uuid REFERENCES users(id) ON DELETE SET NULL`.
  - `club_meeting_unit_plans`: `meeting_id uuid NOT NULL REFERENCES club_meetings(id) ON DELETE CASCADE`, `unit_id uuid NOT NULL REFERENCES club_units(id) ON DELETE CASCADE`, `program_id uuid NOT NULL REFERENCES programs(id)`, `requirement_id uuid NULL REFERENCES program_requirements(id) ON DELETE SET NULL`, `note varchar(120)`, `updated_at`, `updated_by` como arriba, `PRIMARY KEY (meeting_id, unit_id)`.
  - Copia heredada, texto exacto: `{"v": 1, "legacy": true, "points_enabled": false, "punctuality_points": 0, "marks": []}`.
  - Modelos: `ClubSheetSettings`, `ClubMeetingUnitPlan`; atributos `ClubMeeting.sheet`, `ClubMeeting.programme`, `ClubAttendance.marks`, `.points`, `.conduct_points`, `.unit_id` (JSONB como en `Organization.metadata_json`).

- [ ] **Step 1: Pruebas que fallan** en `tests/test_meeting_sheet_schema.py` (patrón de `tests/test_club_sites_schema.py`, con `fetch_one` / `fetch_all`):
  - `test_attendance_accepts_late_and_refuses_unknown`: insertar una fila con `LATE` funciona; con `'MAYBE'` falla por el `CHECK`.
  - `test_new_columns_and_defaults`: una fila nueva de `club_attendance` sin nombrar las columnas nuevas queda con `marks = []`, `points = 0`, `conduct_points = 0`, `unit_id IS NULL`; una reunión nueva, con `sheet IS NULL` y `programme = []`.
  - `test_points_are_bounded`: `points = 21` falla; `conduct_points = 3` con `points = 2` falla.
  - `test_new_tables_exist`: `to_regclass` de las dos tablas nuevas no es nulo; un segundo plan para la misma reunión y unidad falla por la clave.
- [ ] **Step 2:** `pytest tests/test_meeting_sheet_schema.py -q` → FAIL (`column "marks" … does not exist`).
- [ ] **Step 3: Escribir `036_meeting_sheet.sql`.** Puntos que no se deducen de la lista de arriba:
  - El `CHECK` de `status` de 015 no tiene nombre propio. Quitarlo en un bloque `DO $$` que recorre `pg_constraint` de `club_attendance` con `contype = 'c'` cuya definición menciona `status`, y crear `club_attendance_status_check` con los cuatro estados. Segunda ejecución: no hace nada porque la restricción con ese nombre y esa definición ya está.
  - La marca heredada y el relleno de `unit_id` van **dentro** del bloque que añade cada columna (`IF NOT EXISTS (SELECT 1 FROM information_schema.columns …) THEN ALTER …; UPDATE …; END IF`), para que volver a ejecutar el archivo meses después no marque como heredadas reuniones nuevas ni pise un `unit_id` nulo legítimo.
  - Heredadas: `UPDATE club_meetings m SET sheet = '<copia heredada>' WHERE m.held_on < CURRENT_DATE OR EXISTS (SELECT 1 FROM club_attendance a WHERE a.meeting_id = m.id)`.
  - Relleno: `UPDATE club_attendance a SET unit_id = ms.unit_id FROM club_memberships ms WHERE ms.id = a.membership_id AND ms.unit_id IS NOT NULL`.
  - `COMMENT ON` en las dos tablas y en `club_meetings.sheet`. Cabecera: qué cambia (dice que **sí** reescribe `club_meetings.sheet` y `club_attendance.unit_id` de las filas que existen, una vez), aplicar antes de desplegar, vuelta atrás (los `DROP` en orden).
- [ ] **Step 4:** Aplicar con `scripts/db_bootstrap.sh postgresql://test@127.0.0.1:55432/pruebas` y ejecutarla una segunda vez a mano con `psql -X -v ON_ERROR_STOP=1 -f migrations/036_meeting_sheet.sql postgresql://test@127.0.0.1:55432/pruebas` → sin error. Comprobar en esa base que una reunión pasada de las pruebas anteriores quedó con `sheet->>'legacy' = 'true'`.
- [ ] **Step 5:** Modelos en `app/models.py`.
- [ ] **Step 6:** `pytest tests/test_meeting_sheet_schema.py tests/test_boot.py tests/test_secretaria.py -q` → PASS.
- [ ] **Step 7:** Commit `feat(hoja): migración 036 — marcas, puntos y copia de configuración por reunión`.

### Task 2: Configuración de la hoja por club

**Files:**
- Create: `app/services/meeting_sheet.py`, `tests/test_meeting_sheet_rules.py`
- Modify: `app/schemas/secretaria.py`, `app/routers/secretaria.py`
- Test: `tests/test_meeting_sheet.py` (se crea aquí con su mundo)

**Interfaces:**
- Produces, en `app/services/meeting_sheet.py`:
  - Constantes `RESERVED_KEYS = ("uniforme", "biblia", "cuota")`, `MAX_MARKS = 6`, `MAX_MARK_POINTS = 10`, `MAX_MEETING_POINTS = 20`, `WEEKLY_SHEET_CAP = 50`, `LEGACY_SHEET` (el diccionario de la Tarea 1), `ATTENDED = ("PRESENT", "LATE")`.
  - `default_settings(adventurers: bool) -> dict` — `{"points_enabled": not adventurers, "punctuality_points": 2, "marks": [las tres reservadas con sus valores de inicio, todas enabled]}`.
  - `validate_settings(settings: dict) -> None` — lanza `ValueError(<código del contrato>)`.
  - `merge_marks(current: list[dict], incoming: list[dict], new_key: Callable[[], str]) -> list[dict]` — aplica las reglas del `PUT` del contrato (reservadas obligatorias y con su `requires_attendance` fijo, clave nueva para las que no traen, `sheet_unknown_mark`).
  - `freeze(settings: dict) -> dict` — `{"v": 1, "legacy": False, "points_enabled", "punctuality_points", "marks": [solo las enabled, sin el campo enabled]}`.
  - `row_points(sheet: dict, status: str, marks: Iterable[str]) -> tuple[list[str], int, int]` — `(marcas que se quedan, en el orden de la copia; points; conduct_points)` antes del tope semanal. Lanza `KeyError(clave)` con una marca que la copia no tiene. Quita las que piden asistir si `status` no está en `ATTENDED`. Con `points_enabled` falso, puntos 0 y 0. `conduct_points` = puntualidad ganada + valor de `uniforme` si está puesta.
  - `covered_categories(settings: dict) -> list[str]`.
  - `async settings_of(db, club: Organization) -> tuple[dict, bool]` — `(configuración vigente, is_default)`. Sin fila: `default_settings` según `ministries.list_of(db, club)` (principal `adventurers`).
  - `async update_settings(db, *, club, actor, payload: SheetSettingsUpdate, request) -> dict` — valida, guarda (upsert), audita `CLUB_SHEET_UPDATE` (`entity_type="CLUB"`, `entity_id=club.id`, `metadata` con antes y después).
- Produces, en `app/schemas/secretaria.py`: `AttendanceStatus` con `LATE`; `SheetMark`, `SheetMarkIn`, `SheetSettingsUpdate` (`extra="forbid"`, `marks` máximo 6 por validación propia para devolver `sheet_too_many_marks`), `SheetSettingsOut` (los campos del contrato).
- Produces, rutas: `GET` y `PUT /{club_id}/sheet-settings`.

- [ ] **Step 1: Pruebas puras que fallan** en `tests/test_meeting_sheet_rules.py` (sin base de datos, sin `requires_db`):
  - `test_default_settings`: `default_settings(False)` tiene `points_enabled True`, puntualidad 2 y las tres marcas con `(2, True)`, `(2, True)`, `(0, False)`; `default_settings(True)["points_enabled"] is False`.
  - `test_validate_settings_limits`: puntualidad 10 + dos marcas activas de 6 → `ValueError("sheet_points_over_limit")`; lo mismo con una de ellas apagada pasa; siete marcas → `sheet_too_many_marks`; dos etiquetas `"Biblia"` y `"biblia "` → `sheet_duplicate_label`.
  - `test_merge_marks`: sin `cuota` → `sheet_reserved_mark_missing`; una marca sin clave recibe la de `new_key`; una propia que no viene desaparece; `requires_attendance` enviado para `uniforme` se ignora; clave inventada → `sheet_unknown_mark`.
  - `test_freeze_keeps_only_enabled_marks`.
  - `test_row_points`, tabla con la copia de inicio: `("PRESENT", ["uniforme","biblia"]) → (["uniforme","biblia"], 6, 4)`; `("LATE", ["uniforme"]) → (["uniforme"], 2, 2)`; `("ABSENT", ["uniforme","cuota"]) → (["cuota"], 0, 0)`; `("JUSTIFIED", []) → ([], 0, 0)`; con `points_enabled` falso `("PRESENT", ["uniforme"]) → (["uniforme"], 0, 0)`; con `LEGACY_SHEET` `("PRESENT", []) → ([], 0, 0)` y `("PRESENT", ["uniforme"])` lanza `KeyError`.
  - `test_covered_categories`: inicio → `["puntualidad", "uniforme"]`; `uniforme` apagada → `["puntualidad"]`; puntualidad 0 y uniforme a 0 puntos → `[]`; puntos apagados → `[]`.
- [ ] **Step 2:** `pytest tests/test_meeting_sheet_rules.py -q` → FAIL (módulo inexistente).
- [ ] **Step 3:** Escribir la parte pura de `meeting_sheet.py`. `pytest tests/test_meeting_sheet_rules.py -q` → PASS.
- [ ] **Step 4: Pruebas del API que fallan** en `tests/test_meeting_sheet.py`:
  - `test_settings_default_and_reading_matrix`: director, secretaría, consejero e instructor leen 200 con el objeto de inicio e `is_default true`; alumno, director de otro club y desconocido, 403.
  - `test_an_adventurer_club_starts_with_points_off`: un club del mundo con ministerio principal `adventurers` (ver cómo lo arma `tests/test_club_ministry.py`) → `points_enabled false`, `covered_categories []`.
  - `test_settings_writing_matrix`: director y secretaría 200; consejero, instructor, administración de la asociación y `MASTER_GC` 403.
  - `test_settings_update_round_trip_and_audit`: puntualidad 3, `biblia` apagada, una marca nueva «Cuaderno» de 1 punto → la respuesta trae su clave `m-…`, `is_default false`, y hay una fila `CLUB_SHEET_UPDATE` en `audit_logs` para el club. Un segundo `PUT` sin «Cuaderno» la quita.
  - `test_settings_refuses_over_the_limit`: 422 con cada código del contrato.
- [ ] **Step 5:** `pytest tests/test_meeting_sheet.py -q` → FAIL (404 en la ruta).
- [ ] **Step 6:** Esquemas, `settings_of`, `update_settings` y las dos rutas (la lectura con `_club_for_reader`; la escritura con `attendance_service.recording_scope(...) is None`, 403 con el texto `FORBIDDEN` de hoy si es un consejero o nadie).
- [ ] **Step 7:** `pytest tests/test_meeting_sheet.py tests/test_meeting_sheet_rules.py -q` → PASS.
- [ ] **Step 8:** Commit `feat(hoja): configuración de la hoja por club, con topes`.

### Task 3: «Tarde» y las dos correcciones del guardado anterior

**Files:**
- Modify: `app/services/attendance.py` (`counts_by_meeting`, `record`, `_sync_log`, `tallies`), `app/schemas/secretaria.py` (`MeetingCounts.late`), y cada otro uso de `"PRESENT"` que salga de `grep -rn "PRESENT" app/`
- Test: `tests/test_meeting_sheet.py`

**Interfaces:**
- Consumes: `meeting_sheet.ATTENDED`, `meeting_sheet.row_points`.
- Produces:
  - `attendance.is_future(meeting: ClubMeeting) -> bool` — `held_on > hoy UTC + 1 día`; lo usan `record` y, en la Tarea 5, `save_sheet`.
  - `attendance.entry_refusal(actor: User, scope: set[uuid.UUID] | None, membership: ClubMembership, member: User) -> str | None` — el código de rechazo del contrato (`own_entry`, `not_active`, `outside_unit`, `minor_without_letter`) o `None`. `record` lo usa para sus errores de hoy (mismo estado HTTP y mismo texto que ahora, en el mismo orden); la Tarea 4 lo usa para `editable` y la 5 para `rejected`.
  - `MeetingCounts.late: int = 0`.

- [ ] **Step 1: Pruebas que fallan:**
  - `test_late_counts_as_attended`: `PUT …/attendance` con `LATE` para un alumno → 200, `counts.late == 1`, hay un `activity_logs` `ATTENDANCE` `APPROVED` de esa reunión para él, y `GET /attendance/summary` le cuenta 1 de 1 (`pct 100.0`). Pasarlo después a `ABSENT` borra el registro.
  - `test_the_old_save_never_deletes_what_the_caller_cannot_send`: (a) lista guardada con dos alumnos; a uno se le pone la membresía en `ENDED` por SQL; el director vuelve a guardar enviando solo al que queda → la fila del que salió sigue en `club_attendance` con su estado. (b) con `settings.LEADER_VERIFICATION_ENFORCED_FROM` activado como en `tests/test_leader_verification.py`, el director guarda al menor `PRESENT`; el consejero sin carta guarda su unidad sin el menor → la fila del menor sigue.
  - `test_tomorrow_is_not_the_future`: reunión con `held_on` = hoy + 1 → `PUT …/attendance` 200; con hoy + 2 → 422.
  - `test_the_old_save_stamps_the_unit`: tras `PUT …/attendance`, la fila tiene `unit_id` = la unidad del miembro, `marks = []`, `points = 0`, y la reunión sigue con `sheet IS NULL`.
  - `test_the_old_save_recomputes_a_row_that_had_marks`: fila preparada por SQL en una reunión con la copia de inicio congelada (`PRESENT`, `["uniforme","cuota"]`, `points 4`, `conduct_points 4`); `PUT …/attendance` la pasa a `ABSENT` → `marks == ["cuota"]`, `points == 0`, `conduct_points == 0`.
- [ ] **Step 2:** `pytest tests/test_meeting_sheet.py -q` → FAIL en las cinco.
- [ ] **Step 3:** Implementar. En `record`: «asistió» en vez de `== PRESENT` al llamar a `_sync_log`; `removed` deja de incluir membresías que no están `ACTIVE` y miembros menores cuando `may_handle_minors(actor)` es falso; al insertar o cambiar una fila se escribe `unit_id`; si la fila tenía marcas, se recalcula con `row_points(meeting.sheet, …)` y el tope semanal de la Tarea 5 no aplica aquí (bajar de estado solo quita puntos). `tallies` cuenta `status IN ATTENDED`.
- [ ] **Step 4:** `pytest tests/test_meeting_sheet.py tests/test_secretaria.py tests/test_leader_verification.py tests/test_service_hours.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(hoja): estado «tarde» y el guardado anterior ya no borra por omisión`.

### Task 4: El detalle de la reunión con la hoja

**Files:**
- Modify: `app/services/attendance.py` (`as_out`, `meeting_detail`), `app/schemas/secretaria.py` (`MeetingOut`, `MeetingAttendee`, `MeetingDetail`, formas nuevas)
- Test: `tests/test_meeting_sheet.py`

**Interfaces:**
- Consumes: `meeting_sheet.settings_of`, `meeting_sheet.freeze`, `attendance.entry_refusal`.
- Produces:
  - Esquemas `ProgrammeLine {time: str | None, title: str}`, `MeetingSheet` (campos de `sheet` del contrato), `UnitPoints`, `UnitPlanOut`; `MeetingOut.programme: list[ProgrammeLine] = []`; `MeetingAttendee` con `marks`, `points`, `recorded_by_name`, `recorded_at`, `editable`; `MeetingDetail` con `sheet`, `unit_points`, `plans` (lista vacía hasta la Tarea 7).
  - `attendance.sheet_of(db, club, meeting) -> tuple[dict, bool]` — `(copia congelada, True)` o `(freeze(configuración vigente), False)`.
  - `meeting_detail` conserva su firma. Para `editable`, quien no pasa lista en el club (instructor, administración) no tiene alcance: todas sus filas van con `editable: false`, sin que el detalle responda 403.

- [ ] **Step 1: Pruebas que fallan** (las filas se preparan por SQL con `_exec`, porque el guardado nuevo aún no existe):
  - `test_detail_carries_the_sheet`: reunión sin copia → `sheet.frozen false` con las marcas de inicio y `attendance_points 5`; reunión con copia heredada → `sheet.legacy true`, `marks []`; reunión con una copia congelada de puntualidad 3 → la devuelve aunque el club tenga hoy 2.
  - `test_detail_rows_carry_marks_points_and_who`: una fila con marcas y `points 6` → el asistente trae `marks`, `points`, `recorded_by_name` y `recorded_at`; un miembro sin fila trae `status null`, `marks []`, `points 0`.
  - `test_a_past_meeting_keeps_the_unit_of_the_day`: fila del alumno con `unit_id` = unidad 1 y `points 6`, `PRESENT`; por SQL se le cambia la membresía a la unidad 2 → en el detalle su `unit.id` sigue siendo la unidad 1 y `unit_points` da 11 a la unidad 1 y nada a la 2. (Restaurar la unidad al final.)
  - `test_unit_points_hidden_without_points`: copia con `points_enabled false` → `unit_points == []`.
  - `test_inactive_rows_are_read_only_and_only_for_managers`: fila de una membresía `ENDED` → el director la recibe con `editable false`; el consejero y el instructor no la reciben.
  - `test_editable_follows_the_saving_rules`: para el director, su propia fila `editable false` y las demás `true`; para el consejero, las de su unidad `true`; para el instructor, todas `false`.
  - `test_detail_adds_no_query_per_row`: con el contador de consultas de `test_roster_extras_add_no_query_per_row` (`tests/test_secretaria.py`), el detalle de una reunión con 3 asistentes y con 30 hace el mismo número de consultas.
- [ ] **Step 2:** `pytest tests/test_meeting_sheet.py -q` → FAIL en las siete.
- [ ] **Step 3:** Implementar. Un solo `SELECT` trae las filas de la reunión con su membresía, su persona y el nombre de quien guardó; `unit_points` es un agregado en SQL sobre todas las filas de la reunión, sin mirar el alcance de quien lee.
- [ ] **Step 4:** `pytest tests/test_meeting_sheet.py tests/test_secretaria.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(hoja): el detalle de la reunión trae marcas, puntos y la unidad del día`.

### Task 5: Guardar la hoja

**Files:**
- Modify: `app/services/meeting_sheet.py` (`decide`), `app/services/attendance.py` (`save_sheet`), `app/schemas/secretaria.py`, `app/routers/secretaria.py`
- Test: `tests/test_meeting_sheet_rules.py`, `tests/test_meeting_sheet.py`

**Interfaces:**
- Consumes: todo lo de las Tareas 2 a 4.
- Produces:
  - `meeting_sheet.decide(current: tuple[str, frozenset[str]] | None, wanted: tuple[str, frozenset[str]], base: tuple[str, frozenset[str]] | None, has_base: bool) -> str` — `"unchanged"`, `"apply"` o `"conflict"`, con las reglas de §6 del diseño. `wanted` llega ya sin las marcas que piden asistir.
  - Esquemas `SheetBase {status, marks}`, `SheetEntry {membership_id, status, marks: list[str] (máx. 6, sin repetir), base: SheetBase | None}` (`extra="forbid"`; `has_base` = `"base" in entry.model_fields_set`), `SheetUpdate {entries (máx. `MAX_ENTRIES`, un miembro una vez)}`, `SheetConflict`, `SheetRejected`, `SheetSaveOut(MeetingDetail)` con `conflicts` y `rejected`.
  - `async attendance.save_sheet(db, *, club, meeting, actor, entries: list[SheetEntry], request) -> tuple[list[SheetConflict], list[SheetRejected]]`.
  - Ruta `PUT /{club_id}/meetings/{meeting_id}/sheet` → `SheetSaveOut`.

- [ ] **Step 1: Prueba pura que falla**, `test_decide` en `tests/test_meeting_sheet_rules.py`, tabla completa: sin fila y `base` nula → `apply`; fila igual a lo pedido → `unchanged` (con cualquier `base`); fila igual a `base` → `apply`; fila distinta de `base` y de lo pedido → `conflict`; fila presente y `base` nula con lo pedido distinto → `conflict`; sin fila y `base` con datos → `conflict`; `has_base` falso → `apply` salvo que ya sea igual (`unchanged`); el orden de las marcas no cuenta.
- [ ] **Step 2: Pruebas del API que fallan** en `tests/test_meeting_sheet.py`:
  - `test_saving_writes_only_who_is_sent`: lista con dos alumnos; un envío con uno solo deja al otro como estaba.
  - `test_first_save_freezes_the_settings`: tras el primer guardado `club_meetings.sheet` no es nula y `sheet.frozen true`; cambiar después la configuración del club (puntualidad 5) no cambia los puntos de la fila al volver a guardarla igual, y una reunión nueva sí usa 5.
  - `test_points_come_from_the_frozen_sheet`: `PRESENT` + `uniforme` + `biblia` → `points 6`; `LATE` + `uniforme` → 2; `ABSENT` + `uniforme` + `cuota` → `marks ["cuota"]`, 0.
  - `test_saving_twice_changes_nothing`: el mismo cuerpo dos veces → mismas filas y mismos `recorded_at`, y el número de filas `ATTENDANCE_RECORD` en `audit_logs` de esa reunión no crece en el segundo.
  - `test_a_stale_base_is_a_conflict_not_an_overwrite`: el director pone al alumno `LATE`; el consejero envía `PRESENT` con `base` nula → 200, `conflicts` trae `current.status "LATE"` y el nombre del director, y la fila sigue `LATE`. Reenviado con `base` = `LATE` → se aplica.
  - `test_an_entry_without_base_applies`.
  - `test_bad_entries_are_refused_one_by_one`: el consejero envía a uno de su unidad, a uno de otra unidad, a sí mismo, una membresía `ENDED`, una de otro club y uno con la marca `"inventada"` → 200; entra el primero; `rejected` trae `outside_unit`, `own_entry`, `not_active`, `not_found` y `unknown_mark` con sus `membership_id`.
  - `test_a_minor_without_letter_is_refused_alone`: con la verificación de líderes activada, el consejero sin carta envía al menor y a un adulto → entra el adulto, `rejected` `minor_without_letter`.
  - `test_whole_request_failures`: instructor 403; reunión de otro club 404; reunión de hoy + 2 → 422; miembro repetido en el cuerpo → 422.
  - `test_freezing_recomputes_rows_saved_by_the_old_endpoint`: `PUT …/attendance` deja a dos alumnos `PRESENT` con 0 puntos; un `PUT …/sheet` que solo envía a uno con `uniforme` → el otro pasa a `points 2` (puntualidad) sin cambiar de `recorded_by_id`.
  - `test_the_weekly_cap_holds_across_meetings`: configuración a 20 por reunión (puntualidad 10, `uniforme` 10); tres reuniones el mismo día con títulos distintos; el mismo alumno `PRESENT` + `uniforme` en las tres → filas con `points` 20, 20 y 10; `conduct_points` nunca mayor que `points`; tres registros de asistencia.
  - `test_a_legacy_meeting_gives_no_sheet_points`: reunión con la copia heredada → `PRESENT` da `points 0`; una entrada con `uniforme` se rechaza con `unknown_mark`.
  - `test_audit_carries_the_marks`: la fila `ATTENDANCE_RECORD` trae en `metadata` `from`, `to`, `marks_from`, `marks_to`.
  - `test_saving_keeps_the_logs_in_step`: `PRESENT` y `LATE` crean el registro de asistencia; pasar a `JUSTIFIED` lo borra.
- [ ] **Step 3:** `pytest tests/test_meeting_sheet_rules.py tests/test_meeting_sheet.py -q` → FAIL.
- [ ] **Step 4: Implementar `save_sheet`.** Orden fijo: `recording_scope` (403) → `is_future` (422) → bloqueo `FOR UPDATE` de la fila de la reunión → si `meeting.sheet` es nula, congelar con `freeze(settings_of(...))` y recalcular las filas existentes de la reunión → una consulta para las membresías pedidas (con su persona) y otra para las filas actuales → por entrada: `not_found`, `entry_refusal`, `row_points` (`KeyError` → `unknown_mark`), `decide` → escribir con `INSERT … ON CONFLICT DO UPDATE` las que se aplican, con `unit_id = membership.unit_id`, `recorded_by_id`, `recorded_at` y los puntos tras el tope semanal → `_sync_log`, auditoría, `portfolio_links.sync` y `xp.invalidate` por persona cambiada, como hace `record`. El tope semanal se calcula con **una** consulta agregada para todos los miembros del envío (suma de `points` de sus filas en otras reuniones del club con `held_on` en la misma semana ISO). La ruta hace `commit` y responde con `meeting_detail` más las dos listas.
- [ ] **Step 5:** `pytest tests/test_meeting_sheet_rules.py tests/test_meeting_sheet.py tests/test_secretaria.py -q` → PASS.
- [ ] **Step 6:** Commit `feat(hoja): guardado que fusiona por miembro, con conflictos y rechazos por entrada`.

### Task 6: A dónde llegan los puntos

**Files:**
- Modify: `app/services/xp.py`, `app/services/club_score.py`, `app/services/profiles.py` (donde llama a `fetch_award_totals` y `facts_from`), `app/routers/profiles.py` (`my_xp`)
- Test: `tests/test_meeting_sheet.py`

**Interfaces:**
- Consumes: `meeting_sheet.settings_of`, `meeting_sheet.covered_categories`.
- Produces:
  - `xp.Facts.sheet_points: int = 0`; `xp.breakdown` → `attendance = floor(facts.attendance * XP_ATTENDANCE) + facts.sheet_points`.
  - `async xp.fetch_sheet_points(db, user_id, today: date | None = None) -> tuple[int, int]` — `(suma de points de todas sus filas, suma de conduct_points de reuniones dentro de la ventana de la barra)`.
  - `xp.facts_from(enrollments, certificates, activity, awards_net, sheet_points: int = 0)`.
  - `xp.conduct_of` suma además, en una consulta para todos los `user_ids`, los `conduct_points` de la ventana antes de `conduct_score`.
  - `xp.create_award` lanza 409 `category_on_sheet` según el contrato.
  - `club_score.score`: la fuente `attendance` suma `points` de las filas de reuniones del club en la temporada, por mes de `held_on` y por la unidad **de hoy** de la persona (como las demás fuentes).

- [ ] **Step 1: Pruebas que fallan:**
  - `test_sheet_points_reach_the_personal_level`: un alumno con una fila `PRESENT` + `uniforme` + `biblia` (6) → `GET /api/v1/profiles/me/xp` da `by_source.attendance == 11`; volver a guardar la misma hoja lo deja en 11.
  - `test_sheet_conduct_feeds_the_bar`: esa misma fila sube su barra de 70 a 74 en `/profiles/me/xp` y en `GET /clubs/{id}/xp`; una fila de hace 10 semanas no cuenta.
  - `test_the_club_score_adds_sheet_points`: `GET /score` → `by_source.attendance` crece en 11 por esa fila.
  - `test_manual_awards_covered_by_the_sheet_are_refused`: con la configuración de inicio, `+2 puntualidad` → 409 `category_on_sheet`; `-2 puntualidad` → 201; `+2 uniforme` → 409; `+2 conducta` → 201. Con la marca `uniforme` apagada, `+2 uniforme` → 201. Con `points_enabled false`, `+2 puntualidad` → 201.
- [ ] **Step 2:** `pytest tests/test_meeting_sheet.py -q` → FAIL en las cuatro.
- [ ] **Step 3:** Implementar. `xp_of` y `services/profiles.py` pasan `sheet_points` a `facts_from` y suman la conducta de la hoja a `conduct_points`.
- [ ] **Step 4:** `pytest tests/test_meeting_sheet.py tests/test_secretaria.py tests/test_profiles.py tests/test_notifications.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(hoja): los puntos de la hoja llegan al nivel, a la barra de conducta y a la puntuación del club`.

### Task 7: Programa, reuniones futuras y plan por unidad

**Files:**
- Create: `app/services/meeting_plans.py`, `tests/test_meeting_plans.py`
- Modify: `app/services/attendance.py` (`create_meeting`, `update_meeting`, `meeting_detail`), `app/schemas/secretaria.py`, `app/routers/secretaria.py`

**Interfaces:**
- Consumes: `attendance.recording_scope`, `club_classes._program` (o su equivalente público si se extrae), `unit_service.get_unit` / `units_by_id`.
- Produces:
  - Esquemas: `ProgrammeLine` con validación (`time` `^([01]\d|2[0-3]):[0-5]\d$` o nulo; `title` 1 a 80 tras `_squeeze`); `MeetingCreate.programme: list[ProgrammeLine]` (máx. 20, de inicio vacía); `MeetingUpdate {title?, notes?, programme?}` (`extra="forbid"`); `UnitPlanIn {program_id, requirement_id: UUID | None, note: str | None (máx. 120)}`.
  - `async attendance.update_meeting(db, *, club, meeting, actor, changes: dict, request) -> ClubMeeting` — 403 si `recording_scope` no es `None`; 409 `DUPLICATE_MEETING`; audita `MEETING_UPDATE`.
  - `async meeting_plans.set_plan(db, *, club, meeting, unit_id, actor, payload, request) -> UnitPlanOut`, `async clear_plan(...) -> None`, `async plans_of(db, club, meeting) -> list[UnitPlanOut]` (dos consultas como mucho, sea cual sea el número de unidades).
  - Rutas `PATCH /{club_id}/meetings/{meeting_id}`, `PUT` y `DELETE /{club_id}/meetings/{meeting_id}/units/{unit_id}/plan`.

- [ ] **Step 1: Pruebas que fallan** en `tests/test_meeting_plans.py`:
  - `test_a_meeting_is_created_with_its_programme`: `POST` con dos renglones → el listado y el detalle los devuelven en orden. Hora `"25:00"`, título vacío o 21 renglones → 422.
  - `test_meetings_up_to_180_days_ahead`: hoy + 180 → 201; hoy + 181 → 422 `meeting_too_far`.
  - `test_patching_a_meeting`: director y secretaría cambian título, notas y programa; consejero e instructor 403; cuerpo vacío 400; un título que choca con otra reunión del mismo día y tipo → 409; queda `MEETING_UPDATE` en la auditoría.
  - `test_plan_matrix`: director, secretaría y el consejero de la unidad 1 fijan el plan de la unidad 1; ese consejero sobre la unidad 2 → 403; instructor 403; unidad de otro club 404.
  - `test_plan_validation`: programa desconocido 404; requisito de otro programa 422 `requirement_not_in_program`; nota de 121 letras 422.
  - `test_plan_in_the_detail_with_its_count`: con un programa y un requisito de las semillas de prueba (ver cómo los toma `tests/test_club_classes.py`), dos alumnos de la unidad inscritos y uno con ese requisito `COMPLETE` → `plans[0]` trae `program_name`, `requirement_label`, `signed 1`, `members` = activos de la unidad. Sin `requirement_id`, `signed 0`.
  - `test_clearing_a_plan_is_idempotent`: `DELETE` dos veces → 204 y 204; el detalle ya no lo trae.
- [ ] **Step 2:** `pytest tests/test_meeting_plans.py -q` → FAIL.
- [ ] **Step 3:** Implementar. `signed` cuenta membresías `ACTIVE` de la unidad con una inscripción no retirada en ese programa cuyo `requirement_progress.program_requirement_id` es el del plan y `status = 'COMPLETE'`.
- [ ] **Step 4:** `pytest tests/test_meeting_plans.py tests/test_meeting_sheet.py tests/test_secretaria.py tests/test_club_classes.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(hoja): programa de la reunión, hasta 180 días adelante, y plan por unidad`.

### Task 8: Sesión de 30 días para quien no es administración

**Files:**
- Create: `tests/test_session_lifetime.py`
- Modify: `app/config.py`, `app/security.py`, `app/routers/auth.py` (los tres sitios que llaman a `create_refresh_token`)

**Interfaces:**
- Produces:
  - `settings.REFRESH_TOKEN_EXPIRE_DAYS_MEMBER: int = 30` (con el mismo validador que `REFRESH_TOKEN_EXPIRE_DAYS`, que sigue en 7 y pasa a ser el de administración).
  - `security.create_refresh_token(user_id, *, mfa=False, auth_time=None, days: int | None = None)` — `days` nulo = `REFRESH_TOKEN_EXPIRE_DAYS`.
  - `async refresh_days_for(db, user: User) -> int` en `app/routers/auth.py` (o en `rbac.py` si encaja mejor con `effective_roles`): 7 para cuenta de administración (decisión 7 de este plan), 30 para las demás.

- [ ] **Step 1: Pruebas que fallan** (decodificar el token con `security.decode_claims(token, TOKEN_REFRESH)` y mirar `exp - ahora`):
  - `test_a_member_session_lasts_30_days`: `POST /auth/login` de un alumno y de un director de club → entre 29,9 y 30 días.
  - `test_an_admin_session_stays_at_7_days`: una cuenta `ADMIN_ASSOCIATION` → entre 6,9 y 7 días. Para `MASTER_GC`, el token que devuelve la verificación del segundo factor (ver `tests/test_mfa_master.py`) → 7 días.
  - `test_a_scoped_admin_role_counts_as_admin`: un alumno con una asignación de rol de administración vigente (ver `tests/test_role_assignments.py`) → 7 días.
  - `test_refreshing_does_not_extend_the_session`: `POST /auth/refresh` sigue devolviendo solo `access_token`.
- [ ] **Step 2:** `pytest tests/test_session_lifetime.py -q` → FAIL.
- [ ] **Step 3:** Implementar.
- [ ] **Step 4:** `pytest tests/test_session_lifetime.py tests/test_auth.py tests/test_mfa_master.py tests/test_onboarding.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(sesión): 30 días para miembros y personal de club; administración sigue en 7`.

### Task 9: Cierre

**Files:**
- Modify: `docs/ESTADO.md`

- [ ] **Step 1:** `pytest -q` completo → PASS, con el mismo número de saltadas que la línea base de la Tarea 0 (si cambia, explicar por qué en el informe).
- [ ] **Step 2:** `grep -rn "PRESENT" app/ | grep -v ATTENDED` y leer cada resultado: ninguno decide «asistió» comparando solo con `PRESENT`.
- [ ] **Step 3:** `docs/ESTADO.md`: sección nueva «Hoja completa de la reunión» con qué se construyó; **orden de publicación** (036 en Neon antes de fusionar, porque `main` se despliega solo); lo que queda anotado y fuera (rechazar a mano el registro de horas de una reunión deja la hoja diciendo «presente»; asistencia suelta sin reunión; el tope semanal de puntos manuales no cuenta los de la hoja); y corregir la línea que dice que la 035 «aún no está aplicada».
- [ ] **Step 4:** Revisar que ningún archivo de la rama lleva rutas de una máquina ni datos personales: `git diff origin/main --stat` y `git diff origin/main | grep -nE "^\+.*(/Users/|/home/[a-z]|[A-Za-z0-9._-]+@[A-Za-z0-9-]+\.[a-z]{2,})"` → solo direcciones de ejemplo (`example.com`) de las pruebas.
- [ ] **Step 5:** Commit `docs(estado): hoja completa de la reunión, orden de publicación y pendientes`.
