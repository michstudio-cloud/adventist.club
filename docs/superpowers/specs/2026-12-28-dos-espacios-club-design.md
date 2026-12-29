# Dos espacios por club — diseño (28 dic 2026)

Primer punto del «Rumbo acordado» de `docs/dash/sprints.md`. Toca los dos repositorios: la web
(`conquistadores.app`) y el API (`adventist.club`, carpeta `backend/`). Este documento se copia igual
en los dos.

## Para qué

Hoy el dominio de un club (aquí, `club.example`) lo mezcla todo: la portada, la app del miembro en la
raíz y el panel del personal en `/dash`. El propietario pidió separarlo (con el dominio del club de
prueba, que aquí se escribe `club.example`): «admin.club.example
para el panel de consejeros y directores y papás. Y dash.club.example para los conquistadores,
aventureros, guías mayores y líderes juveniles, debe ser un espacio para trabajo de ellos […] así en
admin configuramos y en dash ellos lo ven y trabajan». Los sprints que siguen (clases cargadas,
cuadernillo virtual, especialidades como proceso) llenan esos dos espacios; este pone el armazón.

**Listo cuando**, en el club de prueba:

1. Un miembro entra una vez en `club.example` y cae en `dash.club.example`, con lo suyo.
2. Una consejera entra y cae en `admin.club.example`, en su unidad.
3. Un padre entra y cae en `admin.club.example`, donde solo ve a sus hijos de ese club.
4. Pasar de una dirección a otra no vuelve a pedir la contraseña, y cerrar sesión en una cierra las tres.
5. El director cambia colores y logo en `admin › Club › Marca`.
6. Un club sin las dos direcciones dadas de alta sigue funcionando como hoy; lo único nuevo para él
   es «Marca» en el panel de su director.

## Metas, fuera de alcance y lo que sería un fracaso

- **Metas:** (1) tres direcciones por club con una sola sesión; (2) cada cuenta cae en su espacio
  según lo que es en ESE club; (3) el padre tiene una vista de sus hijos, solo de lectura;
  (4) el editor de marca pasa al director, en cualquier dirección donde esté el panel; (5) fuera
  de eso, nada cambia para quien no tiene las direcciones.
- **Fuera:** contenido nuevo para miembros (llega con clases, cuadernillo y especialidades); la
  página pública del club; trámites de padres (cuotas, permisos de salida, avisos del club); la
  agenda del club para miembros y padres; dar de alta dominios en Vercel y DNS de forma automática
  (sigue a mano); `dash.adventist.club` y los demás dominios de la plataforma, que no cambian; los
  sitios de tipo `platform` (`<nombre>.adventist.club`), que no reciben espacios; renombrar las
  rutas internas (`/dash/*` sigue siendo el panel del personal en el código).
- **Fracaso:** que la sesión llegue a un dominio que no es del club (por ejemplo, `adventist.club`
  entero); que un padre vea a un menor que no es suyo, o cualquier otro dato del club; que un
  miembro sin cargo vea el panel del personal; que un padre pierda algo que hoy puede hacer por su
  hijo (autorizar, retirar la autorización, el permiso de foto); que una cuenta de administración de la plataforma tenga sesión en
  el dominio de un club; que se pierda una lista pasada sin señal en el teléfono de un consejero al
  cambiar el panel de dirección.

## Enfoques considerados

1. **Tres direcciones, una sesión del dominio del club (elegido).** La cookie de sesión lleva
   `Domain=<dominio del club>`: se entra una vez y vale en la puerta, en `admin.` y en `dash.`.
   Es lo pedido y lo más simple. Costo: la sesión viaja a todo subdominio del club; si el club apunta
   uno a un tercero, ese tercero la recibe. Se acota (ver «Seguridad») y se le dice al club.
2. **Tres direcciones, cada una con su sesión y un pase automático.** La puerta entrega un código de
   un solo uso y cada dirección guarda su cookie. Cierra ese riesgo, pero pide un intercambio nuevo
   en el API y cerrar sesión en tres orígenes a la vez, que falla en silencio si uno no contesta.
