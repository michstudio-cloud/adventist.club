# Marca blanca por club · etapa 1 · backend — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que la marca y los dominios de cada club sean datos del API: guardarlos, validarlos, resolver un dominio a su club sin sesión, y enviar los correos del acceso con la marca y los enlaces del sitio del club.

**Architecture:** Dos tablas nuevas (`club_brands`, `club_sites`) junto a `organizations`. Un router `sites` con la resolución pública y la gestión; las imágenes siguen el patrón del logo del club en `routers/media.py`. La app web dice por qué dominio llegó cada petición con `X-Site-Host`, que solo se cree junto al secreto `X-Proxy-Auth` que ya existe. Los correos reciben una marca opcional (`EmailBrand`); sin ella salen idénticos a hoy.

**Tech Stack:** FastAPI 0.116, SQLAlchemy 2 async + asyncpg, PostgreSQL (Neon en producción), Pydantic 2, Pillow, slowapi/limits, Resend, pytest + pytest-asyncio + httpx.

**Spec:** `docs/superpowers/specs/2026-12-17-marca-blanca-club-design.md` (copia de la del repositorio de la app web; §1, §2, §3, §10 y §13 son los que construye este plan). El plan hermano, para la app web, es `docs/superpowers/plans/2026-12-18-marca-blanca-web.md` en `conquistadores-app`; el **contrato** entre los dos es la sección «Contrato con la app web» de abajo.

## Global Constraints

- Todo vive en `backend/`. Comandos desde `backend/` con el entorno de la Tarea 0.
- Migración: un solo archivo `migrations/035_club_sites.sql`, **idempotente** (`IF NOT EXISTS`, bloques `DO $$` para las restricciones), con cabecera «qué cambia / aplicar antes de desplegar / vuelta atrás» como `027_event_branding.sql`. No toca ni reescribe filas existentes. `032` y `033` están tomadas por PR abiertos: no usarlas.
- **Nada cambia para quien no usa marca blanca**: sin fila en `club_brands`, sin `X-Site-Host` y sin `brand`, cada respuesta y cada correo de hoy quedan byte a byte iguales. `tests/test_email_templates.py` y el resto de la suite pasan sin tocar sus aserciones.
- Colores `#RRGGBB`, guardados en mayúsculas, validados como `_hex_color` de `app/schemas/event.py`.
- Imágenes: solo WebP, PNG o JPEG reales (`storage.content_matches_type`), **nunca SVG**; solo en el almacén público, bajo `clubs/<club_id>/`. Las direcciones de imagen no se aceptan por `PATCH`: solo las escribe la subida.
- Permiso de marca = el del logo: `club_logo.require_logo_rights` (director del club y administración de su campo; ni secretaría ni coordinación de zona). Dominios: solo `MASTER_GC` en esta etapa.
- `X-Site-Host` solo se cree si `X-Proxy-Auth` coincide con `settings.proxy_shared_secret` (comparación `hmac.compare_digest`, como hoy la IP). Sin secreto configurado, nunca.
- La resolución pública devuelve **solo marca**: nada de miembros, dirección, coordenadas ni reuniones.
- Detalles de error = códigos que la app lee, en `snake_case` con prefijo `club_brand_` o `club_site_`.
- Cada cambio de marca o de dominio deja fila en la auditoría (`record_audit`), como el logo.
- Código y comentarios en inglés, textos al usuario y cabecera de la migración en español: la convención del repositorio.
- Reglas del propietario para comandos destructivos (obligatorias, también en cada encargo a un subagente): nunca `rm -r`, `rsync --delete`, `find -delete` ni `git clean -x` con un destino armado con una variable que pueda estar vacía; usar rutas absolutas literales o `${VAR:?}` con prefijo fijo. Copias para comprobar, a una ruta fija del scratchpad de la sesión. Nunca encadenar un comando destructivo tras `;` detrás de un paso que pueda fallar: `&&` y `set -euo pipefail`. Antes de un borrado recursivo, imprimir el destino resuelto y comprobar que está dentro del proyecto o del scratchpad. Si el gancho `guard-destructive.py` bloquea un comando, se arregla la ruta; no se rodea. Los worktrees van dentro del repositorio (`<repo>/.worktrees/<nombre>`).
- No se hace `push`, ni PR, ni se aplica nada a Neon ni a Render sin que el propietario lo pida. La migración contra producción la aplica el propietario (o la pide expresamente).

## Contrato con la app web

Lo que la app web da por cierto. Cambiar algo de aquí obliga a cambiar el plan hermano.

**`GET /api/v1/sites/resolve?host=<dominio>`** — sin sesión.

- 200 con `ClubSiteOut` si `host` (normalizado) es un `club_sites` con `status = 'active'` y la marca del club tiene `published = true`. Cualquier otro caso: 404 `{"detail": "site_not_found"}`.
- Cabeceras del 200: `ETag: "<version>"` y `Cache-Control: public, max-age=60`. Con `If-None-Match` igual → 304 sin cuerpo. El 404 lleva `Cache-Control: public, max-age=15`.
- `GET /api/v1/sites/resolve?slug=<slug>` — **solo** con `X-Proxy-Auth` válido (si no, 404 igual que un dominio desconocido). Devuelve la marca de ese `slug` aunque no esté publicada ni tenga dominio activo, con `preview: true`, `requested_host: ""`, `is_canonical: true` y `host` = el dominio principal activo si lo hay, o `""`. Es para desarrollo (`<slug>.localhost`) y despliegues de prueba. Toda respuesta a una consulta por `slug` lleva `Cache-Control: no-store` y ninguna lleva `ETag`: una vista previa sin publicar no puede quedar en una caché compartida.

```json
{
  "club": {"id": "<uuid>", "name": "Club Mahanaim"},
  "ministry": {"id": "<uuid>", "slug": "pathfinders", "name": "Conquistadores"},
  "slug": "mahanaim",
  "host": "clubmahanaim.org",
  "requested_host": "www.clubmahanaim.org",
  "is_canonical": false,
  "preview": false,
  "version": "5f2c9a…",
  "brand": {
    "name": "Mahanaim", "short_name": "Mahanaim",
    "color": "#1D4ED8", "accent": "#F59E0B",
    "font": "geist", "scheme": "auto",
    "logo_url": "https://media…/clubs/<id>/logo-….webp",
    "wordmark_url": null, "icon_url": null, "cover_url": null, "share_image_url": null,
    "cover_alt": null, "tagline": null, "contact_email": null
  }
}
```

`host` es el dominio canónico (el `is_primary` activo; si ninguno lo es, el pedido). `brand.name` nunca viene vacío (`display_name` o, si falta, el nombre del club); `brand.short_name` nunca vacío (`short_name` o los primeros 12 caracteres de `brand.name`). `brand.color` puede ser `null` solo con `preview: true`. `ministry` puede ser `null`. `version` cambia cuando cambia cualquier dato de la respuesta.

