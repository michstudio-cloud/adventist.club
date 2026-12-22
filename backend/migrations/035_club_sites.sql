-- 035_club_sites.sql
-- Marca blanca por club, etapa 1: cada club puede tener su propia marca y sus dominios.
--
-- QUÉ CAMBIA: crea DOS tablas nuevas, `club_brands` (una fila por club: nombres, colores,
-- imágenes) y `club_sites` (los dominios por los que se entra a un club). No toca otras tablas
-- y no reescribe filas existentes. Sin fila en ellas, todo sigue como hasta hoy.
--
-- APLICAR ANTES DE DESPLEGAR EL CÓDIGO, después de 034. Idempotente.
-- Vuelta atrás: DROP TABLE club_sites; DROP TABLE club_brands;
--
-- Las referencias a `users` son ON DELETE SET NULL (se puede borrar a quien editó); las de
-- `organizations` son en cascada (la marca y los dominios se van con el club).

CREATE TABLE IF NOT EXISTS club_brands (
  club_id         uuid         PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
  slug            varchar(40)  NOT NULL,
  display_name    varchar(80),
  short_name      varchar(12),
  color           varchar(7),
  accent          varchar(7),
  font            varchar(20)  NOT NULL DEFAULT 'geist',
  scheme          varchar(5)   NOT NULL DEFAULT 'auto',
  wordmark_url    text,
  icon_url        text,
  cover_url       text,
  share_image_url text,
  cover_alt       varchar(160),
  tagline         varchar(160),
  contact_email   varchar(254),
  published       boolean      NOT NULL DEFAULT false,
  created_at      timestamptz  NOT NULL DEFAULT now(),
  updated_at      timestamptz  NOT NULL DEFAULT now(),
  updated_by      uuid         REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS club_sites (
  id           uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
  club_id      uuid         NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  host         varchar(253) NOT NULL,
  kind         varchar(10)  NOT NULL,
  status       varchar(10)  NOT NULL DEFAULT 'pending',
  is_primary   boolean      NOT NULL DEFAULT false,
  created_at   timestamptz  NOT NULL DEFAULT now(),
  created_by   uuid         REFERENCES users(id) ON DELETE SET NULL,
  activated_by uuid         REFERENCES users(id) ON DELETE SET NULL,
  activated_at timestamptz,
  disabled_at  timestamptz
);

COMMENT ON TABLE club_brands IS
  'Marca propia de un club (035). Solo se muestra en sus dominios cuando published es true.';
COMMENT ON TABLE club_sites IS
  'Dominios de un club (035). Solo resuelven los que están en estado active.';

CREATE UNIQUE INDEX IF NOT EXISTS club_brands_slug_key ON club_brands (slug);

CREATE INDEX IF NOT EXISTS club_sites_club_idx ON club_sites (club_id);
CREATE UNIQUE INDEX IF NOT EXISTS club_sites_host_key ON club_sites (host);
-- Un solo dominio principal por club.
CREATE UNIQUE INDEX IF NOT EXISTS club_sites_primary_key ON club_sites (club_id) WHERE is_primary;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_brands_slug_ck') THEN
    ALTER TABLE club_brands ADD CONSTRAINT club_brands_slug_ck
      CHECK (slug ~ '^[a-z0-9]([a-z0-9-]{1,38})[a-z0-9]$');
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_brands_color_ck') THEN
    ALTER TABLE club_brands ADD CONSTRAINT club_brands_color_ck
      CHECK (color IS NULL OR color ~ '^#[0-9A-Fa-f]{6}$');
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_brands_accent_ck') THEN
    ALTER TABLE club_brands ADD CONSTRAINT club_brands_accent_ck
      CHECK (accent IS NULL OR accent ~ '^#[0-9A-Fa-f]{6}$');
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_brands_scheme_ck') THEN
    ALTER TABLE club_brands ADD CONSTRAINT club_brands_scheme_ck
      CHECK (scheme IN ('auto', 'light', 'dark'));
  END IF;
  -- Sin color principal no hay nada que publicar.
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_brands_published_ck') THEN
    ALTER TABLE club_brands ADD CONSTRAINT club_brands_published_ck
      CHECK (NOT published OR color IS NOT NULL);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_sites_host_ck') THEN
    ALTER TABLE club_sites ADD CONSTRAINT club_sites_host_ck
      CHECK (host = lower(host));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_sites_kind_ck') THEN
    ALTER TABLE club_sites ADD CONSTRAINT club_sites_kind_ck
      CHECK (kind IN ('custom', 'platform'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_sites_status_ck') THEN
    ALTER TABLE club_sites ADD CONSTRAINT club_sites_status_ck
      CHECK (status IN ('pending', 'active', 'disabled'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'club_sites_primary_ck') THEN
    ALTER TABLE club_sites ADD CONSTRAINT club_sites_primary_ck
      CHECK (NOT is_primary OR status = 'active');
  END IF;
END;
$$;
