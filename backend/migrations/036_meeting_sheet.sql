-- 036_meeting_sheet.sql
-- Hoja completa de la reunión: llegada tarde, marcas por miembro, puntos guardados en la
-- propia fila de asistencia y plan de cada unidad.
--
-- QUÉ CAMBIA:
--   1. `club_attendance`: `status` admite además LATE; columnas nuevas `marks`, `points`,
--      `conduct_points` y `unit_id` (la unidad con la que se pasó lista).
--   2. `club_meetings`: columnas nuevas `sheet` (copia de la configuración con la que se
--      puntúa esa reunión) y `programme`.
--   3. Tablas nuevas `club_sheet_settings` y `club_meeting_unit_plans`.
--
-- SÍ REESCRIBE filas existentes, UNA SOLA VEZ (al añadir cada columna):
--   * `club_meetings.sheet`: las reuniones con fecha anterior al día de la migración, o que
--     ya tienen lista, quedan con la copia «heredada» (sin puntos de hoja).
--   * `club_attendance.unit_id`: se rellena con la unidad actual del miembro.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 035. Idempotente: volver a ejecutarla no
-- marca reuniones nuevas como heredadas ni rellena un `unit_id` vacío.
--
-- Vuelta atrás, en este orden (las filas LATE pasan antes a PRESENT):
--   DROP TABLE club_meeting_unit_plans;
--   DROP TABLE club_sheet_settings;
--   ALTER TABLE club_meetings DROP COLUMN programme, DROP COLUMN sheet;
--   UPDATE club_attendance SET status = 'PRESENT' WHERE status = 'LATE';
--   ALTER TABLE club_attendance DROP COLUMN unit_id, DROP COLUMN conduct_points,
--     DROP COLUMN points, DROP COLUMN marks;
--   ALTER TABLE club_attendance DROP CONSTRAINT club_attendance_status_check;
--   ALTER TABLE club_attendance ADD CONSTRAINT club_attendance_status_check
--     CHECK (status IN ('PRESENT', 'ABSENT', 'JUSTIFIED'));

-- ---------------------------------------------------------------------------
-- 1. club_attendance: LATE
-- ---------------------------------------------------------------------------
-- El CHECK de 015 se declaró sin nombre: se busca por su definición.
DO $$
DECLARE
  old_check record;
BEGIN
  FOR old_check IN
    SELECT conname FROM pg_constraint
    WHERE conrelid = 'club_attendance'::regclass AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%status%'
      AND NOT (conname = 'club_attendance_status_check'
               AND pg_get_constraintdef(oid) LIKE '%LATE%')
  LOOP
    EXECUTE format('ALTER TABLE club_attendance DROP CONSTRAINT %I', old_check.conname);
  END LOOP;

  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conrelid = 'club_attendance'::regclass
                   AND conname = 'club_attendance_status_check') THEN
    ALTER TABLE club_attendance ADD CONSTRAINT club_attendance_status_check
      CHECK (status IN ('PRESENT', 'LATE', 'ABSENT', 'JUSTIFIED'));
  END IF;
END;
$$;

-- ---------------------------------------------------------------------------
-- 2. club_attendance: marcas, puntos y unidad
-- ---------------------------------------------------------------------------
ALTER TABLE club_attendance ADD COLUMN IF NOT EXISTS marks jsonb NOT NULL DEFAULT '[]';

ALTER TABLE club_attendance ADD COLUMN IF NOT EXISTS points smallint NOT NULL DEFAULT 0
  CONSTRAINT club_attendance_points_check CHECK (points BETWEEN 0 AND 20);

ALTER TABLE club_attendance ADD COLUMN IF NOT EXISTS conduct_points smallint NOT NULL DEFAULT 0
  CONSTRAINT club_attendance_conduct_points_check CHECK (conduct_points BETWEEN 0 AND points);

-- El relleno va dentro del bloque: un `unit_id` vacío posterior es legítimo.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_schema = current_schema()
                   AND table_name = 'club_attendance' AND column_name = 'unit_id') THEN
    ALTER TABLE club_attendance
      ADD COLUMN unit_id uuid NULL REFERENCES club_units(id) ON DELETE SET NULL;
    UPDATE club_attendance a SET unit_id = ms.unit_id
    FROM club_memberships ms
    WHERE ms.id = a.membership_id AND ms.unit_id IS NOT NULL;
  END IF;
END;
$$;

-- ---------------------------------------------------------------------------
-- 3. club_meetings: copia de configuración y programa
-- ---------------------------------------------------------------------------
-- La copia «heredada» solo se pone al crear la columna.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_schema = current_schema()
                   AND table_name = 'club_meetings' AND column_name = 'sheet') THEN
    ALTER TABLE club_meetings ADD COLUMN sheet jsonb NULL;
    UPDATE club_meetings m
    SET sheet = '{"v": 1, "legacy": true, "points_enabled": false, "punctuality_points": 0, "marks": []}'
    WHERE m.held_on < CURRENT_DATE
       OR EXISTS (SELECT 1 FROM club_attendance a WHERE a.meeting_id = m.id);
  END IF;
END;
$$;

ALTER TABLE club_meetings ADD COLUMN IF NOT EXISTS programme jsonb NOT NULL DEFAULT '[]';

-- ---------------------------------------------------------------------------
-- 4. Configuración de la hoja de cada club
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS club_sheet_settings (
  club_id            uuid        PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
  points_enabled     boolean     NOT NULL DEFAULT true,
  punctuality_points smallint    NOT NULL DEFAULT 2
    CONSTRAINT club_sheet_settings_punctuality_check CHECK (punctuality_points BETWEEN 0 AND 10),
  marks              jsonb       NOT NULL,
  updated_at         timestamptz NOT NULL DEFAULT now(),
  updated_by         uuid        REFERENCES users(id) ON DELETE SET NULL
);

-- ---------------------------------------------------------------------------
-- 5. El plan de cada unidad en una reunión
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS club_meeting_unit_plans (
  meeting_id     uuid        NOT NULL REFERENCES club_meetings(id) ON DELETE CASCADE,
  unit_id        uuid        NOT NULL REFERENCES club_units(id) ON DELETE CASCADE,
  program_id     uuid        NOT NULL REFERENCES programs(id),
  requirement_id uuid        NULL REFERENCES program_requirements(id) ON DELETE SET NULL,
  note           varchar(120),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  updated_by     uuid        REFERENCES users(id) ON DELETE SET NULL,
  PRIMARY KEY (meeting_id, unit_id)
);

COMMENT ON TABLE club_sheet_settings IS
  'Cómo puntúa la hoja de reunión cada club (036). Sin fila, valen los valores de inicio.';
COMMENT ON TABLE club_meeting_unit_plans IS
  'Qué trabaja cada unidad en una reunión (036).';
COMMENT ON COLUMN club_meetings.sheet IS
  'Copia congelada de la configuración con la que se puntúa la reunión (036). NULL: aún no se ha congelado.';