**`X-Site-Host: <dominio>`** — la app lo envía en todas sus llamadas servidor→API junto a `X-Proxy-Auth`. El API lo usa en `POST /auth/register`, `POST /auth/forgot-password`, `POST /auth/send-verification-email`, la verificación de correo (por código y por enlace) y nada más en esta etapa.

**Fuentes** (`font`): `geist`, `inter`, `manrope`, `montserrat`, `nunito`, `poppins`, `lora`. **Aspecto** (`scheme`): `auto`, `light`, `dark`.

**Gestión** (con sesión; la app las usa desde `/admin` y, en dominios compartidos, desde el panel):

| Ruta | Quién | Qué |
|---|---|---|
| `GET /clubs/{club_id}/brand` | miembro activo del club, o permiso de logo | `ClubBrandOut` (404 `club_brand_not_set` si no hay fila) |
| `PATCH /clubs/{club_id}/brand` | permiso de logo | crea la fila si falta; `ClubBrandOut` |
| `POST`, `DELETE /media/clubs/{club_id}/brand/{kind}` | permiso de logo | `kind` ∈ `icon`, `wordmark`, `cover`, `share`; multipart `file`; `ClubBrandOut`. `DELETE` responde 404 `club_brand_not_set` si el club no tiene marca |
| `GET /clubs/{club_id}/sites` | permiso de logo | lista de `ClubSiteRow` |
| `POST /clubs/{club_id}/sites` | MASTER | `{host, kind}` → `ClubSiteRow` (queda `pending`) |
| `PATCH /club-sites/{site_id}` | MASTER | `{status?: "active"|"disabled", is_primary?: true}` → `ClubSiteRow` |
| `DELETE /club-sites/{site_id}` | MASTER | 204 |

**`sites/resolve` es sólo para el servidor de la app**: su proxy nunca debe exponer esa ruta a los navegadores (la vista previa `?slug=` y la exención de límite se conceden por `X-Proxy-Auth`, que el proxy añade).

### Rutas que el API pone en los correos de un sitio de club

La app debe servirlas en el dominio de cada club:

- `/verify-email?token=…` — verificación pedida desde el sitio del club.
- `/reset-password?token=…` — sólo para miembros activos de ese club sin ningún rol de administración; al resto le llega el enlace de la plataforma, aunque lo pida desde el sitio del club.
- `/auth/login` — el botón de la bienvenida.
- `/join?t=…` — invitación a ese club.
- `/invitacion?t=…` — sólo en una invitación de organización de ese mismo club cuyo `return_to` sea su dominio.

`/consent?t=…` se envía siempre con el origen de la plataforma, nunca con el de un club.

## Review Focus

1. **Dominio escrito de otra forma** (`Mahanaim.ORG`, punto final, con puerto, con `https://`, con espacios): al registrar y al resolver se normaliza igual, y un dominio no puede quedar registrado dos veces con distinta caja. → pruebas en Tareas 4 y 5.
2. **Marca y dominio desacompasados** (marca publicada con dominio desactivado; dominio activo con marca sin publicar; club dado de baja): la resolución da 404 y los correos salen con la marca de la plataforma, nunca a medias. → Tareas 5 y 7.
3. **`X-Site-Host` sin secreto, con secreto equivocado o con un dominio que no es de ningún club**: se ignora en silencio; la petición sigue y el correo sale como hoy. Nunca un 4xx/5xx por esa cabecera. → Tareas 5 y 7.
4. **Nombre de club hostil** (comillas, `<`, salto de línea, emoji, 180 caracteres) en el remitente y en el HTML del correo: escapado en el cuerpo y sin inyección de cabeceras en el `From`. → Tarea 6.
5. **Principal único**: activar, marcar principal, desactivar o borrar el principal deja exactamente un principal entre los activos (o ninguno si no queda activo); dos llamadas a la vez terminan en 409, no en 500. → Tarea 4.

---

### Task 0: Entorno de trabajo y línea base

**Files:**
- Create: worktree `<repositorio del API>/.worktrees/marca-blanca` (rama `feat/marca-blanca` desde `origin/main`)
- Modify: `.git/info/exclude` (añadir `.worktrees/`, si falta)
- Move: los dos documentos sin seguimiento del checkout principal (`docs/superpowers/specs/2026-12-17-marca-blanca-club-design.md` y este plan) al mismo sitio dentro del worktree

- [ ] **Step 1:** Crear el worktree con la skill `superpowers:using-git-worktrees` en la ruta de arriba. Mover los dos documentos al worktree (rutas absolutas literales, `mv`, no `rm`) y hacer el primer commit: `docs: diseño y plan de marca blanca por club (etapa 1, backend)`.
- [ ] **Step 2:** Entorno Python: `/opt/homebrew/bin/python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt` dentro de `backend/` del worktree (`.venv` ya debe estar ignorado; si no, añadirlo a `.git/info/exclude`).
- [ ] **Step 3:** Base de pruebas local: `docker run -d --name adventist-test-pg -e POSTGRES_USER=test -e POSTGRES_HOST_AUTH_METHOD=trust -p 55432:5432 postgres:16` y, cuando acepte conexiones, `scripts/db_bootstrap.sh --create --test-fixtures postgresql://test@127.0.0.1:55432/pruebas`.
- [ ] **Step 4:** Línea base: `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas .venv/bin/python -m pytest -q`. Expected: todo pasa (anotar el número de pruebas y de saltadas en el informe; una prueba que ya falla en `main` se anota y no se arregla aquí).

Estos dos valores (`TZ=UTC TEST_DATABASE_URL=…/pruebas`) van delante de **cada** `pytest` del plan; abajo se abrevian como `pytest`.

### Task 1: Migración 035 y modelos

**Files:**
- Create: `backend/migrations/035_club_sites.sql`
- Modify: `backend/app/models.py` (dos clases nuevas tras `OrganizationMinistry`)
- Test: `backend/tests/test_club_sites_schema.py`

**Interfaces:**
- Produces: tablas y modelos `ClubBrand` (`__tablename__ = "club_brands"`) y `ClubSite` (`"club_sites"`), con los nombres de columna de abajo como atributos.

`club_brands`:

