-- 040_ministry_reach.sql
-- Dirección por ministerio: lo que puede ser de un solo ministerio del club.
-- Spec: docs/superpowers/specs/2026-12-29-direccion-por-ministerio-design.md
--
-- QUÉ CAMBIA:
--   1. `club_units`, `club_meetings` y `club_invitations`: columna nueva `ministry_id`
--      (NULL: del club entero, que es lo que son todas las filas que ya existen).
--   2. El nombre de una unidad activa y la identidad de una reunión (fecha, tipo y título)
--      pasan a ser únicos por club Y ministerio. Los dos índices conservan su nombre.
--   3. `club_invitations`: el rol admite además CLUB_DIRECTOR, y columna nueva `post`
--      ('DIRECTOR_JA'), solo para un director sin ministerio.
--   4. `club_officers`: el cargo admite además DIRECTOR_JA.
--
-- No borra ni reescribe ninguna fila: no hay relleno. La API anterior ignora las columnas.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 039. Idempotente.
-- En una sola transacción (psql -1 -f 040_ministry_reach.sql), y dentro de ella primero:
--   SET LOCAL lock_timeout = '5s';
--
-- ANTES de publicar el código anterior: otro rol, o de baja, a toda dirección de ministerio o JA
-- invitada. Para él, todas dirigen el club entero. Y cerrar los cargos DIRECTOR_JA que queden
-- abiertos: no conoce ese cargo, y la página pública del club falla con él.
--
-- Vuelta atrás (con el código anterior ya publicado), en este orden. Los dos índices de antes
-- solo se pueden crear si ningún club repite entre ministerios un nombre de unidad activa o
-- una reunión. Estas dos consultas, antes de empezar, no deben dar filas:
--   SELECT club_id, lower(name) FROM club_units WHERE status = 'active'
--     GROUP BY 1, 2 HAVING count(*) > 1;
--   SELECT club_id, held_on, kind, lower(coalesce(title, '')) FROM club_meetings
--     GROUP BY 1, 2, 3, 4 HAVING count(*) > 1;
--   DELETE FROM club_invitations WHERE role = 'CLUB_DIRECTOR';
--   DELETE FROM club_officers WHERE title = 'DIRECTOR_JA';
--   DROP INDEX club_units_active_name_key;
--   DROP INDEX ux_club_meetings_identity;
--   ALTER TABLE club_invitations DROP COLUMN post, DROP COLUMN ministry_id;  -- y sus reglas
--   ALTER TABLE club_units DROP COLUMN ministry_id;
--   ALTER TABLE club_meetings DROP COLUMN ministry_id;
--   CREATE UNIQUE INDEX club_units_active_name_key
--     ON club_units (club_id, lower(name)) WHERE status = 'active';
--   CREATE UNIQUE INDEX ux_club_meetings_identity
--     ON club_meetings (club_id, held_on, kind, lower(coalesce(title, '')));
--   ALTER TABLE club_invitations DROP CONSTRAINT club_invitations_role_check;
--   ALTER TABLE club_invitations ADD CONSTRAINT club_invitations_role_check
--     CHECK (role IN ('STUDENT', 'COUNSELOR', 'INSTRUCTOR', 'CLUB_SECRETARY'));
--   ALTER TABLE club_officers DROP CONSTRAINT club_officers_title_check;
--   ALTER TABLE club_officers ADD CONSTRAINT club_officers_title_check
--     CHECK (title IN ('DIRECTOR', 'SUBDIRECTOR', 'SECRETARIO', 'TESORERO', 'CAPELLAN',
--                      'CONSEJERO', 'INSTRUCTOR', 'OTRO'));

-- ---------------------------------------------------------------------------
-- 1. Invitaciones
-- ---------------------------------------------------------------------------
ALTER TABLE club_invitations ADD COLUMN IF NOT EXISTS ministry_id uuid NULL REFERENCES ministries(id);
ALTER TABLE club_invitations ADD COLUMN IF NOT EXISTS post varchar(12) NULL;

ALTER TABLE club_invitations DROP CONSTRAINT IF EXISTS club_invitations_role_check;
ALTER TABLE club_invitations ADD CONSTRAINT club_invitations_role_check
  CHECK (role IN ('STUDENT', 'COUNSELOR', 'INSTRUCTOR', 'CLUB_SECRETARY', 'CLUB_DIRECTOR'));

ALTER TABLE club_invitations DROP CONSTRAINT IF EXISTS club_invitations_post_ck;
ALTER TABLE club_invitations ADD CONSTRAINT club_invitations_post_ck
  CHECK (post IN ('DIRECTOR_JA'));

ALTER TABLE club_invitations DROP CONSTRAINT IF EXISTS club_invitations_post_role_ck;
ALTER TABLE club_invitations ADD CONSTRAINT club_invitations_post_role_ck
  CHECK (post IS NULL OR (role = 'CLUB_DIRECTOR' AND ministry_id IS NULL));

-- ---------------------------------------------------------------------------
-- 2. Unidades
-- ---------------------------------------------------------------------------
ALTER TABLE club_units ADD COLUMN IF NOT EXISTS ministry_id uuid NULL REFERENCES ministries(id);

DROP INDEX IF EXISTS club_units_active_name_key;
CREATE UNIQUE INDEX IF NOT EXISTS club_units_active_name_key
  ON club_units (club_id, coalesce(ministry_id, '00000000-0000-0000-0000-000000000000'::uuid), lower(name))
  WHERE status = 'active';

-- ---------------------------------------------------------------------------
-- 3. Reuniones
-- ---------------------------------------------------------------------------
ALTER TABLE club_meetings ADD COLUMN IF NOT EXISTS ministry_id uuid NULL REFERENCES ministries(id);

DROP INDEX IF EXISTS ux_club_meetings_identity;
CREATE UNIQUE INDEX IF NOT EXISTS ux_club_meetings_identity
  ON club_meetings (club_id, coalesce(ministry_id, '00000000-0000-0000-0000-000000000000'::uuid),
                    held_on, kind, lower(coalesce(title, '')));

-- ---------------------------------------------------------------------------
-- 4. Cargos: los ocho de 015 y DIRECTOR_JA
-- ---------------------------------------------------------------------------
ALTER TABLE club_officers DROP CONSTRAINT IF EXISTS club_officers_title_check;
ALTER TABLE club_officers ADD CONSTRAINT club_officers_title_check
  CHECK (title IN ('DIRECTOR', 'SUBDIRECTOR', 'SECRETARIO', 'TESORERO', 'CAPELLAN', 'CONSEJERO',
                   'INSTRUCTOR', 'OTRO', 'DIRECTOR_JA'));