3. **Una sola dirección con dos secciones** (`/admin` y `/dash`). Sin altas extra ni sesión
   compartida, pero no son las direcciones pedidas y las dos apps instalables quedan en un origen.

El propietario dejó el cómo a quien construye; se va con el 1.

## Decisiones

Del propietario:

- **P1.** `admin.<club>` es de dirección, secretaría, consejeros, instructores y padres;
  `dash.<club>` es de los miembros.
- **P2.** Una sola sesión para el dominio del club y sus subdominios.
- **P3.** En este sprint el padre **solo ve** a sus hijos: avance, asistencia, puntos y
  autorizaciones pendientes. Nada más del club. (Lo que ya puede hacer hoy por su hijo se conserva:
  ver D7.)

De quien escribe (revisables):

- **D1. Tres superficies.** `door` (la puerta: el dominio principal del club), `admin` y `dash`.
  Solo en dominios propios (`kind = custom`).
- **D2. Cada dirección es una fila.** `admin.` y `dash.` se dan de alta como hoy cualquier dominio
  del club (en «Sitios», por MASTER_GC), con un campo nuevo `surface`. No se deducen del nombre: una
  fila tiene estado (`pending` → `active`), queda en la auditoría y deja ver en la lista qué tiene
  cada club. Mientras un club no tenga activa la fila de una superficie, esa superficie no existe
  para él y todo sigue en la puerta como hoy (meta 5).
- **D3. El dominio de la sesión sale del registro del club.** Es el dominio principal de la puerta,
  y solo existe si el club tiene activa al menos una fila `admin` o `dash`. Las direcciones de los
  espacios tienen que ser `<etiqueta>.<dominio principal>`. Nunca se obtiene recortando el `Host`.
- **D4. Se entra por la puerta.** Registro, inicio de sesión, verificación, autorizaciones e
  invitaciones viven en la puerta. `admin.` y `dash.` sin sesión mandan a la puerta y vuelven.
- **D5. A dónde cae cada cuenta** (función pura `landingSurface`), en este orden:
  1. Administración de la plataforma: no entra (como hoy).
  2. Membresía ACTIVA en este club con cargo (director, secretaría, consejero, instructor): `admin`.
  3. Membresía ACTIVA en este club sin cargo: `dash`.
  4. Sin membresía activa aquí, pero **tutor de este club**: `admin`, sección «Familia».
  5. Lo demás (solicitud pendiente, otro club activo, sin relación): se queda en la puerta, con las
     pantallas de hoy.

  **Tutor de este club** = vínculo APPROVED con un menor que tiene en este club una membresía
  ACTIVE, PENDING_CONSENT o PENDING_APPROVAL. La última cuenta: al autorizar, la membresía pasa a
  esperar a la dirección, y el padre no puede quedarse fuera justo entonces.
- **D6. Quién entra a cada espacio.**
  - `dash`: toda membresía ACTIVA de este club, también el personal, porque un consejero que es
    Guía Mayor tiene su propio avance.
  - `admin`: el personal (caso 2) y todo tutor de este club, tenga o no membresía propia. Un
    miembro sin cargo que además es tutor (una Guía Mayor con un hijo conquistador) cae en `dash` y
    entra a `admin` solo para «Familia»: no ve ninguna sección del personal.
  - Quien puede entrar a los dos ve un enlace para pasar al otro. Quien no puede entrar a uno es
    enviado al suyo; nunca ve una pantalla a medias.
- **D7. «Familia»** es una sección de admin, y solo existe en la superficie `admin` de un club. Una
  cuenta que no es del personal ve solo esa sección; un director que además es tutor la ve junto a
  las suyas. Por cada hijo de ESTE club: ministerio, unidad y consejero; el estado de su membresía
  («Esperando tu autorización», «Esperando a la dirección», activa); avance por clase; asistencia
  de los últimos 90 días (presente, tarde, ausente, justificado y porcentaje); y puntos (total y por
  origen). No enseña marcas de uniforme o Biblia, ni cuotas, ni a otros miembros.
  **Conserva todo lo que el tutor hace hoy en `/panel`:** autorizar, retirar la autorización, el
  permiso de foto y los enlaces al portafolio y al perfil del menor. «Solo ver» significa que no
  hay trámites nuevos, no que se quite un derecho que ya tiene.
