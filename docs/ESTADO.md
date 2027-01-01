# Estado de la plataforma — 19 sep 2026

Documento de traspaso. Todo lo marcado ✅ fue **probado de verdad** (no solo escrito).

## Arquitectura vigente

```
conquistadores.app  (Next.js · Vercel · repo michstudio-cloud/conquistadores.app)
        │  NEXT_PUBLIC_CERTIFICATES_API_URL
        ▼
api.adventist.club  (FastAPI · Render «adventist-club-api» · este repo, carpeta backend/)
        │  SQLAlchemy async + asyncpg
        ▼
Neon PostgreSQL     (proyecto patient-bonus-15067785 · branch production · db neondb)

media.adventist.club → Cloudflare R2 (parches, logos, recursos)
```

Supabase y MongoDB quedan **retirados**. El backend central es multi-ministerio
(ministries / applications / organizations); nada nuevo debe quedar atado a Conquistadores.

## ✅ Funcionando en producción

| Área | Estado |
|---|---|
| `api.adventist.club` | HTTPS, DB conectada, CORS para `conquistadores.app`, `www` y los alias `conquisapp-*-mich-studio.vercel.app` |
| Certificados | `POST /certificates/prototype-batch` (201), `GET /certificates/verify/{no}`, SHA-256, QR; imposición real (`/printing/layout`, `/printing/pdf`: márgenes por lado, gaps, bleed, marcas de corte, orientación auto) |
| Auth | registro, login (+TOTP), refresh, verificación de email, reset de contraseña. `JWT_SECRET` configurado en Render |
| Usuarios / tutelas / organizaciones | alcance jerárquico con `ltree`; escrituras de organizaciones exigen rol admin |
| Especialidades | flujo DRAFT → ZONE_REVIEW → ASSOCIATION_REVIEW → PUBLISHED, versiones, auditoría |
| Catálogo | **809 especialidades, 13 categorías, 809 parches reales** en R2, PDF de requisitos y `source_url` por especialidad |
| Medios | `POST /media/upload` → R2 (probado con 809 subidas, 0 fallos) |
| Datos migrados | los 5 usuarios de Mongo están en Neon con su hash bcrypt original |
| Tests | 230 (`backend/tests`), necesitan un Postgres local en `TEST_DATABASE_URL` |

Decisiones de modelo: las «specialties» del sistema viejo **son** `honors`; los `org_nodes` viven en
`organizations` (tipo en minúsculas, `path` ltree); ids nuevos = `uuid5(ObjectId)`; `email_verifications`
no se migró (tokens efímeros).

## ✅ Vercel y dominios — resuelto (19 sep, noche)

La causa del «Resource provisioning failed» era el store Supabase «Conquistadores» suspendido y conectado al
proyecto `conquis.app` con `deployments.required = true`. Tras desconectarlo, los deploys de `main` salen `success`
y `conquistadores.app` / `www` ya sirven la app Next.js. Verificado en producción: `/`, `/categories` (809 tarjetas con
su parche desde R2, 13 categorías), `/certificates/new`, `/certificates/print`, `/clubs`, `/profile`, `/settings`,
`/verify/CC-2052D1C6B5` («Certificado válido») y CORS desde `https://www.conquistadores.app`.

- [x] La variable de Vercel `NEXT_PUBLIC_CERTIFICATES_API_URL` ya vale `https://api.adventist.club` (20 sep); es igual al
      default del código, se puede eliminar cuando se quiera.
- [ ] Archivar o borrar el proyecto viejo de Vercel `conquistadores.app` (SPA Vite del repo `church-path`) y, en Render,
      el servicio suspendido `adventist-api`.
- [ ] `/panel` redirige (307) a un login que aún depende de Supabase: ver pendientes del frontend.

## Pendiente — seguridad y limpieza (corto)

- [ ] **Rotar la contraseña del rol `neondb_owner`** en Neon (pasó por una conversación de trabajo) y
      actualizar `DATABASE_URL` en Render.
- [ ] Probar login de un usuario migrado con su contraseña real; después **eliminar el cluster de Atlas**.
      Respaldo completo en `~/adventist-mongo-backup-2026-09-19.json` (contiene emails y hashes: no subir a git).
- [ ] Borrar `~/.adventist-migration.env` cuando ya no haga falta (URIs de Mongo/Neon y la clave del importador).
- [ ] Borrar la rama de Neon `predeploy-backend-port` (`br-icy-poetry-b4040kdt`), usada solo para la prueba previa al deploy.
- [ ] `importer@adventist.club` quedó `INACTIVE`; se puede eliminar.
- [ ] En Neon quedan datos de prueba: certificados `CC-2052D1C6B5` y `CC-364E97AD06` (este último creado desde el sitio real el 20 sep), («PRUEBA Smoke Test»), club «Club de Prueba (smoke test)»,
      organización `PROTOTYPE`. Decidir si se conservan.
- [ ] Render: confirmar `ENVIRONMENT=production`, `FRONTEND_URL=https://conquistadores.app`, `RESEND_API_KEY`, `SENTRY_DSN`
      (sin ellos el servicio arranca igual, pero no envía correos ni reporta errores).
- [ ] Licencia de los parches: se tomaron de guiasmayores.com por decisión del responsable del proyecto; el sitio
      permite rastreo y no publica licencia. Conservar `source_url` y, si procede, pedir autorización formal.

## Idiomas y plantillas (21 sep)

Visión de producto del responsable: `docs/VISION_ECOSISTEMA.md` (+ `VISION_ANEXO_MVP.md`). Decisión y contrato en `docs/I18N_Y_PLANTILLAS.md`: next-intl + ICU en la UI, tablas de traducción para el catálogo,
plantillas de certificado en **SVG** renderizadas en el servidor con resvg (ejemplo en `templates/certificates/especialidad-basica/`).
Árbol de organizaciones cargado con el directorio mundial del Yearbook (992 entidades); emisor = `ISSUER_ORGANIZATION_CODE=NTAM`
(Asociación Norte de Tamaulipas), verificado en producción.

- [x] Motor de plantillas (21 sep): `POST /certificates/render` y `GET /certificates/templates` en producción; plantilla `ntam-maestria` con el diseño oficial de NTAM.
- [x] Fuentes Noto (OFL) en `fonts/` (21 sep): PNG/PDF en producción, con emblema oficial por defecto (`templates/assets/emblems/`), parche desde R2, QR, textos y firmas traducidos; verificado en español e inglés. Para árabe, hebreo y CJK faltan sus familias Noto.
- [x] Frontend: el asistente usa `render` (plantillas, tamaños, idioma, PDF; canvas sólo si la API cae) — 21 sep.
- [x] Alta de clubes con aprobación del coordinador de la Asociación (21 sep): migración 003 aplicada, 125 tests, búsqueda de asociaciones sin acentos.
- [x] `honor_translations` + `honor_category_translations` (migración 005, 21 sep): nombres oficiales desde la wiki de
      Conquistadores (en 506 · pt-BR 445 · fr 105 · uk 83 · de 12), `?locale=` en `/honors`, `/honors/categories` y
      `/honors/{id}`. Idioma siempre explícito (no `Accept-Language`). Detalle, atribución CC BY-SA y lista para enlazar
      a mano: `docs/ESPECIALIDADES_WIKI.md`. 131 tests.
- [x] Clubes por ubicación (migración 004): `GET /org-nodes/clubs/nearby`, `PUT /org-nodes/clubs/{id}/location`.
- [x] Requisitos oficiales por idioma (22 sep): migración 006, `catalog_tools/crawl_wiki_requirements.py` (1 página/10 s,
      HTML crudo en `~/adventist-wiki`, fuera del repo), `parse_wiki_requirements.py` e `import_wiki_requirements.py`.
      En Neon: **457 especialidades en español (4 060 requisitos) y 506 en inglés (4 571)**, todos con `source`,
      `source_url` y `license` CC BY-SA 3.0. 30 títulos sin página en español y 19 con traducción parcial (se omiten
      hasta que la wiki las complete; volver a ejecutar el rastreo + importador es idempotente). Nunca sustituye una
      lista escrita por un instructor. `is_theoretical` queda en su valor por defecto: decidirlo es tarea de revisión.
- [ ] `users.locale`.
- [ ] next-intl en el frontend (`/es`, `/en`), selector de idioma, Noto Sans, RTL.

## Bloque A — Portafolio (22 sep) — backend listo, sin desplegar

Spec: `docs/superpowers/specs/2026-09-22-portafolio-design.md`. Inscripción en una especialidad, progreso por requisito,
evidencias privadas, dictamen del club, «listo para certificar» automático y certificado ligado a la cuenta.

- Migración `007_portfolio.sql` (aditiva, idempotente): `honor_enrollments`, `requirement_progress`, `evidences` y columnas
  opcionales en `certificates` (`user_id`, `enrollment_id`, `issued_by_id`, `issued_role`; fuera del hash, los certificados
  ya emitidos siguen verificando).
- API `/api/v1/portfolio/*` (todo con sesión): `app/routers/portfolio.py` (fino) → `app/services/portfolio.py` (reglas y
  transiciones) → permisos `can_review` / `can_issue` / `can_view_portfolio` en `app/rbac.py`. La jurisdicción es el club
  **actual** del miembro; nadie dictamina ni certifica lo suyo. Auditoría: `ENROLL`, `ENROLLMENT_WITHDRAW`,
  `REQUIREMENT_SUBMIT`, `REQUIREMENT_REVIEW`, `EVIDENCE_ADD`, `EVIDENCE_REMOVE`, `CERTIFICATE_ISSUE`.
- La emisión vive en `app/services/certificates.py::issue_certificate`; la usan `prototype-batch` (mismo contrato) y el portafolio.
- Evidencias: bucket R2 **privado** (`app/services/private_storage.py`), subida directa con URL firmada PUT de 10 min que fija
  tipo y tamaño, lectura con URL firmada GET de 5 min. Variable nueva en Render: **`R2_PRIVATE_BUCKET_NAME`** (mismas
  credenciales R2; sin ella los endpoints de evidencia responden 503 y lo demás funciona). CORS del bucket: `PUT, GET, HEAD`
  desde `https://conquistadores.app`, `https://www.conquistadores.app` y `http://localhost:3100`, cabecera `content-type`.
- `migrations/purge_removed_evidence.py [--days 30] [--commit]`: borra del bucket lo `REMOVED` / `PENDING_UPLOAD` viejo y lo
  marca con `evidences.purged_at`. Simulacro por defecto.
- Tests: 159 (`tests/test_portfolio.py`, `tests/test_private_storage.py`). El Postgres local necesita antes
  `backend/db/base/010_certificates_base.sql` (las tablas de certificados son anteriores a las migraciones numeradas; **sólo
  para bases de prueba**) y después `007`. Con eso también corre por fin una prueba real de `prototype-batch`.
- **Orden de despliegue**: 1) `007_portfolio.sql` en Neon; 2) bucket privado + CORS + `R2_PRIVATE_BUCKET_NAME` en Render;
  3) backend; 4) frontend. Nada destructivo.
- Un `INSTRUCTOR` sólo dictamina si su cuenta está `VERIFIED` y activa; un director, si su club está aprobado
  (`rbac.club_staff_in_good_standing`). `VERIFIED` hoy sólo significa correo confirmado o visto bueno de un administrador:
  la protección real es que `POST /auth/register` ya no acepta `organization_id`.
- [ ] Ver el portafolio y abrir evidencias sigue la jerarquía de `can_view_user`: un instructor del club aún sin verificar
      no dictamina, pero sí ve a los miembros de su club. Decidir en el bloque E si la lectura también exige verificación.

## Bloque E — Membresía de club (22 sep) — E1–E9 en backend, sin desplegar

Spec: `docs/superpowers/specs/2026-09-22-membresia-de-club-design.md` (ver «Desviaciones» al final).
Pertenecer a un club deja de ser un campo suelto: `club_memberships` es el libro (quién entró, cómo, quién lo
aprobó, cuándo salió) y `users.organization_id` sigue siendo la verdad del RBAC, pero ahora los escribe **un
solo servicio**, `app/services/memberships.py`. Ningún router toca esas dos columnas por su cuenta,
`PATCH /users/{id}` incluido.

- **E1 — 2FA obligatorio para `MASTER_GC`** (`008_mfa_recovery.sql`). Política en `services/mfa.policy_error`,
  aplicada en `deps.get_current_user`; `get_authenticated_user` es la autenticación a secas. Tokens de
  `POST /auth/mfa/verify` llevan el *claim* `mfa` y `refresh` lo hereda. 10 códigos de recuperación
  (`XXXXX-XXXXX`, sólo hash SHA-256, mostrados una vez), `POST /auth/mfa/recovery-codes` para regenerarlos y
  `POST /users/{id}/mfa-reset` sólo por otro MASTER y nunca sobre sí mismo. Último recurso con un solo MASTER:
  `migrations/reset_mfa.py --email … --commit`.
- **E2 — Núcleo de membresía** (`008b_club_membership.sql`). Roles nuevos `CLUB_SECRETARY` y `COUNSELOR`,
  `club_memberships` con relleno no destructivo desde los `organization_id` de hoy, `GET/DELETE /memberships/me`,
  nómina, cambio de rol, baja con motivo y `PATCH /clubs/{id}/profile`. El traslado es cerrar una membresía y
  activar otra en la misma transacción. `portfolio.on_club_changed` mueve las inscripciones `IN_PROGRESS` /
  `READY` al club nuevo y congela `CERTIFIED`.
- **E3 — Invitaciones y consentimiento** (`008c_club_invitations.sql`). Enlace de un uso (activa a un adulto) y
  multiuso (sólo `STUDENT`, siempre con confirmación del director); los roles de personal son nominales.
  `/join` y `/consent` con un solo 404 para cualquier enlace inservible. Un menor no queda activo sin la
  autorización de un adulto **para ese club**. `POST /auth/register` acepta `invitation_token`.
- **E4 — Solicitudes desde `/clubs` y traslados** (sin migración). Solicitar, aprobar, rechazar, «aprobar todas»
  y cerrar la puerta (`accepts_requests`). Un menor que solicita no es visible para el club hasta que su tutor
  autoriza.