| Columna | Tipo | Regla |
|---|---|---|
| `club_id` | `uuid` PK | `REFERENCES organizations(id) ON DELETE CASCADE` |
| `slug` | `varchar(40) NOT NULL` | índice único `club_brands_slug_key`; `CHECK (slug ~ '^[a-z0-9]([a-z0-9-]{1,38})[a-z0-9]$')` |
| `display_name` | `varchar(80)` | |
| `short_name` | `varchar(12)` | |
| `color`, `accent` | `varchar(7)` | `CHECK (… ~ '^#[0-9A-Fa-f]{6}$')` cada una |
| `font` | `varchar(20) NOT NULL DEFAULT 'geist'` | |
| `scheme` | `varchar(5) NOT NULL DEFAULT 'auto'` | `CHECK (scheme IN ('auto','light','dark'))` |
| `wordmark_url`, `icon_url`, `cover_url`, `share_image_url` | `text` | |
| `cover_alt`, `tagline` | `varchar(160)` | |
| `contact_email` | `varchar(254)` | |
| `published` | `boolean NOT NULL DEFAULT false` | `CHECK (NOT published OR color IS NOT NULL)` |
| `created_at`, `updated_at` | `timestamptz NOT NULL DEFAULT now()` | |
| `updated_by` | `uuid` | `REFERENCES users(id) ON DELETE SET NULL` |

`club_sites`:

| Columna | Tipo | Regla |
|---|---|---|
| `id` | `uuid` PK `DEFAULT gen_random_uuid()` | |
| `club_id` | `uuid NOT NULL` | `REFERENCES organizations(id) ON DELETE CASCADE`; índice `club_sites_club_idx` |
| `host` | `varchar(253) NOT NULL` | índice único `club_sites_host_key`; `CHECK (host = lower(host))` |
| `kind` | `varchar(10) NOT NULL` | `CHECK (kind IN ('custom','platform'))` |
| `status` | `varchar(10) NOT NULL DEFAULT 'pending'` | `CHECK (status IN ('pending','active','disabled'))` |
| `is_primary` | `boolean NOT NULL DEFAULT false` | índice único parcial `club_sites_primary_key ON (club_id) WHERE is_primary`; `CHECK (NOT is_primary OR status = 'active')` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` | |
| `created_by`, `activated_by` | `uuid` | `REFERENCES users(id) ON DELETE SET NULL` |
| `activated_at`, `disabled_at` | `timestamptz` | |

Las referencias a `users` son `SET NULL` porque `tests/conftest.py` borra usuarios antes que organizaciones; las de `organizations` en cascada hacen que su limpieza no necesite cambios.

- [ ] **Step 1: Prueba que falla** — `tests/test_club_sites_schema.py` (`pytestmark = requires_db`, `factory = module_factory("sitesschema")`), con SQL directo (`SessionLocal`, `text`) sobre un club de `factory.org("club", "club")`:

```python
async def test_tables_exist():
    row = await fetch_one("SELECT to_regclass('public.club_brands')::text AS brands, to_regclass('public.club_sites')::text AS sites")
    assert (row["brands"], row["sites"]) == ("club_brands", "club_sites")

async def test_brand_constraints(factory):
    # slug "Mahanaim" (mayúscula) -> IntegrityError; color "azul" -> IntegrityError;
    # published=true con color NULL -> IntegrityError; dos clubes con el mismo slug -> IntegrityError

async def test_site_constraints(factory):
    # host "Club.ORG" -> IntegrityError; el mismo host dos veces -> IntegrityError;
    # is_primary=true con status 'pending' -> IntegrityError;
    # dos filas is_primary del mismo club -> IntegrityError

async def test_rows_go_with_the_club(factory):
    # borrar la organización borra su marca y sus dominios; borrar al usuario deja updated_by en NULL
```

- [ ] **Step 2:** `pytest tests/test_club_sites_schema.py -q` → FAIL (`relation "club_brands" does not exist`).
- [ ] **Step 3:** Escribir `035_club_sites.sql` con las dos tablas, índices y restricciones de arriba, y `COMMENT ON TABLE` de cada una. Aplicarla a la base de pruebas con `scripts/db_bootstrap.sh postgresql://test@127.0.0.1:55432/pruebas` (solo aplica lo nuevo) y **volver a ejecutarla a mano una segunda vez** con `psql -f` para comprobar que es idempotente.
- [ ] **Step 4:** Añadir `ClubBrand` y `ClubSite` a `app/models.py` con el estilo `Mapped[...]` del archivo.
- [ ] **Step 5:** `pytest tests/test_club_sites_schema.py -q` → PASS. `pytest tests/test_boot.py -q` → PASS.
- [ ] **Step 6:** Commit `feat(sitios): tablas club_brands y club_sites (migración 035)`.

### Task 2: Marca del club — leer y editar

**Files:**
- Create: `backend/app/schemas/club_site.py`, `backend/app/services/club_brand.py`, `backend/app/routers/sites.py`
- Modify: `backend/app/main.py` (importar e incluir `sites_router.router`)
- Test: `backend/tests/test_club_brand.py`

**Interfaces:**
- Consumes: `ClubBrand` (Tarea 1); `club_logo.get_club`, `club_logo.require_logo_rights`, `club_logo.can_change_logo`; `record_audit`; el ayudante de membresía activa que ya usan las lecturas de `routers/clubs.py` / `rbac.member_club`.
- Produces:
  - `app/schemas/club_site.py`: `FONTS: tuple[str, ...] = ("geist","inter","manrope","montserrat","nunito","poppins","lora")`, `SCHEMES = ("auto","light","dark")`, `ClubBrandOut`, `ClubBrandPatch`.
  - `app/services/club_brand.py`: `RESERVED_SLUGS: frozenset[str]`, `clean_slug(value: str) -> str`, `async get(db, club_id) -> ClubBrand | None`, `async ensure(db, club: Organization, actor: User) -> ClubBrand`, `async apply_patch(db, club, brand, patch: ClubBrandPatch, actor, request) -> ClubBrand`, `as_out(club: Organization, brand: ClubBrand) -> ClubBrandOut`, `public_name(club, brand) -> str`, `public_short_name(club, brand) -> str`.
  - `app/routers/sites.py`: `router = APIRouter(prefix="/api/v1", tags=["sites"])` con `GET` y `PATCH /clubs/{club_id}/brand`.

`ClubBrandOut`: `club_id`, `slug`, `display_name`, `short_name`, `color`, `accent`, `font`, `scheme`, `logo_url` (de `organizations.logo_url`), `wordmark_url`, `icon_url`, `cover_url`, `share_image_url`, `cover_alt`, `tagline`, `contact_email`, `published`, `updated_at`.

`ClubBrandPatch` (todo opcional; un campo enviado como `null` lo borra, uno no enviado no se toca — `model_fields_set`): `slug`, `display_name` (≤ 80), `short_name` (≤ 12), `color`, `accent`, `font` (∈ `FONTS`), `scheme` (∈ `SCHEMES`), `cover_alt` (≤ 160), `tagline` (≤ 160), `contact_email` (`EmailStr`), `published`. `extra="forbid"`: mandar `icon_url` o cualquier otra clave es 422. Textos: se recortan los espacios; vacío = `null`; sin caracteres de control.

