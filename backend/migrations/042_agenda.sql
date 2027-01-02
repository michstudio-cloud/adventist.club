-- 042_agenda.sql
-- Agenda del club: hora, lugar y cancelación de una reunión, el plan del día por puntos, el
-- enlace de calendario de cada persona y la zona horaria del club.
-- Spec: docs/superpowers/specs/2026-12-31-agenda-del-club-design.md (D1, D2, D3, D5)
--
-- QUÉ CAMBIA:
--   1. `organizations`: columna nueva `time_zone`, el nombre IANA de la zona del club.
--   2. `club_meetings`: columnas nuevas `starts_at`, `ends_at`, `ends_on`, `place`, `bring`,
--      `cancelled_at`, `cancelled_by_id`, `cancel_reason` (NULL en las filas que ya existen) y
--      `updated_at`, con tres reglas.
--   3. Tablas nuevas `club_meeting_plan_items` y `agenda_feeds`.
--   4. Copia cada plan de `club_meeting_unit_plans` como un punto CLASS de su unidad, solo si
--      esa unidad no tiene ya uno en esa reunión.
--   5. `audit_log`: una fila MIGRATION_042, la marca de la copia. En la PRIMERA corrida la marca
--      y las filas copiadas llevan el mismo `created_at`, porque van en la misma transacción: así
--      se sabe después qué planes cambió el código anterior entre la copia y el despliegue. La
--      marca se escribe una sola vez: si se corre de nuevo antes del despliegue, los planes
--      antiguos más nuevos se copian con un `created_at` posterior al de la marca.
--
-- PARA QUÉ: miembros y tutores ven qué toca cada sábado, a qué hora y dónde, y lo llevan en su
-- calendario.
--
-- No borra ni reescribe ninguna fila. La tabla antigua se queda. La API anterior ignora las
-- columnas y las tablas nuevas.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 041, también en los nodos de evento: con el
-- código nuevo sobre una base sin ella falla toda lectura de `organizations`. Idempotente. Con
-- el código nuevo ya publicado no hay que repetirla: copiaría otra vez los planes antiguos que
-- alguien haya quitado desde entonces.
-- Y al revés: con la 042 en producción, un nodo de evento que siga con la imagen anterior no
-- sincroniza a mano (`nodo_sync_core.check_schemas` exige las mismas columnas en `organizations`)
-- hasta que se actualice. Antes de aplicarla en producción, comprobar que ningún evento tiene un
-- nodo en campo. Un nodo necesita juntas la 042 y la imagen nueva.
-- En una sola transacción (psql -1 -f 042_agenda.sql), y dentro de ella primero:
--   SET LOCAL lock_timeout = '5s';
--
-- Vuelta atrás (con el código anterior ya publicado). Se pierde lo escrito en lo nuevo: horas,
-- lugares, cancelaciones, puntos y enlaces. Para el código anterior una reunión cancelada es una
-- reunión más. Para saber cuáles son, antes de quitar las columnas:
--   SELECT id, club_id, held_on FROM club_meetings WHERE cancelled_at IS NOT NULL;
--   DROP TABLE agenda_feeds;
--   DROP TABLE club_meeting_plan_items;
--   ALTER TABLE club_meetings DROP COLUMN updated_at, DROP COLUMN cancel_reason,
--     DROP COLUMN cancelled_by_id, DROP COLUMN cancelled_at, DROP COLUMN bring,
--     DROP COLUMN place, DROP COLUMN ends_on, DROP COLUMN ends_at,
--     DROP COLUMN starts_at;  -- y sus reglas
--   ALTER TABLE organizations DROP COLUMN time_zone;
--   DELETE FROM audit_log WHERE action = 'MIGRATION_042';

-- ---------------------------------------------------------------------------
-- 1. La zona horaria del club
-- ---------------------------------------------------------------------------
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS time_zone varchar(64) NULL;

-- ---------------------------------------------------------------------------
-- 2. Reuniones
-- ---------------------------------------------------------------------------
ALTER TABLE club_meetings
  ADD COLUMN IF NOT EXISTS starts_at time NULL,
  ADD COLUMN IF NOT EXISTS ends_at time NULL,
  ADD COLUMN IF NOT EXISTS ends_on date NULL,
  ADD COLUMN IF NOT EXISTS place varchar(160) NULL,
  ADD COLUMN IF NOT EXISTS bring varchar(500) NULL,
  ADD COLUMN IF NOT EXISTS cancelled_at timestamptz NULL,
  ADD COLUMN IF NOT EXISTS cancelled_by_id uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS cancel_reason varchar(200) NULL,
  ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