- **E5 — Unidades** (`008d_club_units.sql`). `club_units` es una tabla **ligera**, no un nodo del árbol: si el
  miembro colgara de su unidad, `users.organization_id` dejaría de ser el club y se rompería `can_review` del
  bloque A. Cupo **duro** (con `SELECT … FOR UPDATE`) y tramo de edad como **aviso** (`age_warning`), porque los
  cumpleaños mueven a la gente de tramo a mitad de año. `GET/POST /clubs/{id}/units`, `PATCH`, `DELETE`
  (archiva, nunca borra), `PUT …/units/{id}/counselor` (sólo dirección) y `PUT …/members/{id}/unit`. El
  consejero ve en la nómina **sólo a los miembros de sus unidades**. Una invitación puede traer `unit_id`.
- **E6 — Zona e iglesia** (`008e_club_placement.sql`, sólo índices). Decisión D3 del responsable: **las zonas
  las administra la asociación**. El director declara su iglesia (`church_id | church_name`, exactamente uno) y
  nunca la zona; la asociación acepta o corrige y **asigna la zona** al aprobar. Un club no pasa a `active` sin
  iglesia y zona. Mover un nodo reescribe el `path` suyo y el de sus descendientes en una sentencia y **no
  cambia ningún id**. Nuevos: `GET /org-nodes/unplaced-clubs`, `PUT …/clubs/{id}/placement-proposal`,
  `POST …/clubs/{id}/place`, `POST …/churches/{id}/place`, `search?within=`. `can_decide_club` y
  `org_in_review_scope` comparten ya una implementación.
- **E7 — Carta de la iglesia para los cargos del club** (`008f_leader_verification.sql`). **Una sola tabla de
  cartas en la plataforma**: se reutiliza `church_letters` del bloque B ampliando `role_requested`; no existe
  `leader_verifications`. La migración añade **una columna**, `users.leader_verified_until`.
  `rbac.may_handle_minors` es la única puerta y entra en `can_review`, `can_issue`, `can_view_portfolio`,
  `can_view_user`, la nómina y el nombramiento de consejeros. Vigencia 12 meses (24 como tope), renovación
  desde 60 días antes, gracia de 60 días para el director (D4).
- **E8 — Secretaría de club** (sin migración). `CLUB_SECRETARY` pasa a ser invitable, siempre con enlace
  **nominal y de un solo uso**. Gestiona nómina recortada, invitaciones y solicitudes de `STUDENT`, unidades y
  datos de control; nunca dictamina, certifica, ve portafolios, cartas, `guardian_email` ni `GET /users`, y no
  nombra consejeros.
- **E9 — Correos de avance del portafolio** (`008g_notify_progress.sql`). Requisito **incompleto** con
  observación, inscripción **lista** para certificar y **certificado emitido**; un `COMPLETE` suelto no envía
  nada. Tope de uno por inscripción cada 12 h en `notification_log`; los tutores sólo reciben el de
  certificado. Se apagan con `users.notify_progress` desde `PATCH /users/{yo}`.

**Variables nuevas en Render**

| Variable | Por defecto | Qué hace |
|---|---|---|
| `MASTER_MFA_ENFORCED` | `false` | Con `false` no se exige nada. Con `true`, un `MASTER_GC` sin MFA sólo puede darse de alta (403 en el resto) y un token sin el *claim* recibe 401 |
| `LEADER_VERIFICATION_ENFORCED_FROM` | *(sin valor)* | Fecha ISO desde la que se exige la carta de la iglesia (E7). **Sin valor, `may_handle_minors` es siempre cierto y producción se comporta como hoy.** Un valor ilegible se ignora: el interruptor nunca se enciende por accidente. Encenderlo sólo cuando cada asociación activa tenga al menos un validador; desde ese día corre también la gracia de 60 días del director |

**Orden de despliegue** (cada incremento se despliega solo; migración en Neon **antes** del backend):

1. `008_mfa_recovery.sql` → backend. **Antes de encender `MASTER_MFA_ENFORCED`**: listar las cuentas MASTER sin
   segundo factor (`python backend/migrations/reset_mfa.py --list`) y darlas de alta. Sólo entonces poner la
   variable en `true`, para que nadie pueda inscribir un segundo factor con sólo la contraseña.
2. `008b_club_membership.sql` → backend. Después, **revisar a mano las membresías `BACKFILL`**: antes de cerrar
   `POST /auth/register` un `INSTRUCTOR` podía apuntarse solo a cualquier club; quien lo hiciera se da de baja
   desde la nómina.
3. `008c_club_invitations.sql` → backend.
4. E4 no lleva migración.
5. `008d_club_units.sql` → backend.
6. **Antes** de `008e_club_placement.sql`, comprobar que no hay zonas ni iglesias duplicadas bajo un mismo padre
   (la consulta está en la cabecera del archivo; hoy no hay zonas cargadas). Luego migración → backend → cargar
   zonas e iglesias de NTAM (`python backend/migrations/import_zones_churches.py zonas.csv --association NTAM`,
   simulacro por defecto) y **ubicar los clubes existentes** desde `GET /org-nodes/unplaced-clubs`. Los clubes
   sin ubicar siguen funcionando igual mientras tanto.
7. `008f_leader_verification.sql` → backend. Requiere `R2_PRIVATE_BUCKET_NAME` (el mismo bucket privado de A).
   Fijar `LEADER_VERIFICATION_ENFORCED_FROM` **sólo** cuando haya al menos un validador por asociación activa.
   Opcional después: Cron Job diario con `python backend/migrations/notify_expiring_letters.py --commit`
   (aviso 30 días antes) y `purge_leader_letters.py --commit` (borra del bucket, nunca filas).
8. E8 no lleva migración.
9. `008g_notify_progress.sql` → backend. Tiene sentido con `007_portfolio.sql` ya aplicado.

`007_portfolio.sql` (bloque A) aún no está en Neon: aplícalo antes o después, da igual. `on_club_changed`
comprueba una vez si la tabla existe y no hace nada si falta, así que E2 puede desplegarse sin A.

Nada es destructivo; cada paso se deshace desactivando código, no datos.

- [ ] Frontend de E5–E9 (spec §9): `/panel/club` con Unidades, `OrgPicker` de zona e iglesia, «Clubes por
      ubicar», «Cartas por validar», tarjeta de verificación de liderazgo y la preferencia `notify_progress`.
- [ ] Cambios de contrato que el frontend debe acompañar: `ClubSignup` exige iglesia (`church_id | church_name`;
      `church` sigue aceptándose un ciclo), `POST /org-nodes/{id}/approve` admite cuerpo con la ubicación, y las
      respuestas de clubes añaden `zone` y `church`.

## Marca blanca por club — etapa 1, backend en producción

Spec: `docs/superpowers/specs/2026-12-17-marca-blanca-club-design.md`. Cada club puede tener su propia marca y sus
propios dominios. La 035 **está aplicada en producción** y el código se fusionó en `main` (PR 19, 2026-12-22) y está
desplegado. Sin una marca creada, todo sigue como hasta hoy.

**Qué hay**

- Migración `035_club_sites.sql` (aditiva, idempotente): dos tablas nuevas, `club_brands` (una fila por club) y
  `club_sites` (sus dominios). No toca otras tablas.
- Marca del club: `GET/PATCH /clubs/{id}/brand` (nombre, nombre corto, colores, fuente, aspecto, lema, correo de
  contacto, `slug`, publicada o no) y `POST/DELETE /media/clubs/{id}/brand/{kind}` para las imágenes `icon`,
  `wordmark`, `cover` y `share` (WebP, PNG o JPEG, al almacén público). La cambia quien puede cambiar el logo del
  club; los miembros activos pueden leerla. Publicar exige color principal. `slug` y `published` quedan reservados a la
  plataforma y la estructura (ver «Dos espacios por club»).
- Esas imágenes se vuelven a escribir antes de guardarlas, sin metadatos: una foto de los niños del club no publica
  dónde ni cuándo se tomó (EXIF, GPS). Una imagen animada se rechaza. El límite de peso se comprueba al subir y otra
  vez sobre lo que se guarda (JPEG y WebP a calidad 90), así que una foto muy comprimida y cerca del límite puede
  dar 413. El logo del club no pasa por esto.
- Dominios: `GET /clubs/{id}/sites` (quien puede cambiar el logo); alta, activación, principal y borrado **sólo
  `MASTER_GC`**. Un dominio nace `pending`; hasta 5 por club (los espacios `admin` y `dash` no cuentan, ver «Dos
  espacios por club»). El API sólo lo registra: conectar el dominio a la web (DNS, Vercel) es un paso aparte que este
  código no hace.
- `GET /sites/resolve?host=` (público, sin sesión): devuelve la marca y lo que pide el registro del sitio (los
  ministerios del club y si recibe solicitudes, ver «Entrada al club»), y nada más del club; sólo si el dominio está
  `active`, la marca publicada y el club activo o pendiente. `?slug=` es una vista previa que sólo se le responde al
  servidor de la web.
- Cabecera `X-Site-Host` (junto con `X-Proxy-Auth`): dice desde qué dominio de club llega la petición; de ella
  depende la marca de los correos de cuenta (tabla de abajo). La dirección que envía el correo es siempre la de la
  plataforma; con marca sólo cambia el nombre visible.
- Cada cambio de marca o de dominio queda en la auditoría.

**Qué correos llevan al dominio del club y cuáles a la plataforma**

El dominio de un club lo controla el club (o quien lo compre si caduca), y puede leer lo que llegue a él. Por eso sólo
recibe enlaces secretos de su propia gente y de sus propias cosas.

| Correo | Va con la marca y el dominio del club | En cualquier otro caso |
|---|---|---|
| Verificación y bienvenida | Si se pidió desde el sitio del club | Plataforma |
| Recuperación de contraseña | Si se pidió desde el sitio del club **y** la cuenta es miembro activo de ese club **y** ninguno de sus roles (el principal o los añadidos) es de administración: ni `MASTER_GC`, ni división, unión o asociación, ni coordinación de zona | Plataforma. La respuesta de la petición es la misma siempre: no revela si la cuenta existe ni de quién es |
| Invitación a un club | Si ese club tiene la marca publicada y un dominio principal activo, se cree desde donde se cree | Plataforma |
| Invitación de organización (`return_to`) | Sólo el enlace, y sólo si la invitación es de ese mismo club y el dominio está activo, con `https` y sin puerto. Para otro club, una asociación o un evento: 422. Al reenviar una antigua cuyo dominio ya no vale, se envía sin `return_to` | Los sitios de la plataforma, como siempre |
| Consentimiento del tutor | Nunca: quien tiene ese enlace puede quedar como tutor de un menor, y el club es la otra parte | Siempre plataforma |

Un dominio de club no debe añadirse a `RETURN_TO_HOSTS` ni a `CORS_ORIGINS`: contaría como sitio de la plataforma y
las invitaciones de cualquier organización podrían llevar a él.

**Orden de despliegue**

1. `backend/migrations/035_club_sites.sql` en la base (Neon), **antes** de desplegar el código. Hecho.
2. Desplegar el backend. Hecho.
3. La web app, cuando tenga su parte.

**Variables**

| Variable | Dónde | Qué hace |
|---|---|---|
| `PLATFORM_DOMAINS` | API (opcional) | Dominios de la propia plataforma; por defecto `adventist.club,conquistadores.app,aventureros.app`. Un club puede recibir `<etiqueta>.<uno de ellos>`, y ninguno de ellos (ni lo que cuelgue) se puede registrar como dominio propio |
| `PROXY_SHARED_SECRET` | API **y** web app, mismo valor (≥ 32 caracteres) | Sin él (el mismo valor en los dos lados), `X-Site-Host` se ignora y los correos de verificación, recuperación de contraseña y bienvenida salen con la marca de la plataforma. La invitación a un club no depende de él (usa el dominio principal del club) y el consentimiento es siempre de la plataforma. La vista previa por `slug` tampoco responde |

**Decisiones pendientes del propietario**

- [ ] ¿Puede el enlace de consentimiento del tutor ir alguna vez al dominio del club? Hoy, nunca.
- [ ] Las sesiones no se invalidan al desactivar un dominio: los refresh tokens son JWT de 7 días (30 para cuentas que no son de administración cuando se publique la hoja completa)
      sin registro en el servidor. La spec (§13) lo prometía y ninguna tarea lo hizo. Hace falta antes del segundo club.

**Riesgo de fondo y operación**

Quien controla el DNS del dominio de un club puede suplantar ese sitio y capturar las contraseñas y las sesiones de
quien inicie sesión **allí**. Ninguna regla de los correos lo evita. Por eso:

- Desactivar un dominio el mismo día en que cambie de manos o deje de apuntar a la app.
- Activar un dominio y publicar la marca cambia al momento los enlaces de invitación de ese club a ese dominio:
  hacerlo sólo cuando la web ya responda en él.
- Las cuentas del personal de la plataforma no deben iniciar sesión en el sitio de un club (lo tiene que imponer la
  web app; el API no lo hace).
- Comprobar cada cierto tiempo que los dominios siguen apuntando a la app y vigilar cuándo caducan: etapa 2.

**Sin verificar y pendientes menores**

- No se ha enviado ningún correo real: no se sabe cómo muestra el proveedor (Resend) un nombre de club con acentos o
  emoji en el remitente (va en UTF-8, entre comillas).
- No se ha conectado ningún dominio real.
- [ ] Un director puede poner un nombre visible que imite a la plataforma; hay que rechazarlo antes de la etapa 2.
- [ ] Si se publica la marca a la vez que se borra su color, una de las dos peticiones responde 500 (los datos quedan
      bien).
- [ ] Faltan slugs reservados: `login`, `auth`, `soporte`, `support`, `help`, `status`.
- [ ] Antes del segundo club: una persona con un rol dado sobre una asociación o zona que NO es de administración
      (p. ej. instructor de una asociación) y que además es miembro activo del club recibe el enlace de recuperación
      en el dominio del club. La regla más estricta sería exigir que todo rol con ámbito sea de ese club.