Reglas:
- `clean_slug`: minúsculas, 3–40, `[a-z0-9-]`, sin guion al inicio ni al final; 422 `club_brand_slug_invalid`. Reservados (422 `club_brand_slug_reserved`): `www`, `admin`, `api`, `app`, `events`, `eventos`, `dash`, `media`, `mail`, `static`, `assets`, `cdn`, `home`, `styleguide`, `localhost`, `adventist`, `conquistadores`, `aventureros`, `guias-mayores`, `club`, `clubs`, `clubes`, `test`, `staging`, `preview`. Repetido en otro club: 409 `club_brand_slug_taken`.
- `ensure`: si no hay fila, la crea con `slug` derivado del nombre del club (sin acentos, minúsculas, lo que no sea `[a-z0-9]` → `-`, sin el prefijo `club-`), y si está reservado o tomado le añade `-2`, `-3`…
- `published: true` sin `color` (ni en el parche ni ya guardado): 422 `club_brand_color_required`.
- Cada `PATCH` que cambia algo: `updated_at`, `updated_by`, y `record_audit(action="CLUB_BRAND_UPDATE", entity_type="ORGANIZATION", entity_id=club.id, metadata={"changed": [campos]})`. Publicar y despublicar usan `CLUB_BRAND_PUBLISH` / `CLUB_BRAND_UNPUBLISH`.
- `GET` sin fila: 404 `club_brand_not_set` (no crea nada). `GET` permite a quien tenga membresía **activa** en ese club además del permiso de logo; cualquier otro, 403 `club_brand_forbidden`.

- [ ] **Step 1: Pruebas que fallan** — `tests/test_club_brand.py`:

```python
async def test_director_sets_and_reads_the_brand(client, factory):
    # PATCH {"color": "#1d4ed8", "display_name": "  Mahanaim  ", "tagline": ""} -> 200
    # body: color "#1D4ED8", display_name "Mahanaim", tagline None, published False, font "geist",
    #       scheme "auto", slug derivado del nombre del club de la fábrica
    # GET devuelve lo mismo; audit_log tiene CLUB_BRAND_UPDATE con metadata.changed

async def test_who_may_change_it(client, factory):
    # 401 sin sesión; 403 club_logo_forbidden para CLUB_SECRETARY del club, para el director de OTRO club
    # y para un STUDENT miembro; 200 para ADMIN_ASSOCIATION con el club en su ámbito y para MASTER_GC

async def test_members_read_outsiders_do_not(client, factory):
    # miembro activo del club: GET 200; usuario sin membresía: 403 club_brand_forbidden;
    # club sin marca: 404 club_brand_not_set

async def test_validation(client, factory):
    # color "azul" -> 422; font "comic" -> 422; scheme "sepia" -> 422; short_name de 13 -> 422;
    # {"icon_url": "https://x"} -> 422; slug "Mi Club" -> 422 club_brand_slug_invalid;
    # slug "admin" -> 422 club_brand_slug_reserved; slug de otro club -> 409 club_brand_slug_taken

async def test_publish_needs_a_colour(client, factory):
    # {"published": true} sin color -> 422 club_brand_color_required
    # {"published": true, "color": "#000000"} -> 200, published True, auditoría CLUB_BRAND_PUBLISH
    # después {"color": null} -> 422 club_brand_color_required (no se puede dejar publicada sin color)

async def test_null_clears_and_absent_keeps(client, factory):
    # PATCH {"accent": "#F59E0B"}; PATCH {"tagline": "x"} conserva accent; PATCH {"accent": null} lo borra

async def test_slug_from_names(...)  # sin base de datos: "Club Mahanaim" -> "mahanaim"; "Orión Ñandú" -> "orion-nandu";
                                     # "Admin" -> "admin-2"; nombre de 3 símbolos -> un slug válido igualmente
```

- [ ] **Step 2:** `pytest tests/test_club_brand.py -q` → FAIL (404 en la ruta / módulo inexistente).
- [ ] **Step 3:** Implementar esquemas, servicio y las dos rutas; incluir el router en `main.py`.
- [ ] **Step 4:** `pytest tests/test_club_brand.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(sitios): marca del club (GET/PATCH /clubs/{id}/brand)`.

### Task 3: Imágenes de la marca

**Files:**
- Modify: `backend/app/services/club_logo.py` (`validate` acepta límites), `backend/app/services/club_brand.py`, `backend/app/routers/media.py`
- Test: `backend/tests/test_club_brand_images.py`

**Interfaces:**
- Consumes: `club_brand.ensure`, `club_brand.as_out`; `storage.upload_bytes_at`, `storage.key_from_public_url`, `storage.delete_quietly`; el fixture `r2` de `tests/test_media.py` (moverlo a `tests/conftest.py` para compartirlo, sin cambiarlo).
- Produces:
  - `club_logo.validate(data, content_type, *, codes="club_logo", max_bytes=LOGO_MAX_BYTES, max_px=(LOGO_MAX_PX, LOGO_MAX_PX)) -> str` — los valores por defecto dejan el logo y el logo de evento como están.
  - `club_brand.IMAGE_KINDS: dict[str, ImageRule]` con `ImageRule(column: str, max_px: tuple[int, int], max_bytes: int, square: bool)`.
  - `async club_brand.store_image(db, actor, club, brand, kind, file: UploadFile, request) -> str | None` (devuelve la clave anterior a borrar tras el commit) y `club_brand.clear_image(db, actor, club, brand, kind, request) -> str | None`.
  - Rutas `POST` (201) y `DELETE` (200) `/api/v1/media/clubs/{club_id}/brand/{kind}` → `ClubBrandOut`.

| `kind` | Columna | Máx. px (ancho × alto) | Máx. peso | Forma |
|---|---|---|---|---|
| `icon` | `icon_url` | 1024 × 1024 | 500 KB | cuadrada (ancho = alto), mínimo 512 |
| `wordmark` | `wordmark_url` | 1600 × 600 | 300 KB | libre |
| `cover` | `cover_url` | 2400 × 2400 | 900 KB | libre |
| `share` | `share_image_url` | 1600 × 1600 | 600 KB | libre |

Clave en el almacén: `clubs/<club_id>/brand-<kind>-<sha256[:16]>.<ext>`. Códigos de error con prefijo `club_brand_image` (`_images_only`, `_too_large`, `_too_big`, `_unreadable`, más `club_brand_image_not_square` y `club_brand_image_too_small` para el icono). `kind` desconocido: 404. Auditoría `CLUB_BRAND_IMAGE_UPDATE` / `CLUB_BRAND_IMAGE_DELETE` con `metadata={"kind": …, "key": …}`. La imagen anterior de esa carpeta se borra tras el commit, como el logo.