ALTER TABLE club_meetings DROP CONSTRAINT IF EXISTS club_meetings_hours_ck;
ALTER TABLE club_meetings ADD CONSTRAINT club_meetings_hours_ck
  CHECK (ends_at IS NULL OR starts_at IS NOT NULL);

ALTER TABLE club_meetings DROP CONSTRAINT IF EXISTS club_meetings_ends_on_ck;
ALTER TABLE club_meetings ADD CONSTRAINT club_meetings_ends_on_ck
  CHECK (ends_on IS NULL OR (ends_on > held_on AND ends_on <= held_on + 30));

ALTER TABLE club_meetings DROP CONSTRAINT IF EXISTS club_meetings_cancel_ck;
ALTER TABLE club_meetings ADD CONSTRAINT club_meetings_cancel_ck
  CHECK (cancelled_at IS NOT NULL OR (cancelled_by_id IS NULL AND cancel_reason IS NULL));

-- ---------------------------------------------------------------------------
-- 3. El plan del día
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS club_meeting_plan_items (
  id             uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
  meeting_id     uuid         NOT NULL REFERENCES club_meetings(id) ON DELETE CASCADE,
  unit_id        uuid         NULL REFERENCES club_units(id) ON DELETE CASCADE,
  kind           varchar(8)   NOT NULL
    CONSTRAINT club_meeting_plan_items_kind_ck CHECK (kind IN ('CLASS', 'HONOR', 'NOTE')),
  program_id     uuid         NULL REFERENCES programs(id),
  requirement_id uuid         NULL REFERENCES program_requirements(id) ON DELETE SET NULL,
  honor_id       uuid         NULL REFERENCES honors(id),
  note           varchar(200) NULL,
  position       smallint     NOT NULL DEFAULT 0,
  created_at     timestamptz  NOT NULL DEFAULT now(),
  updated_at     timestamptz  NOT NULL DEFAULT now(),
  updated_by     uuid         NULL REFERENCES users(id) ON DELETE SET NULL,
  CONSTRAINT club_meeting_plan_items_shape_ck CHECK (
    (kind = 'CLASS' AND program_id IS NOT NULL AND honor_id IS NULL)
    OR (kind = 'HONOR' AND honor_id IS NOT NULL AND program_id IS NULL AND requirement_id IS NULL)
    OR (kind = 'NOTE' AND note IS NOT NULL AND program_id IS NULL AND requirement_id IS NULL
        AND honor_id IS NULL)
  )
);

CREATE INDEX IF NOT EXISTS ix_club_meeting_plan_items_meeting
  ON club_meeting_plan_items (meeting_id, position);

-- ---------------------------------------------------------------------------
-- 4. El enlace de calendario de cada persona
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agenda_feeds (
  user_id     uuid        PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  secret_hash varchar(64) NOT NULL UNIQUE,
  secret_enc  text        NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

COMMENT ON COLUMN organizations.time_zone IS
  'Zona horaria IANA del club (042). NULL: aún no la ha puesto su dirección.';
COMMENT ON TABLE club_meeting_plan_items IS
  'Los puntos del plan de una reunión (042). Sin unidad, para todos.';
COMMENT ON TABLE agenda_feeds IS
  'El enlace de calendario de cada persona (042): huella del secreto y su copia cifrada.';

-- ---------------------------------------------------------------------------
-- 5. La marca y la copia de los planes de unidad
-- ---------------------------------------------------------------------------
INSERT INTO audit_log (action, entity_type, entity_id, details)
SELECT 'MIGRATION_042', 'SCHEMA', '042_agenda',
       'Planes de unidad copiados a club_meeting_plan_items'
WHERE NOT EXISTS (SELECT 1 FROM audit_log WHERE action = 'MIGRATION_042');

INSERT INTO club_meeting_plan_items
  (meeting_id, unit_id, kind, program_id, requirement_id, note, position,
   created_at, updated_at, updated_by)
SELECT p.meeting_id, p.unit_id, 'CLASS', p.program_id, p.requirement_id, p.note, 0,
       now(), p.updated_at, p.updated_by
FROM club_meeting_unit_plans p
WHERE NOT EXISTS (
  SELECT 1 FROM club_meeting_plan_items i
  WHERE i.meeting_id = p.meeting_id AND i.unit_id = p.unit_id AND i.kind = 'CLASS'
);