- [ ] Un wordmark guardado «de lado» (con orientación en sus metadatos) se mide antes de enderezarlo: puede quedar
      guardado más alto de lo permitido, o rechazarse uno válido.
- [ ] Una invitación de organización creada antes de desactivar el dominio de un club sigue devolviendo ese
      `return_to` al abrirla o aceptarla (reenviarla lo corrige). La app web debe revalidarlo antes de redirigir.

**Antes de que los dominios sean autoservicio (etapa 2)**

- [ ] La etiqueta de un dominio de la plataforma debe ser igual al `slug` del club (hoy no se exige, porque sólo
      `MASTER_GC` registra dominios).
- [ ] Pasar de IDNA2003 a UTS-46, o rechazar el dominio cuando lo decodificado difiera de lo escrito (hoy
      `straße.de` queda registrado como `strasse.de` sin aviso).
- [ ] Admitir terminaciones internacionales (`.рф`, `.xn--p1ai`), que hoy se rechazan.

## Hoja completa de la reunión — backend desplegado

Spec: `docs/superpowers/specs/2026-12-22-hoja-reunion-design.md`. Plan y contrato con la app web:
`docs/superpowers/plans/2026-12-23-hoja-reunion-backend.md`. Rama `feat/hoja-reunion`, ya
fusionada: **la 036 y la 037 se aplicaron en la base de producción el 24 dic 2026 y la API que las necesita está
desplegada**.

**Qué hay**

- Migración `036_meeting_sheet.sql`: estado `LATE`; marcas, puntos y unidad del día en `club_attendance`; copia de la
  configuración y programa en `club_meetings`; tablas `club_sheet_settings` y `club_meeting_unit_plans`. Reescribe
  filas una sola vez (ver su cabecera). Migración `037_sessions_valid_after.sql`: columna
  `users.sessions_valid_after`.
- Configuración de la hoja por club (`GET/PUT /clubs/{id}/sheet-settings`): puntos sí o no, puntualidad y hasta 6
  marcas, con topes de 20 puntos por reunión y 50 por persona y semana. Se congela en cada reunión al primer guardado.
- Guardado nuevo `PUT …/meetings/{mid}/sheet`: fusiona por miembro contra lo que el cliente veía, devuelve conflictos y
  rechazos por entrada, y no borra a nadie por no venir. El `PUT …/attendance` anterior sigue, acepta `LATE` y ya no
  borra las filas que quien guarda no podía enviar.
- Los puntos de la hoja llegan al nivel personal, a la barra de buena conducta y a la puntuación del club; los puntos
  manuales positivos que la hoja ya da se rechazan (409 `category_on_sheet`) cuando el club ya usa la hoja.
- Detalle de la reunión con marcas, puntos, puntos por unidad y plan de cada unidad; programa de la reunión
  (`PATCH …/meetings/{mid}`), reuniones hasta 180 días adelante y plan por unidad.
- Sesión: 30 días para miembros y personal de club; administración sigue en 7.

**Orden de publicación (obligatorio, `main` se despliega solo)**

0. Antes de nada, cuándo: las dos migraciones se aplican en producción cuando ningún club está en reunión y a una hora
   en que la fecha UTC del servidor sea la fecha local de los clubes (en México, antes de las 18:00). Es condición del
   paso 2, no un paso posterior. Motivos: la 036 marca como «heredada» toda reunión con fecha anterior a
   `CURRENT_DATE`, y pasada la medianoche UTC marcaría la reunión preparada para hoy que todavía no tiene lista; y una
   lista que la app anterior guarde entre «036 aplicada» y «código nuevo desplegado» queda con la unidad vacía en sus
   filas (el relleno de `unit_id` es de una sola vez) y se verá sin unidad en el detalle.
1. Ensayo: aplicar `backend/migrations/036_meeting_sheet.sql` y `backend/migrations/037_sessions_valid_after.sql`
   primero sobre una copia de la base de producción (una rama de Neon) y anotar cuántas reuniones quedan «heredadas» y
   cuánto tarda.
2. Aplicar en producción la 036 y después la 037, **antes** de fusionar, con `SET lock_timeout = '5s'` en la sesión: la
   037 pide un bloqueo exclusivo breve sobre `users`, la tabla más consultada, y sin tope haría cola detrás de
   cualquier transacción larga. Si vence, se reintenta; las dos son idempotentes.
3. Fusionar y desplegar la API en cuanto termine el paso 2. Con el código nuevo sobre una base sin la 037 falla toda
   lectura de cuentas (la API autenticada entera); sin la 036 fallan las reuniones.
4. Desplegar la app web. Mientras tanto la app anterior sigue funcionando igual: sus listas no dan puntos de hoja
   (quedan sin copia de configuración y los reciben la primera vez que la hoja nueva las guarde, si la reunión no tiene
   más de 90 días), y los puntos manuales de puntualidad y uniforme siguen entrando hasta que el club guarde su primera
   hoja con puntos en la app nueva.
5. Nodos de evento: actualizarlos **después** de la nube, nunca antes (un nodo actualizado contra una nube sin
   actualizar recibe 422 al subir cuentas). Un nodo en campo que use la sincronización manual necesita la 037 (se la
   aplica su propia actualización); hasta entonces la exportación y la importación manuales se detienen con
   `SchemaMismatch`, sin pérdida de datos. La 037 añade `users.sessions_valid_after`, que la lista `USER_COLUMNS` de
   `nodo_egreso` ya incluye.
6. Comprobar en el servicio de producción que `REFRESH_TOKEN_EXPIRE_DAYS` no está definida o vale 7: es la duración de
   la sesión de las cuentas de administración.

**Vuelta atrás.** Si hay que volver al código anterior después de que la app nueva haya guardado filas con estado
«tarde», el código anterior falla al leer esas reuniones (su conteo no conoce `late`). La vuelta atrás de la 036 solo es
segura con el código anterior ya desplegado y sin filas `LATE` (o convirtiéndolas antes a `PRESENT`).

**Lo que se añadió sobre el diseño aprobado (decisiones tomadas al construir, para que el propietario las revise)**

- Restablecer la contraseña cierra las sesiones anteriores (migración 037, `users.sessions_valid_after`;
  `/auth/refresh` y la verificación del segundo factor rechazan lo anterior al restablecimiento). Motivo: la sesión
  pasó de 7 a 30 días y antes nada cerraba una sesión abierta salvo desactivar la cuenta.
  Además, cada sesión lleva una huella con clave de la contraseña con la que se abrió (`pwf`, nunca el hash) y se
  rechaza cuando la contraseña ya es otra: el corte por fecha tiene resolución de un segundo y por sí solo dejaría
  pasar una sesión abierta con la contraseña anterior en el mismo segundo del restablecimiento. Las sesiones
  anteriores a la huella las juzga solo el corte por fecha.
- `/auth/refresh` rechaza un token más viejo que lo permitido hoy para esa cuenta: una cuenta que pasa a
  administración no sigue renovando una sesión de más de 7 días.
- Los planes por unidad del detalle siguen el alcance de quien lee: un consejero recibe solo los de sus unidades, y
  quien no puede ver menores recibe los conteos sin ellos.
- El guardado anterior (`PUT …/attendance`), sobre una reunión que ya tiene la copia congelada, puntúa cada fila que
  escribe con las mismas reglas y el mismo tope semanal que el guardado nuevo.
- Añadir o quitar una marca no toca el registro de asistencia: el registro solo se crea o se borra cuando cambia
  «asistió». Así un cambio de marca no reabre un registro que alguien rechazó a mano.
- Un envío sin entradas (`entries: []`) no congela la reunión.
- El tope semanal de 50 es por persona en el club, no por membresía.
- `editable` no depende de la fecha de la reunión (la app guarda copias de los próximos días para pasar lista sin señal); una reunión posterior a mañana la rechaza entera el guardado.
- Los puntos manuales de puntualidad y uniforme solo se rechazan cuando el club ya guardó una hoja con puntos; hasta
  entonces entran como siempre y `covered_categories` es `[]`.
- Una reunión con más de 90 días no da puntos de hoja (la misma ventana que los puntos manuales): se congela con los
  puntos apagados y conserva sus marcas.
- La app anterior puede volver a guardar una lista que contiene a alguien que ya salió del club: si su estado es el
  mismo que hay guardado, esa fila se deja como está; cambiarlo se sigue rechazando.
- Congelar la hoja deja una fila de auditoría (`MEETING_SHEET_FREEZE`) con la configuración copiada y cuántas filas se
  recalcularon.

**Anotado y fuera de este sprint**

- [ ] Rechazar a mano el registro de horas de una reunión deja la hoja diciendo «presente».
- [ ] Se puede registrar asistencia suelta, sin reunión.
- [ ] El tope semanal de puntos manuales no cuenta los de la hoja.
- [ ] Una fila que quedó recortada por el tope semanal no recupera puntos si después se baja otra reunión de esa
      semana; hay que volver a cambiar la fila.
- [ ] Una persona con filas de dos membresías en la **misma** reunión no se topa entre esas dos filas.
- [ ] Las sentencias por fila del guardado corren con la reunión y la semana bloqueadas; con listas muy grandes
      conviene agruparlas.
- [ ] Los límites 24 / 10 / 10 de las marcas están escritos como literales en los esquemas y `MAX_MARK_POINTS` vive en
      el servicio.
- [ ] `update_settings` lee el «antes» sin bloqueo por club: dos guardados simultáneos de la configuración dejan el
      último, con un «antes» de auditoría que puede ser viejo.
- [ ] La caché de puntos personales se invalida antes del `commit` (patrón anterior a este trabajo).
- [ ] `club_program` acepta clases de otro ministerio o archivadas para el plan por unidad; el selector del panel limita
      la elección.
- [ ] Ventana residual del restablecimiento: un inicio de sesión (o una verificación de segundo factor) que cae entre
      el sello del restablecimiento y su `commit`, o en el mismo segundo, sobrevive. Cerrarla pide bloquear la fila o
      llevar una versión de contraseña en el token.
- [ ] Dos pruebas intermitentes ajenas a este trabajo:
      `tests/test_nodo_api.py::test_incremental_then_final_and_idempotent_reuploads` y
      `tests/test_event_history.py::test_coordination_sees_every_point_newest_first`.
- [ ] La migración 036 no tiene prueba automática de la marca «heredada» ni del relleno de `unit_id` (se comprobaron
      una vez a mano sobre filas reales, en una transacción revertida).
- [ ] `unit_points` y los conteos (`counts`) de la reunión incluyen las filas de miembros que quien lee no puede ver: en
      una unidad de un solo miembro, el total revela los puntos de ese menor.
- [ ] Un consejero que puede crear una reunión fija su programa inicial; solo el `PATCH` está reservado a dirección y
      secretaría.
- [ ] `recording_scope` se calcula dos veces por petición en las rutas nuevas de escritura.

## Entrada al club — en producción

Spec: `docs/superpowers/specs/2026-12-26-entrada-club-design.md` (los puntos C1–C9 son su «Contrato del API», el
acuerdo con la app web). Plan: `docs/superpowers/plans/2026-12-26-entrada-club-backend.md`. **La 038 se aplicó en la
base de producción el 28 dic 2026** (tras ensayarla en una copia temporal; el esquema quedó como en el ensayo y no
cambió ningún dato), **y la API y la app web con el registro nuevo se publicaron el mismo día**.

- Comprobado en la API pública tras el despliegue: `GET /sites/resolve` responde `ministries` y `accepts_requests`,
  quien lee sin sesión el nodo de un club no recibe la metadata interna ni la dirección, y un token no válido recibe 401.
- Sin comprobar en producción: un registro real con solicitud de ingreso, la verificación del correo y la aprobación
  (crearían cuentas reales); sólo se recorrieron en local.

Registrarse en el sitio de un club acaba, al verificar el correo, en una solicitud de ingreso a ese club con el
ministerio de la persona; la dirección lo ve y lo corrige.

**Qué hay**

- Migración `038_membership_ministry.sql` (aditiva, idempotente): columnas `ministry_id` y `requested_post` en
  `club_memberships` y tabla `signup_join_intents` (la intención de entrar, una por persona).
- C1. `GET /sites/resolve` añade `ministries` (todos los del club) y `accepts_requests` (falso si el club no está
  activo).
- C2. `POST /auth/register` acepta `join` (club, ministerio, en qué quiere servir y mensaje) y entonces exige
  `birth_date`: todo se valida antes de crear la cuenta, y cuenta e intención van en una sola transacción. Nadie recibe
  aviso todavía.
- C3. Verificar el correo, por código o por enlace, convierte la intención en solicitud con las reglas de siempre
  (consentimiento del tutor y aviso al club incluidos) y contesta qué pasó en `join`.
- C4. `POST /memberships/requests` acepta `ministry` y `post`, y los devuelve.
- C5. La cola de solicitudes del club enseña el ministerio y en qué quiere servir cada persona.
- C6. Al aprobar se puede corregir el ministerio (`ministry`).
- C7. El padrón y `GET /memberships/me` traen el ministerio; dirección, secretaría y la administración con alcance lo
  cambian con `PATCH /clubs/{id}/members/{membership_id}/ministry` (auditoría `MEMBERSHIP_MINISTRY`). Quién cambia el
  de quién lo decide ahora «Dirección por ministerio».
- C8. El ministerio activo de una persona toma por defecto el de su membresía.
- C9. Sin sesión, `GET /org-nodes`, `/type/{t}`, `/{id}` y `/{id}/children` contestan `metadata` como `{}` y, en los
  clubes, sin dirección, coordenadas, `place_id` ni `maps_url` (las claves siguen, en nulo). Una cuenta
  desactivada o a la que le falta el segundo factor cuenta como sin sesión; un token caducado o ilegible contesta 401.
  Con sesión no cambia nada.

`requested_post` es solo una pista para quien aprueba: no da cargo ni permiso.

**Orden de publicación (obligatorio, `main` se despliega solo)**