- [ ] **Step 1: Pruebas que fallan** — con imágenes reales generadas con Pillow en la prueba:

```python
async def test_upload_points_the_brand_at_it(client, factory, r2):
    # POST icon PNG 512x512 -> 201; icon_url empieza por "https://media.test/clubs/<club_id>/brand-icon-"
    # r2.objects tiene una entrada con esa Key; crea la fila de marca si no existía

async def test_each_kind_has_its_limits(client, factory, r2):
    # icon 600x400 -> 422 club_brand_image_not_square; icon 256x256 -> 422 club_brand_image_too_small
    # cover 2401x100 -> 422 club_brand_image_too_big; wordmark de 301 KB -> 413 club_brand_image_too_large
    # SVG y GIF -> 415 club_brand_image_images_only; PNG declarado como JPEG -> 415; kind "banner" -> 404

async def test_rights_and_storage(client, factory, r2):
    # secretaría 403 club_logo_forbidden; sin R2 configurado 503 "Almacenamiento no configurado"

async def test_replace_and_delete(client, factory, r2, monkeypatch):
    # segunda subida: se pide borrar la clave anterior; DELETE deja icon_url None y pide borrar la clave
    # DELETE sin imagen: 200 sin auditoría nueva

async def test_logo_rules_unchanged(...)  # club_logo.validate con los valores por defecto sigue rechazando 513 px y 301 KB
```

- [ ] **Step 2:** `pytest tests/test_club_brand_images.py -q` → FAIL.
- [ ] **Step 3:** Implementar. La ruta sigue la forma de `upload_club_logo` (leer `max_bytes + 1`, validar, subir, apuntar, auditar, commit, borrar la anterior).
- [ ] **Step 4:** `pytest tests/test_club_brand_images.py tests/test_media.py tests/test_club_profile.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(sitios): imágenes de la marca del club (icono, wordmark, portada, compartir)`.

### Task 4: Dominios del club

**Files:**
- Create: `backend/app/services/club_sites.py`
- Modify: `backend/app/schemas/club_site.py`, `backend/app/routers/sites.py`, `backend/app/config.py`, `backend/.env.example`
- Test: `backend/tests/test_club_sites.py`

**Interfaces:**
- Consumes: `ClubSite`; `club_logo.get_club`, `require_logo_rights`; `rbac.is_master`; `settings.own_hosts`.
- Produces:
  - `settings.PLATFORM_DOMAINS: str = "adventist.club,conquistadores.app,aventureros.app"` y la propiedad `settings.platform_domains -> tuple[str, ...]`.
  - `club_sites.clean_host(raw: str) -> str`; `club_sites.check_host(host: str, kind: str) -> None`.
  - `async list_for_club(db, club_id) -> list[ClubSite]`, `async create(db, club, host, kind, actor, request) -> ClubSite`, `async set_status(db, site, status, actor, request) -> ClubSite`, `async make_primary(db, site, actor, request) -> ClubSite`, `async remove(db, site, actor, request) -> None`.
  - `async primary_site(db, club_id) -> ClubSite | None` (el activo principal); `async active_hosts(db) -> frozenset[str]` (caché en memoria de 60 s) y `forget_hosts() -> None` (la vacía; la llama todo lo que escribe).
  - Esquemas `ClubSiteRow` (`id`, `club_id`, `host`, `kind`, `status`, `is_primary`, `created_at`, `activated_at`, `disabled_at`), `ClubSiteCreate` (`host`, `kind: Literal["custom","platform"] = "custom"`), `ClubSitePatch` (`status: Literal["active","disabled"] | None`, `is_primary: Literal[True] | None`).
  - Rutas de la tabla «Gestión» del contrato.

Reglas:
- `clean_host`: quita espacios, `http(s)://`, ruta, puerto y el punto final; minúsculas; IDN a punycode (`str.encode("idna")`). Válido: 4–253 caracteres, etiquetas `[a-z0-9-]` de 1–63 sin guion en los extremos, al menos un punto, último tramo alfabético. Una IP, `localhost` o algo sin punto: 422 `club_site_host_invalid`.
- `check_host`: 422 `club_site_host_reserved` si el dominio está en `settings.own_hosts`, o es uno de `platform_domains`. `kind = "custom"`: tampoco puede ser subdominio de un `platform_domains`. `kind = "platform"`: tiene que ser exactamente `<etiqueta>.<uno de platform_domains>` con `<etiqueta>` fuera de `club_brand.RESERVED_SLUGS`.
- Repetido: 409 `club_site_host_taken` (también si la carrera la decide el índice único).
- Activar (`pending`/`disabled` → `active`): `activated_at`, `activated_by`; si el club no tiene principal, este pasa a serlo. Desactivar: `disabled_at`, deja de ser principal y, si queda otro activo, el más antiguo pasa a principal. `is_primary: true` sobre uno que no está `active`: 409 `club_site_not_active`. Marcar principal quita la marca al anterior en la misma transacción.
- Borrar el principal reasigna igual que desactivar. Un club no puede tener más de 5 dominios: 409 `club_site_limit`.
- Auditoría: `CLUB_SITE_CREATE`, `CLUB_SITE_ACTIVATE`, `CLUB_SITE_DISABLE`, `CLUB_SITE_PRIMARY`, `CLUB_SITE_DELETE`, con `metadata={"host": …}`.
- Un `IntegrityError` del índice de principal o de host se traduce a 409, nunca 500.

- [ ] **Step 1: Pruebas que fallan** — `tests/test_club_sites.py`:

```python
@pytest.mark.parametrize("raw,clean", [
    ("Mahanaim.ORG", "mahanaim.org"), (" https://www.ClubMahanaim.org/ ", "www.clubmahanaim.org"),
    ("clubmahanaim.org.", "clubmahanaim.org"), ("clubmahanaim.org:443", "clubmahanaim.org"),
    ("mañana.org", "xn--maana-pta.org"),
])
def test_clean_host(raw, clean): ...

@pytest.mark.parametrize("raw", ["localhost", "mahanaim", "10.0.0.1", "-a.org", "a..org", "a.org/..", "a b.org", ""])
def test_clean_host_rejects(raw): ...   # 422 club_site_host_invalid

def test_reserved_hosts(monkeypatch):
    # custom: "adventist.club", "dash.adventist.club", "x.conquistadores.app" -> club_site_host_reserved
    # platform: "mahanaim.adventist.club" vale; "admin.adventist.club" y "a.b.adventist.club" -> reservado/ inválido

async def test_only_master_manages(client, factory):
    # director: POST 403, PATCH 403, DELETE 403, pero GET /clubs/{id}/sites 200; secretaría GET 403

async def test_lifecycle(client, factory):
    # POST -> pending, is_primary False. PATCH active -> active, is_primary True, activated_at puesto.
    # segundo dominio activo -> is_primary False. PATCH is_primary en el segundo -> el primero deja de serlo.
    # PATCH disabled en el principal -> el otro pasa a principal. DELETE del último -> lista vacía.
    # PATCH is_primary sobre un pending -> 409 club_site_not_active. Auditoría de cada paso.

async def test_one_host_one_club(client, factory):
    # mismo host en otro club (con otra caja) -> 409 club_site_host_taken; sexto dominio -> 409 club_site_limit

async def test_exactly_one_primary(client, factory):
    # tras cada operación del ciclo: SELECT count(*) FILTER (WHERE is_primary) = 1 si hay algún activo, 0 si no

async def test_active_hosts_cache(client, factory):
    # active_hosts incluye el dominio al activarlo y lo pierde al desactivarlo (forget_hosts)
```