- **D8. El tutor deja de entrar «porque sí».** Hoy `siteAccess` deja pasar a toda cuenta
  PARENT_GUARDIAN en cualquier sitio de club. En un club con la superficie `admin` activa entra solo
  si es tutor de este club. En los demás clubes, como hoy.
- **D9. «Marca» para el director** en `Club › Marca` del panel, en toda dirección donde esté el
  panel (también `dash.adventist.club` y un club sin espacios): el editor que hoy está en la
  administración de la plataforma (marca, imágenes, vista previa). Dominios, solo lectura. El
  director no cambia `slug` ni `published`: despublicar apaga su propio sitio. El API lo impone.
- **D10. La mudanza no borra nada.** El panel guarda en el origen de la puerta copias, borradores
  y una cola de envíos, de una o varias cuentas. Cuando un club activa `admin`:
  - Un navegador que no tiene nada del panel guardado en la puerta pasa de `/dash/*` a `admin.` de
    inmediato.
  - Uno que sí tiene algo sigue usando el panel en la puerta, tal como hoy, con un aviso fijo: «Este
    panel se muda a admin.<club>. Envía o descarta lo pendiente para pasar». Lo pendiente se resuelve
    con las pantallas de hoy (enviar, corregir una hoja rechazada, descartar un borrador). Cuando a
    esa cuenta no le queda nada, se borra lo guardado como al cerrar sesión y pasa a `admin.`.
  - La mudanza nunca envía ni borra por su cuenta lo de otra cuenta del mismo teléfono: eso sigue
    las reglas de hoy al entrar o salir.
  - Lo decide el navegador (lo guardado solo se ve ahí), no el servidor. Retirar el panel de la
    puerta del todo queda para más adelante.
- **D11. Los nombres internos no cambian.** `/dash/*` sigue siendo el panel del personal y `(app)`
  la app del miembro; cambian las direcciones, no las carpetas. Quien lea el código debe saber que
  la superficie `dash` sirve `(app)` y la superficie `admin` sirve `/dash/*`: va escrito en la
  cabecera de `proxy.ts` y en `docs/ESTADO.md`.
- **D12. Dos apps instalables.** Cada espacio tiene su manifiesto, con `id` propio: admin se llama
  «<Club> · Administración» y dash lleva el nombre del club. La puerta conserva el suyo para que un
  icono ya instalado siga abriendo (y de ahí pase al espacio de la cuenta).

## Datos — migración `039_club_site_surface.sql` (aditiva e idempotente)

- `club_sites.surface varchar(10) NOT NULL DEFAULT 'door'`, con `CHECK (surface IN ('door','admin','dash'))`.
- `CHECK (surface = 'door' OR kind = 'custom')`: un sitio `platform` no tiene espacios.
- `CHECK (NOT is_primary OR surface = 'door')`: el principal siempre es una puerta.
- Índice único `(club_id, surface) WHERE surface <> 'door' AND status = 'active'`: como mucho un
  `admin` y un `dash` activos por club.
- Sin datos que migrar: todas las filas de hoy son `door`.
- El límite de sitios por club (`MAX_SITES = 5`) cuenta solo las puertas.

## Contrato del API (nombres fijos: la web depende de ellos)

Los códigos de error son la cadena tal cual: `{"detail": "<código>"}`. Las rutas llevan delante
`/api/v1`.

- **C1. `GET /sites/resolve`** añade tres campos:
  - `surface`: `"door" | "admin" | "dash"`, la de `requested_host`.
  - `surfaces`: `{"door": "<dominio principal>", "admin": "<host>" | null, "dash": "<host>" | null}`,
    solo filas activas.
  - `session_domain`: el dominio principal si el club tiene activa alguna fila `admin` o `dash` y su
    principal es `custom`; si no, `null`.
  - `is_canonical` es `true` para la fila activa de `admin` o `dash` (no se redirige al principal).
  - `host` sigue siendo el principal. `version` y el ETag cambian cuando cambian estos campos.
  - En una vista previa por `slug`: `surface: "door"`, `session_domain: null`.