1. Aplicar en producción `backend/migrations/038_membership_ministry.sql`, después de la 036 y la 037 y **antes** de
   fusionar, a mano y en una transacción con `SET LOCAL lock_timeout = '5s'`: pide un bloqueo exclusivo breve sobre
   `club_memberships`. Si vence, se reintenta; es idempotente. Hecho.
2. Fusionar y desplegar la API. Con el código nuevo sobre una base sin la 038 falla toda lectura de membresías y la
   verificación del correo. Hecho.
3. Desplegar la app web. La app anterior sigue funcionando con la API nueva, y la nueva tolera la API anterior. Hecho.
4. Nodos de evento: actualizarlos **después** de la nube, y en cada nodo **la 038 antes que su código nuevo** (sin
   ella falla toda lectura de membresías, como en la nube). Solo la sincronización **manual** compara las columnas de
   `club_memberships` y se detiene con `SchemaMismatch`, sin pérdida de datos, hasta que el nodo tenga la 038. La vía
   del paquete sellado no avisa: descarta en silencio las columnas que el nodo no conoce, y las membresías llegan sin
   ministerio ni cargo pedido.

**Vuelta atrás.** Primero el código anterior; después, si hace falta, borrar la tabla `signup_join_intents` y las
columnas `requested_post` y `ministry_id` (las sentencias están en la cabecera de la 038). Borrarlas pierde lo que
guarden.

**Decisiones tomadas al construir, para que el propietario las revise**

- «Aprobar todas» deja en la cola a quien viene a servir (pidió un cargo): se decide una por una.
- La app anterior puede seguir pidiendo entrar sin la clave `ministry`: se toma el ministerio del club si solo tiene
  uno y, si tiene varios, la solicitud queda sin él. Mandar `ministry: null` en un club con varios, y el registro con
  `join`, sí lo exigen.
- Si al verificar no se puede crear la solicitud (el club dejó de recibir, tope de solicitudes, rechazo reciente, la
  persona ya es miembro), el correo queda verificado igual y la respuesta dice por qué. `already_member` vale también
  para quien ya es miembro de otro club: no se le traslada.
- Si el club quitó entre tanto el ministerio elegido, la solicitud se crea sin ministerio.
- La intención vale 30 días; las caducadas se borran cuando alguien más se registra pidiendo entrar.
- Registrarse con `join` exige la fecha de nacimiento (422 `birth_date_required`): sin ella, un menor que no lo dijera
  llegaría al club como adulto.
- Si la administración verifica la cuenta a mano (`POST /users/{id}/verify` o `PATCH /users/{id}`), la intención se
  convierte en solicitud igual que con el enlace del correo; si la rechaza, la intención se borra (puede llevar el
  correo de un tutor) y queda la auditoría `SIGNUP_JOIN_DISCARDED`.
- Cuando el tutor autoriza y la solicitud pasa a la cola del club, la dirección recibe el mismo aviso que por un
  adulto: un número y un enlace, nunca quién. Si el tutor se niega, el club no se entera.
- En las cuatro lecturas públicas de nodos, un token presentado que ya no vale contesta 401 en vez del nodo recortado:
  quien lo guardara después borraría el perfil del club, porque el `PATCH` del nodo reemplaza `metadata` entera.
- El `PATCH` del rol de un miembro contesta 404, como un id desconocido, si es un menor sin autorizar.

**Anotado al construir, sin corregir: queda para el propietario**

- [ ] Un menor puede poner su propio correo como el del tutor (registro, solicitud e invitación): nada comprueba que
      sea distinto del de la cuenta.
- [ ] Los rechazos generales del registro contestan antes de mirar `join` (403 o 400, no 422 `join_not_allowed`).
- [ ] `POST /memberships/requests` sigue tomando por adulta a una cuenta sin fecha de nacimiento. El registro del sitio
      del club la pide, pero una cuenta creada en otro sitio, o como «Padre, madre o tutor», no la tiene. Cerrarlo
      implica pedir la fecha a todas las cuentas que ya existen antes de cualquier solicitud.
- [ ] Con sesión, **cualquier** cuenta registrada, aunque no haya verificado su correo, sigue leyendo la `metadata` en
      crudo de todo club visible, que incluye `contact` (a falta de otro, el correo del director). C9 solo cubre a quien
      no tiene sesión «en esta vuelta».
- [ ] Aprobar, rechazar, dar de baja, unidad y cargos contestan 409 o 400, no 404, ante el id de un menor todavía
      oculto: revelan que existe, sin dar ningún dato.
- [ ] `POST /auth/verify-email-link` no tiene límite de peticiones, y ahora manda correo a terceros una vez por cada
      token válido.
- [ ] Una membresía conserva su ministerio aunque el club lo quite después.

**Queda fuera de este sprint:** la página pública del club, las invitaciones con ministerio, el alta de un menor por su
tutor sin correo, las unidades por ministerio y la columna de ministerio en el CSV.

## Dos espacios por club — en producción

Spec: `docs/superpowers/specs/2026-12-28-dos-espacios-club-design.md` (los puntos C1–C8 son su «Contrato del API», el
acuerdo con la app web). Plan: `docs/superpowers/plans/2026-12-28-dos-espacios-backend.md`. **En producción desde el
29 dic 2026:** la 039 aplicada, y después la API y la app web.

El dominio propio de un club puede repartirse en tres direcciones con una sola sesión: la puerta (`club.example`),
`admin.club.example` (personal y padres) y `dash.club.example` (miembros). Ojo al leer la app web: la superficie `dash`
sirve la app del miembro y la superficie `admin` sirve el panel del personal (las rutas `/dash/*` del código).

**Superficies**

- Cada dirección es una fila de `club_sites` con su `surface`: `door` (por omisión, y todas las que ya existían),
  `admin` o `dash`. No se deduce del nombre. **Se fija al crear la fila y no cambia nunca**: `PATCH /club-sites/{id}`
  no la admite; para cambiarla se borra la fila y se crea otra.
- Un espacio solo puede ser `custom`, con la forma `<una etiqueta>.<dominio principal activo>`; nunca es el principal y
  hay como mucho un `admin` y un `dash` activos por club. No cuentan para el límite de 5 dominios.
- Alta: `POST /clubs/{id}/sites` con `surface` (sólo `MASTER_GC`, como antes).

| Código | Cuándo |
|---|---|
| 422 `club_site_surface_invalid` | Superficie desconocida, `admin`/`dash` que no es `custom`, o intento de hacer principal un espacio |
| 422 `club_site_surface_host` | El host no cuelga con una sola etiqueta del principal, o el club no tiene principal activo (se comprueba al crear y al activar) |
| 409 `club_site_surface_taken` | Ya hay otro activo de esa superficie (se detecta al activar) |
| 409 `club_site_primary_in_use` | Cambiar, desactivar o borrar el principal con algún espacio activo: primero se desactivan ellos |
| 409 `club_site_domain_shared` | Activar un espacio cuando otro club tiene un dominio, en cualquier estado, bajo el principal de este; o crear o activar un dominio, de cualquier superficie, bajo el principal de otro club con algún espacio activo |

- `GET /sites/resolve` añade `surface`, `surfaces` (siempre con `door`, `admin` y `dash`; `admin` y `dash` van en
  `null` si no están activos) y `session_domain`:
  el dominio principal mientras haya algún espacio activo y el principal sea `custom`; si no, `null`. Sale del registro
  del club, nunca de la petición. Un espacio activo es canónico (`is_canonical: true`), y la vista previa por `slug` es
  siempre `door` sin espacios. Como la puerta, sólo resuelve con la marca publicada y el club activo o pendiente.
- `X-Site-Host` con un espacio activo cuenta como sitio de su club; los correos siguen llevando al dominio principal.

**Dar a un club sus dos espacios** (en este orden, con la web que los entiende ya publicada)

Antes hacen falta dos cosas: el dominio propio del club (`custom`) ya activo como principal, sin el cual no se puede
crear un espacio, y la marca publicada, sin la cual los espacios no resuelven.

1. Añadir `admin.club.example` y `dash.club.example` al proyecto web en el alojamiento (Vercel) y en el DNS del club.
2. Crear los dos sitios con su superficie: `POST /clubs/{id}/sites` con `{"host": "admin.club.example", "surface":
   "admin"}` y con `{"host": "dash.club.example", "surface": "dash"}`.
3. Activarlos: `PATCH /club-sites/{id}` con `{"status": "active"}`.

Para deshacerlo: desactivar los dos (`{"status": "disabled"}`). `session_domain` vuelve a `null` y la puerta lo sirve
todo como antes.

**Condición para dárselos a un club.** La sesión de las cuentas de ese club llega a **todos** los subdominios de su
dominio: el club no puede apuntar ninguno a un tercero (tienda, formularios, correo web ajeno…), porque ese tercero
recibiría las sesiones. Y desactivar los espacios no las retira al momento: las cookies ya entregadas con el dominio del
club siguen llegando a sus subdominios hasta que la puerta las reescriba, y según el diseño cada persona puede tener que
entrar una vez más. Tampoco puede haber otro club bajo ese dominio, y eso lo impide el API (409
`club_site_domain_shared`): no activa el espacio si otro club ya tiene ahí un dominio, ni deja a otro club crear o
activar uno mientras haya un espacio activo. Si dos clubes comparten el dominio de una iglesia, hay que dar a cada uno
el suyo antes de los espacios.

**Lecturas del tutor y marca**

- `GET /users/{user_id}/attendance?club_id=&days=` (`days` 90 por omisión, máximo 365): reuniones de ese club
  hasta hoy (las de hoy incluidas) en las que la persona estaba en la lista, con totales y `pct`. Un club sin listas
  suyas da una historia vacía.
- `GET /users/{user_id}/xp`: total, nivel, por origen y barra de conducta, sin la lista de premios.
- A las dos entra quien pasa `can_view_portfolio`, sin cambios: la propia persona; `MASTER_GC` y la administración cuyo
  ámbito la alcanza; el director y los instructores en regla de su club (no la secretaría ni los consejeros), que además
  son quienes revisan sus especialidades de modalidad club; y su tutor **aprobado** mientras cuente como menor. A
  cualquier otro, 404 `user_not_found`, igual que si la cuenta no existiera.
- La asistencia se autoriza además por club: la propia persona, `MASTER_GC` y su tutor aprobado (mientras cuente como
  menor) piden cualquier club; el personal del club, sólo el suyo; la administración de la jerarquía, sólo uno de su
  ámbito. Fuera de eso, el mismo 404.
- `GET /users/guardianships/my-children`: un vínculo sin aprobar, o sobre quien ya no es menor, trae sólo el vínculo
  (`child_name` y los demás datos del menor en `null`, salvo `guardian_allows_avatar`, que va en `false`, y
  `pending_consents`, en `[]`). En los aprobados, el club y el estado salen
  también de una membresía pendiente, y se añaden `unit`, `counselor` y `ministry`.
- `PATCH /clubs/{id}/brand`: el director cambia la marca, pero si envía `slug` o `published` (aunque sea el valor
  actual) recibe 403 `club_brand_field_forbidden` y no se cambia nada.

**Orden de publicación (obligatorio, `main` se despliega solo)**

1. Aplicar en producción `backend/migrations/039_club_site_surface.sql` (aditiva, idempotente; columna
   `club_sites.surface`), después de la 038 y **antes** de fusionar, a mano y en una transacción con
   `SET LOCAL lock_timeout = '5s'`. Con el código nuevo sobre una base sin la 039 falla toda lectura de dominios,
   `/sites/resolve` incluido. En cada nodo de evento, igual: la 039 va antes que el código nuevo del nodo, porque sin
   ella falla allí toda lectura completa de `club_sites`.
2. Fusionar y desplegar la API. La web anterior ignora los campos nuevos, pero ya recibe `child_name: null` en los
   vínculos sin aprobar o sobre quien no es menor: hasta el paso 3 no es un fallo.
3. Desplegar la app web. Sin filas `admin` o `dash` activas, ningún club cambia de direcciones.
4. Sólo entonces, la lista de arriba, club por club.

**Vuelta atrás** (deducida del código y de la cabecera de la 039; no se ha ensayado). Primero desactivar las filas
`admin` y `dash`: el código anterior no conoce `surface`, pero sólo resuelve dominios `active`. Después, publicar el
código anterior y, si hace falta, `ALTER TABLE club_sites DROP COLUMN surface`. Desactivadas, para el código anterior
siguen siendo dominios corrientes: salen en la lista, cuentan para el límite de 5 y, si alguien las activa, resuelven
como un dominio más del club. Para evitarlo, borrarlas.

**Pendiente de decisión del propietario**

- [ ] «Es menor» es en toda la plataforma `declared_minor or age < 18` (`app/people.py`): quien se registró como menor
      sigue contando como tal después de cumplir 18, hasta que un administrador cambie la marca. Su antiguo tutor lo
      sigue viendo (en `my-children`, en las dos lecturas nuevas y en el portafolio).
- [ ] `GET /api/v1/users/{user_id}` contesta 403 para una persona que quien pregunta no puede ver y 404 para una que no
      existe, así que sigue revelando que la cuenta existe. Las dos lecturas nuevas no.
- [ ] De entre el personal del club, en las dos lecturas nuevas la asistencia y los puntos de un miembro sólo los leen el
      director y los instructores; la secretaría y los consejeros no, aunque el diseño los cuenta como personal del
      espacio `admin`.
- [ ] El API no tiene un cierre de sesión que revoque el refresh token; la app web sólo puede borrar sus cookies.

## Dirección por ministerio — en producción

Spec: `docs/superpowers/specs/2026-12-29-direccion-por-ministerio-design.md` (D7 y D12 son el acuerdo con la app web).
Plan: `docs/superpowers/plans/2026-12-29-direccion-por-ministerio-backend.md`. **En producción desde el 29 dic 2026:** la 040 y la
041 aplicadas (ensayadas antes dos veces sobre una copia de producción), después la API y después la app web. En
producción solo se comprobó sin sesión: la API responde, el contrato nuevo está servido y una lectura de `users` no
falla. **En ningún nodo de evento se han aplicado.**