- [ ] **Step 2:** `pytest tests/test_club_sites.py -q` → FAIL.
- [ ] **Step 3:** Implementar servicio, esquemas, rutas y el ajuste de configuración (documentar `PLATFORM_DOMAINS` en `.env.example`).
- [ ] **Step 4:** `pytest tests/test_club_sites.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(sitios): dominios del club (alta, activación, principal)`.

### Task 5: Resolución pública y sitio de la petición

**Files:**
- Create: `backend/app/services/site_context.py`
- Modify: `backend/app/rate_limit.py`, `backend/app/schemas/club_site.py`, `backend/app/routers/sites.py`, `docs/RATE_LIMITS.md` (una fila)
- Test: `backend/tests/test_site_resolve.py`

**Interfaces:**
- Consumes: `club_sites.clean_host`, `club_sites.primary_site`; `club_brand.public_name`, `public_short_name`; `ministry_service.refs_for`; `KeyedLimit`.
- Produces:
  - `rate_limit.proxy_authenticated(request: Request) -> bool` (la comprobación del secreto, extraída de `trusted_forwarded_ip`, que pasa a llamarla; mismo aviso de log una sola vez).
  - `site_context.SITE_HOST_HEADER = "x-site-host"`; `site_context.trusted_site_host(request) -> str | None` (el dominio normalizado, o `None` sin secreto válido o con un valor que `clean_host` rechaza — nunca lanza).
  - `@dataclass(frozen=True) class ResolvedSite: club: Organization; brand: ClubBrand; site: ClubSite | None; canonical_host: str`.
  - `async site_context.resolve_host(db, host: str) -> ResolvedSite | None` (activo + publicado + club con `status` vivo), `async site_context.resolve_slug(db, slug: str) -> ResolvedSite | None` (sin mirar `published` ni dominios), `async site_context.request_site(request, db) -> ResolvedSite | None` (`trusted_site_host` + `resolve_host`).
  - `site_context.as_site_out(resolved, *, requested_host, ministry, preview) -> ClubSiteOut` y `site_context.version_of(out) -> str` (sha256 del JSON canónico de la respuesta sin `version`, 16 hex).
  - Esquema `ClubSiteOut` con la forma exacta del contrato.
  - Ruta `GET /api/v1/sites/resolve`.

Reglas:
- Exactamente uno de `host` o `slug`; ninguno o los dos: 422. `host` que `clean_host` rechaza: 404 `site_not_found` (no 422: quien pregunta por un dominio raro recibe lo mismo que por uno desconocido).
- `slug` sin `X-Proxy-Auth` válido: 404 `site_not_found`.
- Límite: quien **no** viene autenticado como la app, 30 por minuto por dirección (`SITE_RESOLVE_LIMIT = KeyedLimit("site-resolve", "30/minute")`, con `client_ip(request)`); la app, sin límite.
- Un club con `status` fuera de `club_logo.LIVE_STATUSES` no resuelve.

- [ ] **Step 1: Pruebas que fallan** — `tests/test_site_resolve.py` (el secreto se pone con `monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", "s" * 40)`):

```python
async def test_active_and_published_resolves(client, factory):
    # 200; el cuerpo tiene EXACTAMENTE las claves del contrato (assert set(body) == {...}; set(body["brand"]) == {...})
    # brand.name = display_name o el nombre del club; short_name recortado a 12; host = el principal;
    # requested_host = el pedido; is_canonical False al pedir el secundario; preview False
    # cabeceras: ETag presente, Cache-Control "public, max-age=60"

async def test_never_leaks_club_data(client, factory):
    # el club tiene address, latitude, maps_url, city: ninguna de esas claves ni sus valores aparece en response.text

@pytest.mark.parametrize("case", ["unknown_host", "pending_site", "disabled_site", "unpublished_brand",
                                  "no_brand", "inactive_club", "garbage_host"])
async def test_everything_else_is_404(client, factory, case):
    # 404 {"detail": "site_not_found"} y Cache-Control "public, max-age=15"

async def test_host_is_normalized(client, factory):
    # ?host=WWW.Example-Club.ORG. resuelve igual que en minúsculas

async def test_etag(client, factory):
    # If-None-Match con el ETag -> 304 sin cuerpo; tras un PATCH de la marca el ETag cambia y vuelve 200

async def test_slug_needs_the_app(client, factory, monkeypatch):
    # ?slug= sin cabecera -> 404; con X-Proxy-Auth equivocado -> 404; con el correcto -> 200, preview True,
    # incluso con la marca sin publicar y sin dominios (host "" y requested_host "", is_canonical True, brand.color puede ser None)

async def test_trusted_site_host(monkeypatch):
    # sin secreto configurado -> None; cabecera sin X-Proxy-Auth -> None; secreto equivocado -> None;
    # correcto -> dominio normalizado; correcto con "no es un dominio" -> None (sin excepción)

async def test_limit_only_for_strangers(client, factory, monkeypatch):
    # con el limitador activado: la llamada 31 sin secreto -> 429; con secreto, 40 llamadas -> todas 200
```

- [ ] **Step 2:** `pytest tests/test_site_resolve.py -q` → FAIL.
- [ ] **Step 3:** Implementar. En `as_site_out`, `brand.logo_url` sale de `club.logo_url`.
- [ ] **Step 4:** `pytest tests/test_site_resolve.py tests/test_rate_limit.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(sitios): resolución pública de un dominio a su club y X-Site-Host de confianza`.

### Task 6: Plantilla de correo con marca

**Files:**
- Modify: `backend/app/services/email.py`
- Test: `backend/tests/test_email_brand.py`; `backend/tests/test_email_templates.py` no se toca y debe seguir pasando