- **C2. Dominios.** `POST /clubs/{id}/sites` acepta `surface` (por omisión `door`). La superficie
  se fija al crear y no cambia: para cambiarla se borra la fila y se crea otra. Sigue siendo solo
  MASTER_GC. Reglas nuevas:
  - 422 `club_site_surface_invalid`: valor desconocido, o `admin`/`dash` con `kind` distinto de `custom`.
  - 422 `club_site_surface_host`: el host no es `<una etiqueta>.<dominio principal activo>`, o el
    club no tiene principal activo.
  - 409 `club_site_surface_taken`: ya hay otra fila activa de esa superficie.
  - 409 `club_site_primary_in_use`: cambiar, desactivar o borrar (`DELETE /club-sites/{site_id}`)
    el principal mientras haya filas `admin` o `dash` activas. Primero se desactivan ellas.
  - 409 `club_site_domain_shared`: activar un espacio con un dominio de otro club, en cualquier
    estado, bajo el principal; o crear o activar un dominio bajo el principal de otro club que tenga
    algún espacio activo.
  - La lista de dominios (`GET /clubs/{id}/sites`) devuelve `surface` en cada fila.
- **C3. `X-Site-Host`.** Una dirección `admin` o `dash` activa cuenta como sitio de su club. Los
  correos siguen llevando al dominio principal (`canonical_host`).
- **C4. Marca.** `PATCH /clubs/{id}/brand` con `slug` o `published` de quien no es MASTER_GC ni
  administra la estructura del club: 403 `club_brand_field_forbidden`, sin cambiar nada. El resto de
  campos, como hoy.
- **C5. `GET /users/guardianships/my-children`:**
  - Un vínculo que no está APPROVED conserva las claves de siempre, pero sin datos del menor:
    `child_name`, `handle`, `child_age`, `club`, `membership_status` y `membership_id` van en `null`,
    `guardian_allows_avatar` en `false` y `pending_consents` vacío. Hoy un vínculo declarado y sin
    aprobar ya enseña nombre, edad y club del menor.
  - En los APPROVED, `club` y `membership_status` salen también de una membresía PENDING_CONSENT o
    PENDING_APPROVAL (hoy solo de la ACTIVE; si hay varias manda la ACTIVE, luego la
    PENDING_APPROVAL), y se añaden `unit {id, name} | null`, `counselor {id, name} | null` y
    `ministry {id, slug, name} | null`.
- **C6. `GET /users/{user_id}/attendance?club_id=&days=`** (por omisión 90, máximo 365). Entra quien
  pasa `can_view_portfolio`, tal como está hoy (entre otros, la propia persona y su tutor aprobado);
  no se le añade a nadie. El personal de un club solo lee la asistencia de su propio club, y quien
  administra la jerarquía, solo la de un club de su ámbito; fuera de eso, el mismo 404. Solo reuniones ya pasadas de ese club en las que la persona estaba en la
  lista. Devuelve `{"meetings": [{"meeting_id", "held_on", "title", "status"}], "totals":
  {"present", "late", "absent", "justified"}, "pct"}`; `status` es el valor guardado en la hoja:
  `PRESENT`, `LATE`, `ABSENT` o `JUSTIFIED`. Un club en el que la persona nunca estuvo en una lista
  da una historia vacía, no un error. A quien no
  pasa, 404 `user_not_found`, igual que si la cuenta no existiera: no se revela que un menor existe.
- **C7. `GET /users/{user_id}/xp`**: lo que hoy da `GET /profiles/me/xp` (total, nivel, por origen),
  sin la lista de premios. La misma puerta y el mismo 404 que C6.
- **C8.** Nada de C5–C7 abre datos a un tutor cuyo menor ya es mayor de edad: lo decide
  `can_view_portfolio`, que no cambia.

## Web

### Qué sitio es cada petición

- `ClubBrand` gana `surface`, `surfaces` y `sessionDomain`, leídos de C1. Sin ellos (un API
  anterior) valen `door`, `{door: host, admin: null, dash: null}` y `null`: todo como hoy.