Un club con varios ministerios puede tener una dirección por ministerio, que ve y toca solo lo suyo, además de la
dirección del club y de la dirección JA, que lo ven todo. Un club cuyo personal no tiene ministerio sigue viendo y
tocando lo mismo que antes, con los cambios de «Lo que cambia para todo club», más abajo.

> **PUERTA, en todo otro sitio donde corra esta API (cada nodo de evento).** Las migraciones **040 y 041 van ANTES del
> código nuevo**. Con el código nuevo y sin la 041 falla **toda lectura de `users`**: nadie entra. En producción ya se
> hizo así; el orden completo está en «Orden de publicación».

**Hasta dónde llega cada quien** (`app/reach.py`)

- Todo el club: la administración con el club en su ámbito, y quien tiene membresía activa sin ministerio.
- Todo el club también, tenga ministerio o no, si el club trabaja con menos de dos.
- En otro caso, solo el ministerio de su membresía. Vale para dirección, secretaría, instructores y consejeros.
- El alcance solo recorta: los permisos de cada rol (`rbac.py`) no cambian, y el consejero sigue limitado a sus unidades.

Fuera de alcance, una lista no enseña la fila, un total no la cuenta y pedirla por su id contesta lo mismo que una de
otro club. Lo que no tiene ministerio es del club entero. Lo que es del club entero (perfil, logo, marca, dominios,
ubicación, ajustes de la hoja, abrir o cerrar solicitudes y el ministerio de una persona) contesta 403 `club_wide_only` a
quien llega a un solo ministerio.

**Las tres direcciones** (las tres son el rol `CLUB_DIRECTOR`)

| Dirección | Qué es | Quién la nombra |
|---|---|---|
| Del club | Sin ministerio | La administración, como antes; queda siempre sin ministerio |
| JA | Sin ministerio, con el cargo `DIRECTOR_JA` abierto. Los mismos permisos que la del club | Un director sin ministerio o la administración, solo por invitación |
| De ministerio | Con ministerio, en un club de dos o más | Un director sin ministerio o la administración, por invitación o cambiando el rol en la nómina |

- La secretaría y una dirección con ministerio no nombran ni tocan direcciones. Desde el club, una dirección sin
  ministerio no se cambia ni se quita; la de un ministerio, sí.
- **Al terminar, se libera.** Cuando acaba una dirección de ministerio, o cualquiera que nombró el club (también la JA),
  por salir, por una baja o porque la administración le baja el rol, la aprobación de la cuenta queda vacía para que la
  persona pueda volver a entrar a un club (auditoría `CLUB_DIRECTOR_RELEASE`); si deja el club, vuelve a `STUDENT`. Una
  dirección sin ministerio que nombró la administración termina como antes, sin liberarse.
- **El cargo `DIRECTOR_JA` acaba con la dirección JA.** Si la membresía deja de ser una dirección sin ministerio (otro
  rol, recibe un ministerio o termina), su cargo abierto se cierra con fecha de hoy en la misma transacción (auditoría
  `OFFICER_CLOSE`), y la página del club deja de enseñarla.
- Nadie cambia su propio ministerio; el del personal, solo un director sin ministerio o la administración; el de una
  dirección, solo la administración.
- La administración vacía el ministerio de alguien solo cuando en esa petición de verdad lo nombra director: un
  formulario que reenvía el rol que ya tenía no lo toca.
- La última dirección sin ministerio **que nombró la administración** no puede salir ni recibir un ministerio. Si el club
  está activo y tiene dos o más ministerios, tampoco se va por un traslado, por una solicitud que apruebe otro club ni
  pidiendo un club nuevo. El traslado que hace la propia administración sigue funcionando. Una dirección JA que invitó el
  club no cuenta: ni basta para que la otra se vaya, ni se le impide salir a ella. Así el relevo de la dirección del club
  sigue siendo de la administración.
- **El relevo, si la asociación elige a la JA que invitó el club.** Volver a nombrarla sin más no cambia nada: ya dirige ese
  club sin ministerio, así que aceptar una invitación de la administración, o reenviar `role: CLUB_DIRECTOR` por
  `PATCH /users/{id}`, contesta bien (y gasta el enlace), pero ella sigue sin contar y el director no puede salir. Hay dos
  caminos, los dos de la administración:
  1. bajarle el rol y nombrarla de nuevo, mejor con una invitación de la administración: así cuenta y empiezan sus 60
     días. Por `PATCH` también cuenta, pero no queda fecha de aprobación y los 60 días se miden desde el alta de su cuenta.
     Al bajarle el rol se cierra su cargo `DIRECTOR_JA`;
  2. trasladar ella misma al director que se va.

  Lo mismo vale para una dirección de ministerio que nombró el club y a la que la administración le quita después el
  ministerio.
- **Sin gracia.** Una dirección que nombra el **club** (desde la nómina o con una invitación del club; de ministerio o JA)
  queda aprobada, pero sin los 60 días de gracia para tratar con menores sin carta de la iglesia: esos días solo los da
  un nombramiento de la administración. Lo guarda `users.club_approval_via` y solo se nota cuando
  `LEADER_VERIFICATION_ENFORCED_FROM` tenga fecha. Quitarle el ministerio después no se la da: hace falta que la
  administración le baje el rol y le vuelva a nombrar.

**Lo que cambia para todo club** (también si nadie de su personal tiene ministerio)

- Los enlaces de personal y de dirección mueren con la autoridad de quien los hizo (abajo).
- En un club activo de dos o más ministerios, la última dirección que nombró la administración no se va por un traslado,
  por una solicitud aprobada en otro club ni abriendo un club nuevo.
- La secretaría ya no cambia el ministerio del personal; nadie cambia el suyo; y el de una dirección no se cambia desde el
  club.
- Quien ya es miembro y acepta un enlace de personal cambia de rol y de ministerio en el sitio, si quien invitó podría
  hacerlo a mano, en vez de recibir el 409.
- `role: CLUB_DIRECTOR` desde la nómina contesta 422 en un club de un solo ministerio. En uno de dos o más es la concesión
  nueva: nombra la dirección del ministerio de esa persona.
- El nombre del director que ve el tutor y el que va en un certificado nunca sale de una cuenta suspendida o sin aprobar.
  Si no hay otra, no sale ninguno.
- La lista de clubes de la administración (`GET /org-nodes/clubs/admin`) nombra a la dirección del club, no a la
  de un ministerio (con menos de dos ministerios, vale cualquiera): primero la que nombró la administración, después la
  cuenta activa, después la más antigua. No mira la aprobación: un club pendiente o rechazado sigue enseñando a su fundador.
  Si no hay ninguna, sale la cuenta de director más antigua del club, como antes.
- Un correo de requisitos por revisar por alcance cada 12 horas.
- «Aprobar todas» puede dejar una solicitud esperando (`last_club_direction`).
- El texto libre de un cargo `OTRO` no puede ser el código de otro cargo (422), sin distinguir mayúsculas.
- El coste: ninguna consulta por fila; unas pocas consultas pequeñas más por petición.

**Qué más cambia**

- `GET /memberships/me` (y toda respuesta con esa forma) añade `scope` (`club` o `ministry`; `club` mientras la membresía
  no esté activa) y `titles` (los cargos abiertos, los mismos textos que `officer_titles` en la nómina). `scope` solo
  dice algo del **personal**: un miembro con ministerio lee ahí `"ministry"`, aunque el puntaje del club le enseña el club
  entero. Unidades, reuniones e invitaciones devuelven `ministry` (`{id, slug, name}` o `null`).
- Invitaciones: aceptan `ministry` y `post` (`DIRECTOR_JA`). El tope de 20 vigentes es por ministerio, y las que no tienen
  cuentan como uno más. Quien ya es miembro cambia de rol y de ministerio en el sitio solo si quien invitó podría hacer ese
  cambio a mano.
- **Un enlace de dirección o de personal vale mientras quien lo hizo pueda seguir haciéndolo.** Si le relevan, le bajan
  el rol, le dan de baja, le suspenden o recibe un ministerio que no es el del enlace, el enlace contesta como uno
  vencido. En la lista del club sigue saliendo `ACTIVE` y cuenta para el tope hasta que venza o se revoque. Vale para
  todos los clubes; los enlaces de miembro (`STUDENT`) no cambian.
- Unidades: pueden ser de un ministerio, y entonces solo admiten a su gente. El ministerio se lo pone o cambia solo
  una dirección o una secretaría que vea el club entero. **Una unidad sin ministerio tiene que recibir el suyo antes de
  darle un consejero con ministerio**: si no, ese consejero pasa lista a los suyos, pero no puede planificar para ella.
- Reuniones: cada ministerio tiene las suyas, y dos pueden reunirse el mismo día. La lista de una reunión de un ministerio
  son sus miembros; la de una del club entero, todos. Un consejero ve las de los ministerios de sus unidades y las del
  club entero. Su ministerio no se cambia si ya tiene asistencia, ni mientras un
  plan suyo no encaje en el nuevo (409 `unit_ministry_mismatch` o `program_not_in_club_ministry`): antes se quita el plan.
- `PUT …/meetings/{id}/attendance` contesta 404 si la lista nombra a quien no está en la de esa reunión o queda fuera de
  alcance, aunque ya hubiera una fila guardada de esa persona. La web guarda por `…/sheet`, que rechaza solo esa fila.
- Avisos: el de solicitud pendiente llega a las direcciones que ven esa solicitud, y el de requisitos por revisar a los
  revisores que ven a esa persona, cada uno con su propia cuenta. El correo de requisitos sale como mucho una vez cada 12
  horas **por alcance**: una por el club entero y otra por cada ministerio.
- El director que se enseña al tutor, y el que va por defecto en un certificado, es el del ministerio de la persona; si no
  hay, el más antiguo sin ministerio. Nunca una cuenta suspendida o sin aprobar.

**Códigos nuevos** (en `detail`)

| Código | Cuándo |
|---|---|
| 403 `club_wide_only` | Algo del club entero, o nombrar otro ministerio, con alcance de uno solo |
| 403 `own_ministry` | Cambiar el ministerio propio |
| 403 `staff_ministry_forbidden` | Cambiar el del personal sin ser director sin ministerio ni administración |
| 403 `direction_ministry_forbidden` | Cambiar desde el club el de una dirección |
| 403 `direction_title_fixed` | Un director del club edita o cierra el cargo `DIRECTOR_JA`: solo la administración puede |
| 409 `last_club_direction` | Aprobar la solicitud de quien es, en otro club, la última dirección sin ministerio que nombró la administración |
| 409 `unit_ministry_mismatch` | Persona, consejero, invitación o plan de otro ministerio que la unidad |
| 409 `meeting_has_attendance` | Cambiar el ministerio de una reunión que ya tiene filas de asistencia |
| 422 `director_kind_required` | Nombrar una dirección sin ministerio ni `DIRECTOR_JA`, o invitar con los dos |
| 422 `ministry_direction_needs_ministries` | Dirección de ministerio en un club con menos de dos |
| 422 `post_only_for_director` | `post` con un rol que no es `CLUB_DIRECTOR` |
| 422 `ministry_required` | Quien lleva unidades de varios ministerios crea una reunión sin decir de cuál |

`ministry_not_in_club` (422) ya existía y vale también aquí. «Aprobar todas» deja esperando a quien daría
`last_club_direction` y sigue con los demás.

**Orden de publicación (obligatorio, `main` se despliega solo)**

1. Aplicar a mano, después de la 039, **las dos migraciones y en este orden**, cada una en una sola transacción con
   `SET LOCAL lock_timeout = '5s'` y **antes** de fusionar: `backend/migrations/040_ministry_reach.sql` (ministerio de
   unidades, reuniones e invitaciones; `post`; cargo `DIRECTOR_JA`) y `backend/migrations/041_club_approval_via.sql`
   (columna `users.club_approval_via`). Son aditivas e idempotentes, no rellenan nada, y la API anterior ignora las
   columnas.
2. Lo mismo **en todo sitio donde corra esta API, cada nodo de evento incluido**, antes de su código nuevo: sin la 041
   falla toda lectura de `users`, y la sincronización manual del nodo compara su esquema con el de producción y se detiene.
3. Fusionar y desplegar la API. La web anterior no manda `ministry` ni `post`: con personal sin ministerio, lo que cree
   nace sin él, como hasta ahora.
4. Desplegar la app web.

**Vuelta atrás** (deducida del código y de las cabeceras; no se ha ensayado). En este orden:

1. **Antes de publicar la API anterior**, con la nueva todavía en marcha, dar otro rol o de baja a cada dirección de
   ministerio y a cada dirección JA invitada (a estas, solo la administración): para la API anterior, todas dirigen el
   club entero.
2. Que la administración cierre también los cargos `DIRECTOR_JA` que queden abiertos: la API anterior no conoce ese cargo
   y la página del club fallaría.
3. Publicar la web y la API anteriores. Las filas con ministerio vuelven a verlas todo el personal del club.
4. Solo si hace falta, quitar las columnas con las sentencias de las cabeceras: primero la 041 y después la 040. Con la
   API anterior no hay marca «sin gracia»: quien nombró el club tendría los 60 días.

**Avisos y límites conocidos**

- Si la administración añade un segundo ministerio a un club, su personal con ministerio pasa **en ese momento** a ver solo
  el suyo. Si le quita uno y le quedan dos o más, el personal del que quitó no ve a nadie hasta que alguien le cambie el
  ministerio. Y si lo deja con uno solo, todo su personal ve el club entero.
- En un club de un solo ministerio, un director con ministerio ve el club entero y sus ajustes, pero no nombra ni toca
  direcciones.
- Los flujos de eventos que no se tocaron (el director que enlaza el evento, las solicitudes de director y los pases)
  siguen eligiendo «el director» de un club sin mirar ministerios. Solo la entrada de una dirección a las inscripciones
  de su club mira el ministerio del evento.
- Aceptar un enlace pide que el correo de la cuenta sea el invitado, pero no que esté verificado.
- Un director suspendido sigue recibiendo el aviso de solicitudes pendientes.
- La cuenta de direcciones es de membresías: una dirección suspendida que nombró la administración sigue contando, y la
  otra podría irse.