**Interfaces:**
- Produces (todo en `app/services/email.py`):
  - `@dataclass(frozen=True) class EmailBrand: name: str; origin: str; logo_url: str | None = None; color: str | None = None` — `origin` es `https://<dominio canónico>` sin barra final.
  - `base_template(..., brand: EmailBrand | None = None)` y `_render(..., brand: EmailBrand | None = None)`.
  - Parámetro final `brand: EmailBrand | None = None` (solo por nombre) en `verification_email_html`, `password_reset_email_html`, `welcome_email_html`, `club_invitation_email_html`, `consent_request_email_html`.
  - `_from_header(from_name: str | None = None) -> str` y `send_email(to, subject, html, *, from_name: str | None = None) -> bool`.
  - `subject_for(text: str, brand: EmailBrand | None) -> str`.

Con `brand`:
- Cabecera: el logo del club (`logo_url`) enlazado a `brand.origin`, `alt` = `brand.name`; sin logo, un cuadro de 48 px del color de la marca (o `CARD` si no hay color) con la inicial del nombre.
- `_brand_bar` (las cuatro franjas de la plataforma) no se pinta; en su lugar una franja del color de la marca, solo si hay color.
- Pie: `brand.name` en lugar de `FOOTER_TAGLINE`; el enlace final apunta a `brand.origin` y muestra el dominio (sin `https://`).
- En esos cinco correos no aparece `Adventist.Club`, `adventist.club`, `conquistadores.app` ni `admin.adventist.club` en ningún texto, título, `preheader`, `reason` ni dirección: donde hoy dice «Adventist.Club» va `brand.name`; donde dice `MEMBER_PRODUCT`, el dominio del club. La única excepción es la dirección de las imágenes (el almacén de medios).
- El botón de la bienvenida lleva a `f"{brand.origin}/auth/login"` también para roles de administración (en el sitio de un club no hay `/admin`).
- `subject_for("Verifica tu cuenta - Adventist.Club", brand)` → `"Verifica tu cuenta - <brand.name>"`: sustituye la última aparición de `Adventist.Club` (y un emoji final se conserva).
- `_from_header(from_name)`: con nombre, `email.utils.formataddr((nombre_limpio, direccion))`, donde `direccion` es la de `settings.EMAIL_FROM` (`email.utils.parseaddr`) y `nombre_limpio` es el nombre sin `\r`, `\n` ni caracteres de control, recortado a 80. Sin nombre, lo de hoy.

- [ ] **Step 1: Pruebas que fallan** — `tests/test_email_brand.py` (sin base de datos):

```python
BRAND = mail.EmailBrand(name="Club Mahanaim", origin="https://clubmahanaim.org",
                        logo_url="https://media.test/clubs/x/logo-abc.webp", color="#1D4ED8")
FACTORIES = [  # (id, fábrica con brand=BRAND, enlace esperado o None)
    ("verification", lambda b: mail.verification_email_html("Ana", "482913", LINK, brand=b), LINK),
    ("password_reset", ...), ("welcome_member", ...("STUDENT")), ("welcome_staff", ...("ADMIN_ASSOCIATION")),
    ("club_invitation", ...), ("consent_request", ...),
]

@pytest.mark.parametrize(...)
def test_branded_mail_never_names_the_platform(case):
    html = factory(BRAND)
    visible = re.sub(r'src="[^"]*"', "", html)
    for word in ("Adventist.Club", "adventist.club", "conquistadores.app"):
        assert word.lower() not in visible.lower()
    assert "Club Mahanaim" in html and BRAND.logo_url in html and "https://clubmahanaim.org" in html
    assert "None" not in html and "{" not in re.sub(r"<style>.*?</style>", "", html, flags=re.S)

@pytest.mark.parametrize(...)
def test_without_brand_nothing_changes(case):
    assert factory(None) == la misma fábrica llamada sin el parámetro

def test_brand_without_logo_or_colour():       # inicial "C", sin <img> de logo, sin franja
def test_hostile_brand_name_is_escaped():      # name='<script>"x"</script>' -> no aparece "<script>" en el HTML
def test_welcome_button_stays_on_the_club_site():   # staff con marca: href "https://clubmahanaim.org/auth/login"
def test_subject_for():
    # ("Verifica tu cuenta - Adventist.Club", BRAND) -> "Verifica tu cuenta - Club Mahanaim"
    # ("¡Bienvenido a Adventist.Club! 🎉", BRAND) -> "¡Bienvenido a Club Mahanaim! 🎉"; sin marca -> igual que entra
def test_from_header(monkeypatch):
    # EMAIL_FROM "Adventist.Club <hi@adventist.club>": _from_header("Club Mahanaim") == "Club Mahanaim <hi@adventist.club>"
    # _from_header('Mal"o\r\nBcc: x@y.z') no contiene "\r" ni "\n" y sigue terminando en "<hi@adventist.club>"
    # _from_header(None) == "Adventist.Club <hi@adventist.club>"
async def test_send_email_passes_the_from(monkeypatch):
    # con RESEND_API_KEY y resend.Emails.send sustituido: el "from" enviado es el del club cuando hay from_name
```

- [ ] **Step 2:** `pytest tests/test_email_brand.py -q` → FAIL (`unexpected keyword argument 'brand'`).
- [ ] **Step 3:** Implementar. Los textos de los cinco correos pasan a componerse con el nombre que toque (`brand.name` o `"Adventist.Club"`), de modo que sin marca el resultado sea idéntico.
- [ ] **Step 4:** `pytest tests/test_email_brand.py tests/test_email_templates.py -q` → PASS (el segundo sin cambios en el archivo).
- [ ] **Step 5:** Commit `feat(correos): plantilla con la marca del club`.

### Task 7: Correos del acceso por sitio

**Files:**
- Modify: `backend/app/services/site_context.py`, `backend/app/services/email.py` (los cinco `send_*`), `backend/app/routers/auth.py`, `backend/app/routers/clubs.py`, `backend/app/services/invitations.py`, `backend/app/services/notifications.py`, `backend/app/services/org_invitations.py`
- Test: `backend/tests/test_site_emails.py`

**Interfaces:**
- Consumes: `request_site`, `ResolvedSite`, `club_sites.primary_site`, `club_sites.active_hosts`, `EmailBrand`, `subject_for`.
- Produces:
  - `site_context.email_brand(resolved: ResolvedSite | None) -> EmailBrand | None` (`name` = `public_name`, `origin` = `https://<canonical_host>`, `logo_url` = `club.logo_url`, `color` = `brand.color`).
  - `async site_context.email_brand_for_request(request, db) -> EmailBrand | None` y `async site_context.email_brand_for_club(db, club_id) -> EmailBrand | None` (el club con principal activo y marca publicada; si no, `None`).
  - `send_verification_email(to, name, code, token, host=None, brand=None)`, `send_password_reset_email(to, name, code, token, host=None, brand=None)`, `send_welcome_email(to, name, role, brand=None)`, `send_club_invitation_email(to, club_name, role, link, inviter_name, brand=None)`, `send_consent_request_email(to, child_name, club_name, link, brand=None)`. Con `brand`: el enlace sale de `brand.origin`, el asunto de `subject_for` y `from_name = brand.name`.
  - `invitations.join_url(token: str, origin: str | None = None) -> str` y `invitations.whatsapp_url(club_name, token, origin=None)`; `notifications.consent_url(token: str, origin: str | None = None) -> str`. Sin `origin`, lo de hoy. Con `origin`, el texto de WhatsApp no nombra la plataforma: `f"Te invito a unirte al club {club_name}: {join_url(token, origin)}"`.