- El tipo de sitio sigue siendo `club`. La cabecera interna `x-cq-site` lleva los tres campos; si no
  cabe, no se quitan (son pocos bytes y de ellos depende la sesión).
- En desarrollo: `admin.<slug>.localhost` y `dash.<slug>.localhost`. Ahí la marca se pide por
  `slug` (que el API contesta como puerta sin espacios) y la web pone ella la superficie, las tres
  direcciones y `<slug>.localhost` como dominio de sesión. Solo fuera de producción. La vista previa
  de un despliegue de prueba no tiene espacios.

### Rutas por superficie

`proxy.ts` solo decide por dirección, como hoy: no lee la sesión. Todo lo que depende de la cuenta
se decide donde la sesión ya se lee: el layout de `(app)`, el de `/dash` y el final del acceso.

- **`door`.** Sin sesión no cambia nada: lo público se ve y lo privado manda a entrar, como hoy.
  Con sesión y espacios activos, el layout reparte:
  - `/dash` y `/dash/*` → D10, que acaba en `https://<admin>/<resto sin /dash>`.
  - Pantallas de `(app)`, para quien entra a `dash`: la misma ruta en `dash.`.
  - Pantallas de `(app)`, para quien solo entra a `admin` por ser tutor: `/settings`, `/profile`,
    `/avisos` y `/portfolio/*`, la misma ruta en `admin.`; cualquier otra, `admin.` › «Familia».
  - Si el club no tiene activa la superficie de destino, la pantalla se sirve en la puerta como hoy.
- **`admin`.** El panel en la raíz, con el mecanismo de `dash.adventist.club` (`/reunion` se
  reescribe a `/dash/reunion`; `/dash/...` redirige 308 a la ruta limpia). La base del panel es `""`
  también cuando el sitio es `club` con `surface = admin`, y deja de decidirse solo por una lista
  fija de hosts. «Familia» es `/dash/familia`. Pasan tal cual las mismas rutas que en
  `dash.adventist.club`, menos `/eventos` y `/styleguide`, que un club no tiene.
- **`dash`.** La app del miembro en la raíz. `/` es el inicio del miembro (hoy `/panel`). `/dash/*`
  redirige a `admin.` si la cuenta entra ahí, y si no al inicio.
- En `admin.` y `dash.`, `/auth/*` redirige a la puerta conservando el regreso, y una pantalla
  privada sin sesión manda al acceso de la puerta.

### Sesión

- `cookieOptions` recibe el sitio. Con `sessionDomain` y un `Host` que es ese dominio o termina en
  `.<sessionDomain>`, las cookies `cq_at`, `cq_rt` y `cq_mfa` salen con `Domain=<sessionDomain>`. En
  cualquier otro caso, sin `domain`, como hoy. `cq_mfa` deja de escribirse con opciones sueltas.
- **Paso de la cookie vieja a la nueva.** En la puerta conviven la cookie de antes (sin `domain`) y
  la nueva con el mismo nombre. Toda respuesta que escribe o borra una cookie de sesión en un sitio
  con `sessionDomain` manda también el borrado de la variante sin `domain`. Una sesión abierta antes
  del cambio se convierte en la primera comprobación de sesión; si no se puede, la persona entra una
  vez más: se acepta.
- Cerrar sesión borra las dos variantes. Los otros dos orígenes borran lo que guardaron sin señal en
  su siguiente comprobación de sesión, que ya existe.
- **Al volver atrás.** Si un club desactiva sus espacios, las cookies con `Domain` ya entregadas
  siguen llegando. Por eso, en la puerta de un dominio propio, toda escritura o borrado de una
  cookie de sesión borra también la variante `Domain=<dominio principal>`, haya o no
  `sessionDomain`. Así nunca quedan dos sesiones con el mismo nombre ni una que no se pueda cerrar.
- La comprobación de origen no cambia: cada dirección envía a su propio origen.
- `safeReturnTo` acepta además las direcciones de `surfaces` del sitio actual. `next` sigue siendo
  solo relativo; para volver a otro espacio se usa `return_to` con esa regla.
- Tras entrar, el destino por omisión sigue siendo `/panel`. En una puerta con espacios, `/panel`
  reparte a cada cuenta según `landingSurface`; así no cambia ninguna de las pantallas de acceso.