- Una dirección JA que invitó el club no releva a la del club aunque la administración la invite o le reenvíe el rol: hay
  que bajarle el rol y nombrarla de nuevo, o trasladar a quien se va (ver «El relevo», en «Las tres direcciones»). Igual
  una dirección de ministerio que nombró el club y se quedó sin ministerio.
- La actividad que ve la administración enseña una dirección que nombró el club como un `CLUB_DIRECTOR_ASSIGN` corriente,
  y no tiene entrada para `CLUB_DIRECTOR_RELEASE`. Las dos están en la auditoría.
- Quien ve el club entero puede cambiar el ministerio de una unidad aunque una reunión de otro ministerio tenga un
  plan para ella: ese plan se queda donde estaba.

**Pruebas.** `tests/test_ministry_sweep.py` recorre, con la dirección de un ministerio, todas las rutas del club contra
filas de otro. Una ruta nueva bajo un club la hace fallar hasta que alguien la ponga en su tabla o, con su razón, en la
lista de las que no tienen nada que proteger.

## Clases cargadas (importador) — cargadas y publicadas en producción

Spec: `docs/superpowers/specs/2026-12-29-clases-cargadas-design.md` (D1–D8 son de este repositorio; D9, de la app web).
Plan: `docs/superpowers/plans/2026-12-29-clases-cargadas-backend.md`. Código: `backend/migrations/import_iad_curriculum.py`.
**En producción están cargadas desde el 29 dic 2026 (30 dic UTC) y publicadas desde el 30 dic 2026**, por decisión
del propietario. No hay migración ni cambia el contrato del API.

La carga se hizo como dicen «los pasos para producción» de más abajo: una rama de Neon de antes de la carga como vuelta
atrás (`pre-clases-iad-2026-12-29`), el archivo calculado y ensayado sobre otra copia por el mismo canal (`psql -f`), el
informe `created 3, updated 13, unchanged 0` sin omitidos, el archivo aplicado a producción en una sola ejecución, y
después `--check` contra producción: «Sin diferencias», 16 en borrador. Las clases de Aventureros, las EMC y los dos
ejemplos quedaron idénticos (misma huella antes y después).

La publicación, al día siguiente: `--check` limpio contra producción, el archivo generado con `--publish` (informe
`updated 0, unchanged 16, published 16`; 16 actualizaciones de estado y sus 16 asientos de auditoría, ninguna sentencia
de contenido), aplicado en una sola ejecución, y `--check` otra vez: «Sin diferencias», 16 publicadas. Desde entonces el
importador ya no reescribe estas clases: corregir una es sacar una versión nueva. La rama de Neon
`pre-clases-iad-2026-12-29` es anterior a la carga y a la publicación.

El importador compone como programas del catálogo, en español, las clases de la División Interamericana:

| Ministerio | Programas |
|---|---|
| `pathfinders` | Las 6 clases básicas, de Amigo a Guía, y sus 6 avanzadas |
| `master-guides` | Guía Mayor, Guía Mayor Avanzado y Guía Mayor Instructor |
| `youth` | Líder Juvenil, con sus seminarios |

- **Entran como borrador, y solo se reescriben borradores.** Por ministerio y `slug`, la última versión se reescribe en
  su sitio (mismo id, código e imagen) si está en `DRAFT` y algo cambió; si no existe, se crea. Al reescribirla se van
  sus textos en otros idiomas: queda solo `es`, y quien pida otro idioma recibe el español.
- **Nunca toca** un programa `PUBLISHED` o `ARCHIVED`, las clases de Aventureros, las certificaciones `emc-*` ni los
  borradores `ejemplo-*`. Una clase publicada no se corrige en su fila: si hay por encima una versión nueva en `DRAFT`,
  lo que se reescribe es ese borrador; si no la hay, se deja como está y el informe lo dice (`skipped`).
- **Los textos no están aquí**, porque este repositorio es público: los archivos de la fuente viven en el de la app web,
  que es privado, y la carpeta se pasa siempre a mano. Si falta un archivo, sobra uno o aparece un nivel que la tabla no
  conoce, se detiene. Sus errores nombran archivo y posición, nunca el texto.

**Cómo se corre** (desde `backend/`)

```bash
python migrations/import_iad_curriculum.py --data-dir CARPETA                    # sin DATABASE_URL: solo valida
DATABASE_URL=... python migrations/import_iad_curriculum.py --data-dir CARPETA   # simulacro: ROLLBACK
#   --commit                        escribe los borradores
#   --commit --publish              y publica todos los borradores de la tabla
#   --sql-out ARCHIVO [--publish]   no escribe en la base: deja el mismo cambio en un archivo SQL (con --publish, publica)
#   --check                         solo lee: compara lo guardado con la fuente
psql -v ON_ERROR_STOP=1 -f ARCHIVO                                               # aplicar el archivo
```

- `--publish` hace las comprobaciones de `POST /programs/{id}/publish`; si una falla, no se escribe nada.
- `--sql-out` se calcula sobre una copia de producción: así quien prepara la carga no necesita la credencial. **El archivo
  se aplica en una sola ejecución y en una sola sesión**: una consola que confirma cada sentencia por separado anula el
  `BEGIN` y la guarda. **Si publica o no se decide al generarlo** (con o sin `--publish`), no al aplicarlo. Lleva los
  textos del currículo: no se guarda en ningún repositorio público (dentro de una copia de este, el importador se niega a
  escribirlo).
- **La guarda** detiene el archivo sin escribir nada, y entonces se vuelve a generar. No mira todo el catálogo: mira los
  programas que el archivo escribe (que su última versión sea la misma, con el mismo estado y `updated_at`) y los
  programas y especialidades a los que esos apuntan (que sigan en el mismo estado), y bloquea esas filas hasta el final.
  `--commit` pasa la misma guarda antes de escribir.
- `--check` sale con 1 si algo difiere, y lo nombra por `slug`, rótulo y huella. **Mira la versión más alta de cada
  programa, sea cual sea su estado**: con un borrador nuevo por encima de una versión publicada, compara el borrador, no
  lo que ven los clubes. Si no hay diferencias, dice cuántos programas hay en cada estado y, de los que tienen varias
  versiones, cuál comparó.
  - Compara, del programa: tipo, nivel que inviste, orden, autoridad, fuente, enlace, licencia, nombre y descripción,
    también en su traducción `es`. De las secciones: cuáles son, su orden y su nombre. De cada requisito: rótulo,
    posición, sección, texto `es` con su fuente, enlace y licencia, que no tenga instrucciones, si pide evidencia según su
    tipo, y que el tipo sea `FREE`, `HONOR` o `PROGRAM`. Los que piden un programa («Base» y el de Guía Mayor Avanzado)
    tienen que apuntar a él, en cualquiera de sus versiones, y ningún otro puede pedir uno. Tampoco puede haber textos en
    otro idioma.
  - No compara si un requisito está enlazado a una especialidad ni a cuál (depende del catálogo de especialidades), ni
    `code` ni `image_url`.

**Cómo se guarda un requisito**

- Uno de la fuente es una fila. Rótulo: el numeral de la sección y su número («II.3»); sin numeral, el orden de la sección
  («3.2»); en los seminarios, siempre «S» y el orden de la sección en la fuente, tenga el numeral que tenga («S1.1»).
- Sus incisos van debajo de su texto, uno por renglón: «a. …» los de primer nivel y con sangría los de dentro. No se
  cambia ninguna palabra de la fuente. «Elige dos» se queda en el texto: el API no lo comprueba.
- **«Base»** es el único requisito nuestro (fuente `adventist.club`): el primero de cada avanzada, que pide su clase
  básica, porque la fuente no la pide. Guía Mayor Avanzado pide Guía Mayor con un requisito que sí es de la fuente.
- **Una especialidad se enlaza solo** si la fuente la pide como tal, nombra una sola, pide una sola y hay exactamente una
  publicada en `pathfinders` con ese nombre. El informe lista las que nombra y no enlaza, con su motivo. Las que se piden
  sin nombrar ninguna (por ejemplo, una a elegir) no salen en esa lista. Todas quedan `FREE`: las firma una persona.
- **Las horas también son `FREE`.** Un requisito `HOURS` no lo puede firmar nadie: solo se cumple con horas registradas y
  aprobadas, y dos en la misma clase contarían las mismas. Un club que empieza no podría terminar la clase.

**El freno del otro importador.** `import_ay_classes.py` (las clases de la otra división, con los mismos `slug`) ya no
reescribe un programa con `authority` `IAD`: avisa y sigue. **Un `import.sql` suyo generado antes de este cambio no lleva
el freno y desharía la carga: se vuelve a generar, nunca se aplica.**

**Sin verificar**

- El ensayo completo (archivo SQL, `--check`, segunda corrida sin cambios, freno y publicación) se hizo con la fuente real
  sobre una base local montada con los importadores de este repositorio, **no sobre una copia de producción**. Hay que
  repetirlo en una copia antes de cargar.
- `--check` en verde no dice nada de los enlaces a especialidades: ni si los hay ni a cuál. Sí comprueba que el tipo sea
  uno de los tres y que los requisitos que piden un programa apunten al suyo.
- El informe del simulacro tampoco enseña esos enlaces uno a uno: da cuántos requisitos hay de cada tipo y la lista de
  especialidades que **no** se enlazaron. Y describe lo que se escribiría ahora, no lo que está guardado.

**Para cargarlas en producción**, en este orden:

1. Antes de nada, una rama (o snapshot) de Neon de producción, de antes de la carga: es la única vuelta atrás. Cuando los
   programas son `IAD`, el freno impide que el importador de la otra división reponga los borradores viejos.
2. Producción tiene que tener el ministerio `youth`: sin él se rechaza la carga entera, y ninguna migración lo crea.
3. Generar el archivo sobre una copia de producción (una rama de Neon) con `--sql-out ARCHIVO`, **sin `--publish`**. El
   informe tiene que decir `created 3, updated 13, unchanged 0` y `skipped 0`. **Con cualquier `skipped`, parar**: alguien
   publicó o archivó una clase a mano, y una avanzada de la Interamericana acabaría pidiendo la básica de otra división.
4. Ensayar el archivo en esa copia **por el mismo canal** con el que se aplicará en producción, y después `--check` ahí.
5. Aplicarlo en producción en una sola ejecución y una sola sesión. Sacar una copia **nueva** de producción y correr en
   ella `--check` («Sin diferencias», 16 `DRAFT`) y un simulacro (`unchanged 16`).
6. Publicar, cuando lo diga el propietario y después de verlas en administración: en una copia **nueva**, sacada después
   de la carga, primero un `--check` limpio (`unchanged` compara con la huella de la última importación, no con las filas:
   un borrador editado a mano se publicaría como quedó editado) y luego generar el archivo con `--publish`. El informe
   tiene que decir `updated 0, unchanged 16` y `published 16`. Uno calculado en la copia del ensayo no sirve: la guarda lo
   rechaza, porque `updated_at` es otro.
7. La guarda no ve una especialidad renombrada o duplicada entre la copia y producción (solo mira que la enlazada siga
   publicada): lo enseña el simulacro del paso 5, donde ese programa sale `updated` en vez de `unchanged`.

**Pendiente del propietario**

- [ ] El permiso de la División para estos textos. Se guardan marcados «permiso pendiente», como los de Aventureros.
- [ ] Publicar las clases en producción: lo decide él después de verlas. Una vez publicadas, este importador ya no las
      cambia.
- [ ] Si las horas de servicio deben contarse solas (`HOURS`) cuando los clubes usen el registro de horas.

## Carpeta de la clase — en la rama, sin desplegar

Spec: `docs/superpowers/specs/2026-12-30-carpeta-de-la-clase-design.md` (D1–D8 y «Contrato entre el API y la web»).
Plan: `docs/superpowers/plans/2026-12-30-carpeta-de-la-clase-backend.md`. Rama `feat/carpeta-de-la-clase`.

**Qué ve cada rol en la carpeta de una clase**

| Rol | Lee y descarga el PDF | Dictamina | Inviste | Avisos en vivo |
|---|---|---|---|---|
| El miembro | La suya | No | No | Su carpeta |
| Tutor con consentimiento, hijo menor | La de su hijo | No | No | La de su hijo |
| Consejero | Las de sus unidades | Sí; reabre solo lo que firmó | No | Sus unidades |
| Instructor del club, verificado | Las del club | Sí | No | El club |
| Dirección, según su ministerio | Las de su alcance | Sí | Sí | El club |
| Secretaría, otro miembro | No | No | No | Solo lo suyo |
| Asociación y jerarquía | Como antes | Como antes | Como antes | Solo lo suyo |

- **Consejero es quien dirige la unidad, sea cual sea su rol** (`club_units.counselor_id`): una secretaria que dirige una
  unidad lee y dictamina sus carpetas. La regla es `rbac.can_follow_class`; no abre especialidades ni el portafolio
  entero. La unidad se mira en cada petición. Con un menor hace falta poder tratar con menores (`may_handle_minors`).
- El detalle gana `can_reopen` en cada requisito y `permissions.can_view_portfolio`. Si el consejero intenta reabrir lo
  que no firmó él, o lo que se cumplió solo: 403 `reopen_not_allowed`.
- La matriz de la clase gana `can_open_folder` por miembro.
- Cuando un miembro envía un requisito, su consejero recibe un aviso en la campana, sin correo, con enlace a esa carpeta.
- `GET /portfolio/albums?include=classes` añade las clases (`kind`, `program`). Sin el parámetro, la respuesta de antes.

**El PDF:** `GET /portfolio/enrollments/{id}/folder.pdf` (`locale`, `photos=0`). Se dibuja en cada petición y no se guarda.

- 404 `folder_not_available` si la inscripción es de una especialidad.
- Se arma **una carpeta a la vez** en el servidor. Quien espera su turno más de 20 segundos, o ya tiene una en curso,
  recibe 503 `folder_busy` con `Retry-After: 30`.
- 10 descargas por persona y hora (429). Solo cuentan las que llegan a dibujarse.
- Hasta 200 fotos por carpeta y 6 por requisito, y 45 segundos para todas las fotos juntas. Las que no entran se cuentan
  sin imagen.