Cableado:
- `POST /auth/register`, `POST /auth/send-verification-email`, `POST /auth/forgot-password`, la verificación por código y `_verify_email_by_token` (bienvenida): calculan `brand = await site_context.email_brand_for_request(request, db)` **antes** de encolar la tarea y lo pasan. Las rutas que hoy no reciben `request: Request` lo añaden. `_process_forgot_password(email, host, brand)` recibe la marca ya resuelta (la tarea corre tras la respuesta, con su propia sesión). `brand` gana sobre `host`.
- Invitación al club (`routers/clubs.py`, las tres llamadas a `join_url`/`whatsapp_url` y el envío) y consentimiento del tutor (la función de `services/notifications.py` que encola `send_consent_request_email`): `brand = await site_context.email_brand_for_club(db, club.id)`; enlaces con `brand.origin` si hay marca.
- `org_invitations.clean_return_to` pasa a ser `async` y recibe `db`: acepta también un dominio de `await club_sites.active_hosts(db)`. Ajustar sus llamadas (son pocas: buscarlas con `grep -rn "clean_return_to"`).
- Un fallo al resolver la marca (excepción de base de datos en la búsqueda) no rompe el registro ni la recuperación: se registra y el correo sale con la marca de la plataforma.

- [ ] **Step 1: Pruebas que fallan** — `tests/test_site_emails.py`, capturando los envíos con `monkeypatch.setattr(email_service, "send_…", espía)` como `tests/test_auth.py` y `tests/test_invitations.py`. Preparación común: un club con marca publicada (`display_name="Mahanaim"`), dominio principal activo `mahanaim-<RUN>.example`, y el secreto compartido puesto:

```python
SITE = {"X-Site-Host": HOST, "X-Proxy-Auth": SECRET}

async def test_register_from_the_club_site(client, factory, sent):
    # POST /auth/register con SITE -> el espía recibe brand.name "Mahanaim" y brand.origin f"https://{HOST}"

async def test_forgot_password_from_the_club_site(client, factory, sent):
    # brand.origin del sitio; y con payload host="events" + SITE gana el sitio del club

async def test_resend_and_welcome(client, factory, sent):
    # /auth/send-verification-email con SITE -> brand; verificar por código con SITE -> bienvenida con brand
    # verificar por enlace con SITE -> bienvenida con brand

@pytest.mark.parametrize("headers", [
    {}, {"X-Site-Host": HOST}, {"X-Site-Host": HOST, "X-Proxy-Auth": "wrong" * 8},
    {"X-Site-Host": "no-such-club.example", "X-Proxy-Auth": SECRET},
    {"X-Site-Host": "%%%", "X-Proxy-Auth": SECRET},
])
async def test_untrusted_or_unknown_site_is_ignored(client, factory, sent, headers):
    # la respuesta es la de siempre (mismo código) y el espía recibe brand None

async def test_out_of_step_brand_falls_back(client, factory, sent):
    # con el dominio desactivado, o con la marca despublicada: brand None en registro y en invitación

async def test_invitation_and_consent_use_the_club_site(client, factory, sent):
    # invitación por correo creada SIN cabeceras de sitio (desde el panel compartido): link empieza por f"https://{HOST}/join?t="
    # InvitationCreated.url y .whatsapp_url usan el mismo origen y whatsapp_url no contiene "Adventist.Club"
    # consentimiento: link f"https://{HOST}/consent?t="
    # un club SIN sitio: enlaces con settings.frontend_url, como hoy

def test_send_wrappers_use_brand(monkeypatch):
    # send_verification_email(..., brand=BRAND) llama a send_email con asunto "Verifica tu cuenta - Mahanaim",
    # from_name "Mahanaim" y un HTML cuyo enlace empieza por BRAND.origin + "/verify-email?token="
    # igual para reset ("/reset-password?token=")

async def test_return_to_accepts_an_active_club_site(client, factory):
    # clean_return_to(f"https://{HOST}/dash") vale con el dominio activo y es 422 con el dominio desactivado
```

- [ ] **Step 2:** `pytest tests/test_site_emails.py -q` → FAIL.
- [ ] **Step 3:** Implementar el cableado.
- [ ] **Step 4:** `pytest tests/test_site_emails.py tests/test_auth.py tests/test_invitations.py tests/test_join_requests.py tests/test_org.py tests/test_event_onboarding.py tests/test_notifications.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(correos): verificación, recuperación, bienvenida, invitación y consentimiento por sitio de club`.

### Task 8: Cierre

**Files:**
- Modify: `docs/ESTADO.md` (sección nueva «Marca blanca por club — etapa 1, backend listo, sin desplegar»), `backend/README.md` (los endpoints nuevos), `docs/RATE_LIMITS.md` si no se hizo
- Test: la suite entera

- [ ] **Step 1:** `pytest -q` → PASS, con el mismo número de saltadas que la línea base de la Tarea 0 más las pruebas nuevas.
- [ ] **Step 2:** Arrancar el API contra la base de pruebas (`DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas JWT_SECRET=… .venv/bin/uvicorn app.main:app --port 8000`) y comprobar a mano: `/api/v1/health` 200; `/openapi.json` lista las rutas nuevas; `curl -i 'http://127.0.0.1:8000/api/v1/sites/resolve?host=nadie.example'` → 404 `site_not_found` con `Cache-Control: public, max-age=15`.
- [ ] **Step 3:** `docs/ESTADO.md`: qué hay, qué migración aplicar **antes** de desplegar (035), qué variable nueva existe (`PLATFORM_DOMAINS`, opcional) y qué necesita la app web (`PROXY_SHARED_SECRET` en los dos lados: sin él `X-Site-Host` no se cree y los correos salen con la marca de la plataforma).
- [ ] **Step 4:** Commit `docs(estado): marca blanca por club, etapa 1 del backend`.
- [ ] **Step 5:** Parar el API local. **No** borrar el contenedor `adventist-test-pg`: lo usa la comprobación de punta a punta del plan de la app web.

Después de esta tarea: revisión final de la rama (`superpowers:subagent-driven-development`, revisión de rama completa) y `superpowers:finishing-a-development-branch`. Abrir el PR, aplicar la 035 a Neon y desplegar en Render son decisiones del propietario.
