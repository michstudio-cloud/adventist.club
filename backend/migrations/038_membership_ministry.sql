-- 038_membership_ministry.sql
-- El ministerio de una persona en su club y la intención de entrar que deja el registro.
--
-- QUÉ CAMBIA: añade a `club_memberships` las columnas `ministry_id` y `requested_post` (vacías
-- en las membresías anteriores) y crea la tabla `signup_join_intents`, con una fila por persona
-- que se registró pidiendo entrar a un club y aún no verificó su correo. No reescribe filas.
-- `requested_post` es solo una pista para quien aprueba: no da ningún cargo ni permiso.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 037. Idempotente.
-- Vuelta atrás (con el código anterior ya publicado):
--   DROP TABLE signup_join_intents;
--   ALTER TABLE club_memberships DROP COLUMN requested_post, DROP COLUMN ministry_id;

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

COMMENT ON COLUMN club_memberships.ministry_id IS
  'Ministerio de la persona en este club (NULL = sin indicar).';
COMMENT ON COLUMN club_memberships.requested_post IS
  'En qué dijo la persona que viene a servir. Es una pista para quien aprueba, no un permiso.';
COMMENT ON TABLE signup_join_intents IS
  'Club al que alguien pidió entrar al registrarse. Se consume al verificar el correo y vale 30 días.';