### Admin

- `dashAccess` gana el rol `guardian`, con la única sección «Familia», solo en la superficie
  `admin` de un club. El personal que además es tutor de este club ve «Familia» añadida a sus
  secciones. Si la cuenta es tutora se pregunta solo cuando hace falta (no es del personal, o se va
  a pintar el menú del panel), no en cada navegación.
- **Familia** (`/dash/familia`): una tarjeta por hijo con lo de D7. Sin hijos en este club no hay
  sección. Los estados vacíos lo dicen claro («Aún no hay reuniones registradas»). Textos en
  español fijo, como el resto del panel. El bloque de tutor de `/panel` se queda donde está para
  los sitios sin espacios.
- Una cuenta que solo es tutora abre en `admin.` sus pantallas de cuenta (`/settings`, `/profile`,
  `/avisos`) y el portafolio de su hijo (`/portfolio/<id>`), que el API ya le deja leer.
- **Club › Marca** para CLUB_DIRECTOR, en toda dirección del panel: `ClubSiteEditor` sin el
  selector de club, con «Dominios» en solo lectura (host, superficie, estado) y sin `slug` ni
  «Publicar».
- «Volver a la app» lleva a `dash.` del mismo club y no a `conquistadores.app`, y solo se enseña a
  quien puede entrar ahí. En la app del miembro, el personal ve «Administración».

### Dash

- El menú de siempre de la app del miembro (sin «Clubes», ya oculto). El inicio enseña club,
  ministerio, unidad y consejero (de `GET /memberships/me`).
- Lo demás, las pantallas de hoy. Lo nuevo llega con los sprints siguientes.

### Sin señal e instalación

- El worker del panel funciona en `admin.<club>` como en `dash.adventist.club`. Hoy sabe por una
  lista fija si el panel está en la raíz: tiene que saberlo también ahí.
- Manifiestos de D12. Pantalla de mudanza de D10.

## Seguridad

- El dominio de la sesión viene del API (D3) y la web lo comprueba contra el `Host` antes de usarlo.
  Un sitio `platform` nunca tiene `session_domain`.
- Las cuentas de administración de la plataforma siguen sin sesión en dominios de club.
- Riesgo que queda: un subdominio del club apuntado a un tercero recibe la sesión de las cuentas de
  ese club. Va en la lista de alta de un club, como condición, y en `docs/ESTADO.md`.
- C5 cierra una fuga que ya existía (datos de un menor ante un vínculo sin aprobar).
- Un tutor solo lee a menores con vínculo APPROVED; «Familia» filtra además por el club del sitio.
- `return_to` solo a direcciones activas del mismo club.

## Orden de publicación

1. Migración 039 (aditiva; el API de hoy la ignora).
2. API. La web de hoy ignora los campos nuevos.
3. Web. Sin filas `admin` o `dash` activas, ningún club cambia.
4. Para el club de prueba, a mano: `admin.` y `dash.` en Vercel y en DNS; crear las dos filas;
   activarlas. Desde ahí la puerta reparte.

Para volver atrás: desactivar las dos filas. `session_domain` pasa a `null` y la puerta vuelve a
servirlo todo. La sesión compartida deja de valer en cuanto la puerta la toca (ver «Al volver
atrás»); como mucho, cada persona entra una vez más. Antes, confirmar con el personal que nada queda
pendiente en `admin.`: sin su fila activa esa dirección responde 404, y una lista guardada allí sin
enviar no se puede enviar ni ver hasta que se reactive.

## Lo que queda al constructor

- Cómo sabe el worker que está en la raíz, y cómo se parten los manifiestos.
- La forma exacta de borrar la cookie sin `domain` (dos `Set-Cookie` con el mismo nombre).
- Si «Familia» junta sus lecturas en el servidor o en el cliente, y su maqueta.
- Si `Domain=<slug>.localhost` funciona en los navegadores de desarrollo; si no, cómo se prueba.
- Los nombres de componentes, pruebas y textos.
- La lista de alta de un club con espacios en `docs/ESTADO.md`.
