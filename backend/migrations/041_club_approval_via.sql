-- 041_club_approval_via.sql
-- Dirección por ministerio: quién nombró a un director, el club o la administración.
-- Spec: docs/superpowers/specs/2026-12-29-direccion-por-ministerio-design.md (D6)
--
-- QUÉ CAMBIA:
--   1. `users`: columna nueva `club_approval_via`. 'club' en quien fue nombrado desde el propio
--      club (la nómina o una invitación del club). NULL en los demás, que es lo que son todas
--      las filas que ya existen.
--
-- PARA QUÉ: los 60 días de gracia de un director para tratar con menores sin carta de la
-- iglesia salen de la aprobación de la asociación. Con 'club' no hay gracia.
--
-- No borra ni reescribe ninguna fila: no hay relleno. La API anterior ignora la columna.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 040, también en los nodos de evento: con el
-- código nuevo sobre una base sin ella falla toda lectura de `users`. Idempotente.
-- En una sola transacción (psql -1 -f 041_club_approval_via.sql), y dentro de ella primero:
--   SET LOCAL lock_timeout = '5s';
--
-- Vuelta atrás (con el código anterior ya publicado):
--   ALTER TABLE users DROP COLUMN club_approval_via;  -- y su regla
-- El código anterior da los 60 días de gracia también a quien nombró el club. Para saber a
-- quiénes, antes de quitar la columna:
--   SELECT id FROM users WHERE club_approval_via = 'club';

ALTER TABLE users ADD COLUMN IF NOT EXISTS club_approval_via varchar(12) NULL;

ALTER TABLE users DROP CONSTRAINT IF EXISTS users_club_approval_via_ck;
ALTER TABLE users ADD CONSTRAINT users_club_approval_via_ck
  CHECK (club_approval_via IN ('club'));