- **Cada foto se abre en un proceso aparte** (`services/photo_worker.py`; lo arranca `PhotoWorker`, en `class_folder.py`), no
  en el del servidor: un archivo preparado de 1,4 MB podía pedir más de 400 MB y tirar el API entero. Es uno por carpeta;
  arranca con la primera foto, atiende las siguientes y se cierra antes de guardar el PDF, o al fallar o cancelarse la
  petición.
  - Límites del proceso: 160 MB de memoria propia (`RLIMIT_DATA`, solo en Linux), 15 segundos de procesador por foto y 60 en
    total, y ningún archivo ni conexión que abrir. Arranca sin las variables del servidor. **Limita recursos; no es un
    aislamiento completo** (ver «Límites conocidos»). Si a la máquina entera le falta
    memoria, el sistema lo cierra a él antes que al API.
  - Espera por foto: lo que quede de los 45 segundos, 15 como mucho; una foto ya leída tiene al menos 3.
  - Si muere, se pasa de un límite, tarda de más o no puede leer la foto, se cierra, esa foto deja su recuadro, el PDF sale
    igual y la siguiente foto estrena proceso.
  - Al arrancar comprueba que el sistema aplica de verdad el límite de memoria. Si no, no abre ninguna foto: la carpeta sale
    con todos los recuadros y el registro dice `the photo's process ended (3)`.
- Se rechazan pronto, para no gastar los segundos de las demás: las fotos con más píxeles de la cuenta (JPEG 12,2 millones,
  JPEG en CMYK 9, PNG 6 y WebP 4,2) y los JPEG con más de 40 barridos o 2 000 segmentos de metadatos. Las cuentas de los JPEG
  son a ciegas y pueden contar de más.
- **Tope de peso: 24 MB de fotos ya reducidas por carpeta.** Las que no entran se cuentan sin imagen, como las que pasan de
  200 o de los 45 segundos. Sin él, 200 fotos de 402 KB sumaban 329 MB al proceso mientras se guardaba el PDF (medido en
  macOS).
- **Medido en Linux** (la imagen de `backend/Dockerfile` en un contenedor de 512 MB sin intercambio, arm64, 2 procesadores),
  con la aplicación cargada, que ocupa unos 150 MB:
  - Siete archivos preparados (tablas EXIF solapadas en JPEG, PNG y WebP, SOF repetidos, trozos de PNG vacíos y relleno en un
    barrido): el servidor crece 1 MB como mucho. Cinco topan con el límite y dejan recuadro, con el proceso aparte en 161 a
    164 MB; los otros dos caben y salen como fotos normales (119 y 51 MB). Antes, cuatro de los siete mataban al servidor.
  - Una carpeta de 198 fotos que alterna grandes, pesadas y preparadas: PDF de 24 MB, servidor en 247 MB y contenedor en
    428 MB como mucho. Antes, el servidor moría.
  - 60 fotos: 2,7 s las de 2000 × 1500, 6,1 s las de 4000 × 3000 y 15,4 s esas mismas en progresivo, unos 0,5 s más que sin
    el proceso aparte. Con medio procesador, 5,4, 12,1 y 30,9 s: unos 0,8 más.
- **Sin comprobar:** la instancia real de producción (su procesador es de otra familia, y su memoria base con tráfico no se
  ha medido) y la lectura de fotos del almacenamiento real. Tras publicar, descargar una carpeta con fotos y ver que salen.

**El canal en vivo** (`services/live.py`, `routers/live.py`)

- `POST /live/ticket`, con sesión, da un pase firmado de 60 segundos y `stream_url`. `GET /live/stream?ticket=…` es la
  conexión (SSE): sin cookies y abierta a cualquier origen, solo en esa ruta. El pase no sirve como sesión y abre una
  sola conexión: lleva un número (`jti`) que el API recuerda hasta que caduca.
- Los temas los decide el servidor al abrir: `user:<propio>`; `user:<hijo>` con consentimiento aprobado, mientras sea
  menor; `unit:<id>` de las unidades que dirige; `club:<id>` si es dirección o instructor en regla. Quien no puede tratar
  con menores se queda solo con los `user:`.
- Solo viaja «algo cambió»: `{"kind":"enrollment","id":"…"}`. Se anota en la sesión de la base y se publica al confirmar la
  transacción; si se deshace, no sale nada. Al `unit:` solo van las clases, no las especialidades.
- **Qué lo dispara:** abrir una inscripción (el miembro o el club en bloque); guardar o enviar una respuesta; subir o quitar
  una evidencia; un dictamen y la firma en bloque; un requisito que se cumple solo, o deja de estarlo; las horas aprobadas
  o la asistencia que mueven el «3 / 5 h» de una clase abierta, aunque no la completen; la investidura; y revocar un
  certificado, que retira la inscripción.
- Horas y asistencia: solo se avisa de las clases abiertas que piden esa categoría, y solo si lo hecho cuenta para ellas.
  Pasar lista cuesta una consulta más, y otra por cada inscripción avisada: 13 más en una unidad de 12 (de 163 a 176).
  Cambiar «presente» por «tarde» no cuesta ni avisa nada.
- Latido cada 20 segundos y cierre a los 10 minutos (`event: bye`). Un cambio de cargo o de unidad con la conexión abierta
  se nota al reconectar; los datos siguen pidiéndose por la vía normal, donde se aplican los permisos.
- 401 `invalid_ticket` con un pase inválido, caducado o ya usado; 429 `too_many_connections` a la sexta conexión de una persona.
- Mientras espera no retiene ninguna conexión a la base. `backend/Dockerfile` da 10 segundos a las conexiones abiertas al
  apagar; sin eso, un despliegue esperaría a que terminaran.

**Cómo se publica.** Sin migración. Primero el API, después la web. **`PUBLIC_BASE_URL` tiene que ser la dirección pública
`https` del API**, porque de ella sale `stream_url`; `render.yaml` la trae así, el valor puesto en el servidor no se ha
comprobado. Vuelta atrás: publicar el API anterior; no queda nada que deshacer en la base.

**Antes de publicar la web**

- La respuesta más lenta del PDF ronda los 70 segundos: 20 esperando turno, hasta 48 de fotos y el dibujo. La ruta de la
  web que hace de proxy y la plataforma que está delante del API tienen que admitir una respuesta así de larga.
- Probar a través del proxy un PDF de más de 10 MB.
- Probar una lectura real de R2 y una conexión en vivo de diez minutos.

**Límites conocidos**

- **El repartidor del canal vive en la memoria de UN proceso.** Con dos instancias o dos procesos, o mientras un despliegue
  solapa la versión vieja y la nueva, hay avisos que no llegan. Con más de uno hay que pasarlo a un repartidor compartido
  (Redis, por ejemplo). El turno del PDF y su límite por hora también viven en esa memoria.
- **El proceso de las fotos limita recursos, no encierra a un atacante.** Pone tope a la memoria, el procesador, el tiempo y
  el tamaño de los archivos, pero corre con el mismo usuario que el servidor: root en la imagen de producción, cuyo
  `backend/Dockerfile` no tiene `USER`. Si una foto lograra ejecutar código dentro de la librería de imágenes, podría leer
  del sistema las variables del servidor, mandarle señales o, donde el entorno lo permita, subirse sus propios límites.
  También podría dejar un proceso hijo con la salida abierta, y el turno de las carpetas seguiría ocupado hasta que ese hijo
  terminara. Una barrera más fuerte pide un usuario aparte sin privilegios o un filtro de llamadas al sistema; no está
  hecha.
- La dirección y los instructores reciben los avisos de todos los ministerios del club, no solo del suyo. Es solo un id.
- Un consejero limitado a un ministerio recibe los avisos de los miembros de su unidad que son de otro ministerio, cuya
  carpeta no puede abrir. Es solo un id: al volver a pedir los datos, el API se lo niega.
- El pase viaja en la dirección. Abre una sola conexión, así que leído después en un registro no abre nada, y el API
  lo quita de su registro de accesos (uvicorn) y de lo que manda a Sentry. Lo que queda: los registros de lo que haya
  delante del API (el proveedor, un proxy) pueden guardar la dirección entera, y los pases usados se recuerdan en la
  memoria de un solo proceso, como el canal: con más de una instancia, uno serviría una vez en cada una.
- Desde la «Vista previa» (031) no se obtiene pase: rechaza cualquier escritura, y pedirlo es un `POST`.
- **Tipografía en producción.** La imagen que construye `backend/Dockerfile` (contexto `backend`, `COPY app ./app`) no lleva
  los archivos Noto Sans: `FONTS_DIR` apunta a `fonts/`, fuera de lo que se copia. Los PDF salen entonces con Helvetica.
  El español y el portugués se imprimen bien. En la carpeta, las flechas, las marcas de verificación, los emojis y los
  alfabetos no latinos se omiten. **También afecta a la ficha pública de especialidad, ya publicada:** ahí las flechas y las
  marcas salen, pero los emojis y las letras no latinas salen como un cuadro negro. **No se corrige en esta rama:** incluir
  las letras cambia el aspecto de esa ficha pública, y eso lo decide el propietario.
- Dos pruebas fallan a veces y ya lo hacían antes de esta rama:
  `tests/test_nodo_api.py::test_incremental_then_final_and_idempotent_reuploads` y
  `tests/test_event_history.py::test_coordination_sees_every_point_newest_first`.

**Sin verificar.** Nada de esto se ha probado contra el R2 real, en producción ni con un navegador. En concreto:

- una sesión real de cada rol y subir una foto desde un teléfono;
- el PDF leyendo de R2, y su tiempo y su memoria en el servidor;
- qué letra usa el PDF allí: lo de arriba sale de leer el `Dockerfile` y de dibujar en local con Helvetica;
- una conexión larga detrás de Cloudflare y Render. En local, con un uvicorn de verdad, el aviso llega y la plaza se libera
  cuando el cliente se va.

## Agenda del club — en la rama, sin desplegar

Spec: `docs/superpowers/specs/2026-12-31-agenda-del-club-design.md` (D1–D10 y «Contrato entre el API y la web»).
Plan: `docs/superpowers/plans/2026-12-31-agenda-del-club-backend.md`. Rama `feat/agenda-del-club`. Migración
`042_agenda.sql`.

**Qué ve cada rol**

| Rol | Lee la agenda | Programa, mueve, cancela | Plan del día | Firma a los presentes | Calendario | Aviso en vivo |
|---|---|---|---|---|---|---|
| El miembro | Todo el club y su ministerio; del plan, lo de todos y lo de su unidad | No | No | No | El suyo | Sí |
| Tutor con consentimiento, hijo menor | La de su hijo | No | No | No | El suyo, con lo de sus hijos | Sí |
| Quien dirige una unidad | Las de los ministerios de sus unidades y las de todo el club | Crea; no mueve, cancela, borra ni repite | Los puntos de sus unidades | A los de sus unidades | El suyo | Sí |
| Instructor del club | Su agenda personal | No | No | Como en la firma en bloque; sin pantalla en este sprint | El suyo | Sí |
| Secretaría | Las de su alcance | Sí | Sí | No, como en la firma en bloque | El suyo | Sí |
| Dirección de todo el club | Todas | Sí | Sí | Sí | El suyo | Sí |
| Dirección de un ministerio | Las suyas; las de todo el club, solo en su agenda personal | Las suyas | Las suyas | A los de su ministerio | El suyo | Sí |
| Asociación y jerarquía | Como antes leían las reuniones | No | No | No | El suyo, sin ningún club | No |
| Miembro de otro club, o sin sesión | No | No | No | No | Solo con un enlace secreto | No |

Lo que se permite y lo que se niega en cada fila está probado: `tests/test_agenda_*.py`; lo que cruza varias partes, en
`tests/test_agenda_roles.py`.

**La reunión**

- Gana `starts_at`, `ends_at`, `ends_on`, `place`, `bring`, `cancelled_at`, `cancel_reason`, `updated_at` y `time_zone`
  (la del club, o `null`). Las horas son las del reloj del club.
- Se mueve (`held_on`), se cancela y se reactiva (`cancelled`, `cancel_reason`) con el `PATCH`; se borra con `DELETE`; y
  se repite cada semana con `POST …/repeat` y `until`. Mover, cancelar y borrar, solo sin nadie en la lista.
- Códigos: 409 `club_time_zone_missing` (una hora en un club sin zona), `meeting_has_attendance` y `meeting_cancelled`
  (lista, hoja o firma de una cancelada); 422 `meeting_too_far`, `invalid_hours`, `invalid_ends_on`, `not_cancelled` e
  `invalid_range`. En un salto al repetir, `duplicate_meeting`.

**El plan del día**

- Hasta 30 puntos por reunión, cada uno para todos o para una unidad: una clase (con un requisito o sin él), una
  especialidad o una nota. `POST …/meetings/{id}/plan`, y `PATCH` y `DELETE …/plan/{punto}`. El detalle de la reunión trae
  `plan_items`, con a cuántos les toca cada punto, cuántos lo tienen firmado y a cuántos se les puede firmar.
- Códigos: 422 `plan_item_shape`, `honor_not_available` y `requirement_not_in_program`; 409 `plan_full`,
  `program_not_in_club_ministry` y `unit_ministry_mismatch`.
- **Las rutas antiguas son una fachada.** `PUT` y `DELETE …/units/{unidad}/plan`, y `plans` en el detalle, responden como
  antes, pero leen y escriben el primer punto de clase de esa unidad. La tabla `club_meeting_unit_plans` se queda sin uso.

**La agenda de una persona:** `GET /users/{id}/agenda?club_id=`, para ella, su tutor y quien ya podía leer su asistencia;
para los demás, 404. Nunca trae las notas internas, la lista, los puntos ni lo que es de otra unidad.

**El calendario**

- Un enlace secreto por persona: `POST /users/{id}/agenda/feed` lo crea o lo regenera (el anterior responde 404 desde ese
  momento) y `GET` lo vuelve a enseñar; 404 `feed_not_found` si no hay. Solo la propia persona.
