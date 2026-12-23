-- 037_sessions_valid_after.sql
-- Restablecer la contraseña cierra las sesiones abiertas antes.
--
-- QUÉ CAMBIA: añade a `users` la columna `sessions_valid_after` (vacía en todas las cuentas).
-- No reescribe filas: con la columna vacía las sesiones siguen como hasta hoy. La llena el
-- restablecimiento de contraseña, y desde entonces no se renueva una sesión iniciada antes.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 036. Idempotente.
-- Vuelta atrás (con el código anterior ya publicado):
--   ALTER TABLE users DROP COLUMN sessions_valid_after;

ALTER TABLE users ADD COLUMN IF NOT EXISTS sessions_valid_after timestamptz NULL;

COMMENT ON COLUMN users.sessions_valid_after IS
  'Las sesiones iniciadas antes de este momento ya no se renuevan (NULL = ninguna cerrada).';
