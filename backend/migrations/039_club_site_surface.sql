-- 039_club_site_surface.sql
-- Dos espacios por club: cada dominio dice para qué sirve.
--
-- QUÉ CAMBIA: añade a `club_sites` la columna `surface` ('door', el sitio del club; 'admin' y
-- 'dash', sus dos espacios). Los dominios que ya existen quedan como 'door'. Solo un dominio
-- propio (`custom`) puede ser un espacio, el principal es siempre la puerta y cada club tiene
-- como mucho un espacio activo de cada tipo. No toca otras tablas.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 038. Idempotente.
-- Vuelta atrás (con el código anterior ya publicado). Antes hay que borrar las filas 'admin' y
-- 'dash': sin la columna pasan, sin avisar, a ser dominios corrientes y cuentan para el límite de 5.
--   DELETE FROM club_sites WHERE surface IN ('admin', 'dash');
--   ALTER TABLE club_sites DROP COLUMN surface;   -- se lleva sus reglas y su índice

ALTER TABLE club_sites ADD COLUMN IF NOT EXISTS surface varchar(10) NOT NULL DEFAULT 'door';

ALTER TABLE club_sites DROP CONSTRAINT IF EXISTS club_sites_surface_ck;
ALTER TABLE club_sites ADD CONSTRAINT club_sites_surface_ck
  CHECK (surface IN ('door', 'admin', 'dash'));

ALTER TABLE club_sites DROP CONSTRAINT IF EXISTS club_sites_surface_kind_ck;
ALTER TABLE club_sites ADD CONSTRAINT club_sites_surface_kind_ck
  CHECK (surface = 'door' OR kind = 'custom');

ALTER TABLE club_sites DROP CONSTRAINT IF EXISTS club_sites_primary_door_ck;
ALTER TABLE club_sites ADD CONSTRAINT club_sites_primary_door_ck
  CHECK (NOT is_primary OR surface = 'door');

CREATE UNIQUE INDEX IF NOT EXISTS club_sites_surface_key
  ON club_sites (club_id, surface) WHERE surface <> 'door' AND status = 'active';

COMMENT ON COLUMN club_sites.surface IS
  'door: el sitio del club. admin y dash: sus dos espacios (039)';