- `GET /agenda/feed/{secreto}.ics` es público. El archivo se arma en cada lectura, con lo suyo y lo de sus hijos menores
  con consentimiento, de 30 días atrás a 180 adelante, y el sistema no le añade ningún nombre de persona ni de unidad.
- Tope de 120 lecturas por persona y hora (429); regenerar el enlace no lo reinicia.
- El secreto va en la dirección. El API lo tapa en su registro de accesos (uvicorn) y en lo que manda a Sentry, donde se
  limpia **todo texto del evento**, no solo la dirección: el secreto también salía en las variables de cada función.

**Firmar a los presentes:** `GET …/plan/{punto}/candidates` y `POST …/plan/{punto}/sign`, para un punto de clase con
requisito. Presente es «presente» o «tarde» en la lista de esa reunión, y firma a cada uno quien ya podía con la firma en
bloque. A quien no se le firma se le salta, sin error, con uno de nueve motivos: `not_found`, `out_of_reach`,
`own_enrollment`, `closed`, `already_complete`, `hours_only`, `not_present`, `not_enrolled` y `not_allowed`. Códigos: 409
`meeting_cancelled` y `meeting_not_yet`; 422 `plan_item_not_signable`.

**El aviso en vivo `agenda`:** `{"kind":"agenda","id":"<club>"}` por el tema `agenda:<club>`, que oyen los miembros del
club, su personal, quien dirige una unidad y el tutor con consentimiento de un menor. Sale al confirmar cualquier cambio de
una reunión o de su plan. La firma avisa como la firma en bloque (`enrollment`).

**Lo que el diseño dejaba abierto y se decidió al construir**

- **La zona del club** la pone la dirección de todo el club, o la administración de la que depende. La secretaría de todo
  el club recibe 403 `club_direction_only`, y quien tiene un ministerio, el 403 `club_wide_only` de siempre. Se puede
  cambiar, no vaciar.
- **Repetir** solo crea fechas de hoy en adelante, en el mismo día de la semana, y 26 como mucho por petición; 422
  `invalid_range` si no queda ninguna. Las fechas pasadas ni se crean ni se informan.
- **`ends_on` se corre** los mismos días al mover y al repetir, salvo que el `PATCH` traiga otro.
- **Mover una reunión suelta su hoja congelada:** la siguiente lista que se guarde la congela otra vez con la fecha nueva.
  Dos efectos aceptados: se pierde la hoja antigua (anterior a la 036) de una reunión así movida, y, si era la única hoja
  con puntos del club, las categorías de puntos a mano quedan abiertas hasta que se guarde otra (el tope semanal sigue).
- **`position` es un lugar,** no un número libre: 1 es el primero, y el servidor renumera los demás al poner, mover o
  quitar un punto. Mover un punto sin cambiar nada más no vuelve a revisar su contenido: se puede aunque su especialidad
  se haya retirado o su unidad esté archivada.
- **`plan_full`** es el punto 31. El `PUT` antiguo lo responde solo cuando añadiría uno; sustituir sigue valiendo.
- Al cambiar el tipo de un punto, su nota se conserva.
- **La ventana de la agenda se recorta a 180 días,** sin error; `to` anterior a `from` es 422 `invalid_range`.
- **Quien dirige una unidad recibe 404** por una unidad fuera de su ministerio, como en el plan de siempre, y 403 por otra
  que sí alcanza y no dirige.
- **En el calendario,** una salida con hora de inicio y sin hora de fin termina a la medianoche con que acaba su último
  día; una reunión de un día, a las dos horas. También a las dos horas si el cambio de horario deja el fin antes del
  inicio. Los caracteres de control que alguien pegue en un texto se quitan, porque pueden hacer que un teléfono rechace el
  calendario entero. El texto que escribe el personal sale tal cual: si escribe un nombre, el nombre sale. En el de un
  tutor con varios hijos en la misma reunión, los puntos van primero en el orden del primer hijo.
- **La firma vuelve a leer cada tarjeta ya bloqueada,** y el punto y la lista con la reunión bloqueada: lo que cambió
  mientras tanto se salta con su motivo. **La membresía no se bloquea:** si un miembro cambia de unidad justo en ese
  instante, se le puede firmar todavía por el punto de la unidad anterior; queda igual que si se hubiera firmado un momento
  antes del cambio. Un mismo miembro repetido en `membership_ids` es 422.
- Los esquemas de los puntos del plan viven en `app/schemas/secretaria.py`, con los de la reunión, para no cruzar
  importaciones.

**Cómo se publica**

1. La 042, que solo añade: el API publicado sigue funcionando con ella puesta. Se ensaya antes en una rama de la base; en
   producción, solo con la palabra del propietario, en una sola transacción y **una sola vez**. También en los nodos de
   evento antes de llevarles el código nuevo: sin ella falla toda lectura de `organizations`.
   **Antes de aplicarla en producción, comprobar que ningún evento tiene un nodo en campo.** La sincronización manual
   compara las columnas de `organizations` y exige que sean las mismas: con la 042 en producción, un nodo que siga con la
   imagen anterior se detiene con `SchemaMismatch` hasta que se actualice. A un nodo se le llevan juntas la 042 y la
   imagen nueva.
2. El API. `PUBLIC_BASE_URL` tiene que ser su dirección pública con https: de ella sale el enlace del calendario.
   **La comprobación de salud (`/api/v1/health`) depende ahora de la 042:** lee también `organizations.time_zone`. Sobre una
   base sin la 042 responde 500. **Eso solo detiene el despliegue si el servicio tiene puesta la ruta de salud** en la
   plataforma de alojamiento (Health Check Path = `/api/v1/health`; `docs/LANZAMIENTO_ETAPA_1.md` la anotaba vacía y nadie
   ha comprobado que ya esté): con ella, el despliegue no sale y sigue sirviendo la imagen anterior; sin ella, la imagen
   nueva sale igual y fallan todas las rutas de club. Por eso el orden no se salta: primero la 042 (paso 1), después el
   código. Si un despliegue se detiene por esto, se aplica la 042 y se vuelve a desplegar.
3. La consulta de abajo.
4. La web.

Vuelta atrás: publicar el API anterior; la 042 se queda.

**La consulta de la copia,** para correr nada más desplegar el API. Las dos vacías: no hay nada que pasar. La copia no se
repite a ciegas: resucitaría puntos borrados ya con el API nuevo. Los cinco minutos cubren la diferencia de reloj entre el
servidor y la base. La 042 se aplica una vez; el `>=` de la segunda es por si se corrió otra antes del despliegue, porque lo
copiado entonces lleva un `created_at` posterior al de la marca.

**Qué se hace con cada fila de la primera.** Que salga no quiere decir que falte su punto: puede estar ya copiada, por la
franja de cinco minutos o porque la 042 se corrió otra vez. Por cada fila se mira antes si esa unidad ya tiene un punto
`CLASS` en esa reunión:

- **Si lo tiene,** se compara con la fila y se actualiza ese mismo punto con lo que difiera. **No se inserta otro:** la
  unidad quedaría con dos puntos de clase. Si el `updated_at` del punto es posterior al de la fila, alguien lo cambió ya con
  el API nuevo, y se deja como está.
- **Solo si no lo tiene,** se inserta uno.

La fila sigue saliendo en la consulta después de pasarla, porque el plan antiguo no se toca: no hay que pasarla dos veces.

**Qué deja fuera la segunda.** Su `updated_at < created_at` lista solo las filas copiadas y sin tocar, que conservan la
fecha, anterior, de su plan. No salen los puntos creados con el API nuevo, que nunca tuvieron plan antiguo y no hay que
borrar. Tampoco sale un punto copiado que después se editó o se movió con el API nuevo: ese sí tuvo plan antiguo, pero la
consulta ya no lo distingue. Por eso las dos se corren nada más desplegar.

```sql
-- 1. Legacy plans the previous API saved after 042 copied them. For each row: if the unit already has
--    a CLASS item in that meeting, compare and update that item; only otherwise insert one.
SELECT p.meeting_id, p.unit_id, p.program_id, p.requirement_id, p.note, p.updated_at
FROM club_meeting_unit_plans p
WHERE p.updated_at > (SELECT created_at - interval '5 minutes' FROM audit_log WHERE action = 'MIGRATION_042');
-- 2. Copied items whose legacy plan the previous API removed afterwards: delete each one by hand.
SELECT i.id, i.meeting_id, i.unit_id
FROM club_meeting_plan_items i
WHERE i.kind = 'CLASS' AND i.unit_id IS NOT NULL
  AND i.created_at >= (SELECT created_at FROM audit_log WHERE action = 'MIGRATION_042')
  AND i.updated_at < i.created_at
  AND NOT EXISTS (SELECT 1 FROM club_meeting_unit_plans p
                  WHERE p.meeting_id = i.meeting_id AND p.unit_id = i.unit_id);
```

**Límites conocidos**

- El tema `agenda:<club>` lo oye todo el club: más conexiones abiertas en un solo proceso, con los límites del canal que
  cuenta «Carpeta de la clase».
- Los calendarios ajenos vuelven a leer el enlace cada varias horas: un cambio de última hora se ve enseguida en la app, no
  en el calendario.
- Los registros de la plataforma de alojamiento guardan la dirección entera del calendario, secreto incluido. Quien tenga
  ese enlace lee, sin sesión, las reuniones del club de su dueño y las del club de cada uno de sus hijos menores con
  consentimiento aprobado: el nombre del club, el título, la fecha, la **hora**, el **lugar**, qué llevar, el programa, el
  plan del día y, si se canceló, el motivo. Es decir, **dónde y cuándo van a estar menores**. El sistema no pone ningún
  nombre de persona ni de unidad; lo que el personal escriba a mano sale tal cual. El enlace se regenera en cualquier
  momento, y el anterior deja de funcionar al instante.
- Rotar `JWT_SECRET` deja los enlaces funcionando, pero ya no se pueden volver a enseñar: hay que regenerarlos.
- Los puntos copiados por la 042 tienen `position` 0 hasta que se añada, mueva o quite uno en su reunión. Salen igual, en un
  orden fijo.
- Una nota de un punto admite 200 caracteres y la del plan antiguo 120: la web publicada no puede volver a guardar una más
  larga.
- La imagen del nodo de evento usa las zonas horarias de su sistema, si las trae, antes que las del paquete `tzdata`.

**Pendiente, fuera de este sprint**

- Una carrera en `capture` (`app/services/event_scores.py`), anterior a esta rama y sin tocar en ella: si el mismo envío
  llega dos veces a la vez, el segundo puede recibir 409 en vez de la respuesta del primero. Hizo fallar una vez
  `tests/test_events.py::test_concurrent_retries_count_once`. Necesita su propio arreglo.
- Retirar la tabla `club_meeting_unit_plans` en una migración posterior.

**Sin verificar.** Todo lo de arriba está probado solo en local. En concreto falta:

- suscribir el enlace en un teléfono real y ver la hora;
- una lectura desde un calendario en la nube;
- el cierre de un despliegue con el tema nuevo abierto;
- la 042 en una rama de la base de producción, y en los nodos de evento.

## Pendiente — backend

- [ ] Firmas criptográficas reales con `issuer_keys` / `certificate_signatures` (hoy solo hash SHA-256; una imagen de firma **no** es una firma).
- [ ] `prototype-batch` acepta `ministry`/`application` (20 sep) pero sigue sin exigir autenticación: decidir quién puede emitir.
- [x] Impresión (20 sep): `POST /printing/layout` + `/printing/pdf` con orientación auto, márgenes por lado, gaps X/Y, bleed, marcas de corte reales y retícula centrada (`app/printing.py`, 13 tests).
- [ ] Persistir `print_presets` / `print_jobs` (tablas existen, sin uso).
- [ ] Las «Doctrinales» (28) no tienen PDF de requisitos en la fuente.
- [ ] Tests de los endpoints de certificados (no corren en local porque el Postgres de pruebas no tiene esas tablas): añadir el DDL base a un fixture.
- [ ] Alembic (o similar) en lugar de SQL suelto cuando haya una segunda migración.
- [ ] Limpieza: la raíz de este repo aún contiene una app Vite vieja con Supabase (`App.tsx`, `components/`, `services/supabaseClient.ts`…) que no se despliega.

## Pendiente — frontend (repo conquistadores.app)

Ver `ESTADO.md` en ese repo. Auth y panel ya corren sobre este API (Supabase retirado el 20 sep). Pendiente allí: catálogo de
componentes, logos que faltan, UI de tutelas, clubes desde `org-nodes`.

## Operación

```bash
# tests
cd backend && TEST_DATABASE_URL=postgresql://USER@127.0.0.1:PORT/DB python -m pytest -q

# catálogo (idempotente)
DATABASE_URL=... python backend/migrations/import_honor_catalog.py backend/migrations/data/honors_pathfinders_es.json [--commit]

# herramientas del catálogo (rastreo respetuoso → normalizar a WebP 512px → subir por la API → escribir image_url)
backend/migrations/catalog_tools/{crawl,fetch_images,process,upload,set_image_urls}.py
```

Accesos usados: conectores de Vercel (team `mich-studio`; no pasar `slug`), Render (workspace `tea-d6csa724d50c73abt570`,
servicio `srv-dandrdp42hec73e5tcp0`) y Neon. Los CLI locales `vercel` y `render` están en **otras** cuentas.
Falta autorizar el conector de Cloudflare (DNS).

## Errores resueltos hoy (para no repetirlos)

| Síntoma | Causa raíz |
|---|---|
| Vercel «Resource provisioning failed» | store Supabase suspendido conectado al proyecto (resuelto al desconectarlo) |
| `next start` 500 en todas las rutas | carpetas dinámicas hermanas con nombres distintos (`[id]` vs `[courseId]`, `[hash]` vs `[certificateNo]`) |
| 500 al crear certificados | `honors.category_id` apuntaba a una tabla sin modelo SQLAlchemy (`NoReferencedTableError`) |
| `api.adventist.club` 404 | CNAME a un servicio viejo de Render (`adventist-api`) |
| Atlas `TLSV1_ALERT_INTERNAL_ERROR` | IP no incluida en Network Access |
| R2 `AccessDenied` en `PutObject` | el token de R2 tenía filtro de IP |
