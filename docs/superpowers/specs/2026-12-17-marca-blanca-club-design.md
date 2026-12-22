# Marca blanca por club — diseño

Fecha: 2026-12-17 · Estado: **v2 aprobada por el propietario el 2026-12-18**

Planes de la etapa 1: `docs/superpowers/plans/2026-12-18-marca-blanca-backend.md` (repositorio del
API) y `docs/superpowers/plans/2026-12-18-marca-blanca-web.md` (este repositorio).

Cambios de la v2 (pedido del propietario, 2026-12-17): la marca y los dominios de cada club viven
**en el backend desde el primer día**. Mahanaim es el primer club, no un caso especial: en dos o
tres meses entran más clubes y todos se actualizan a la vez.

## Intención

Vender el sistema a otros clubes. Cada club tiene que vivirlo como **su** producto: su nombre, su
logo, sus colores, su dirección web, su icono en el teléfono. El primer club es **Mahanaim**, que
además nos ayuda a afinar la experiencia de uso.

Decisiones del propietario:

- **Marca blanca total**, no solo «marca dentro del sistema».
- **Backend listo para muchos clubes desde ya.** Dar de alta el segundo club no puede pedir
  código nuevo.
- **Un solo sistema.** Una mejora llega a todos los clubes al publicarse.

## Qué significa «total»

En el sitio de un club, una persona (director, consejero, conquistador, padre o visitante):

1. Entra por la dirección del club (su dominio propio).
2. Ve el nombre, logo, colores, tipografía y foto de portada del club en la portada pública, en el
   acceso (entrar, crear cuenta, recuperar contraseña), en el panel de la directiva y en su cuenta.
3. Al instalar la app en el teléfono, el icono y el nombre son los del club.
4. Al compartir un enlace, la vista previa muestra el club.
5. Recibe correos a nombre del club, con su logo y con enlaces a su dirección.
6. Imprime certificados y documentos del club con su marca.
7. No encuentra «adventist.club» ni «conquistadores.app» en ningún sitio, salvo las excepciones de
   abajo.

## Metas

- Un club nuevo se da de alta con datos (marca + dominio), sin tocar código ni desplegar.
- Una sola app y un solo API para todos los clubes.
- Cualquier color que elija un club sigue siendo legible en claro y en oscuro (AA, 4.5:1).
- Lo que se haga para Mahanaim es exactamente lo que usará el club número dos.

## Fuera de alcance (por ahora)

- Cambiar la maqueta, los componentes o los radios por club: la marca cambia identidad (logo,
  color, tipografía, portada, icono, textos), no la estructura.
- Tipografías subidas por el club: se elige de una lista corta.
- Una app nativa por club en las tiendas.
- Facturación y planes de venta.

## Lo que NO debe pasar (aunque técnicamente funcione)

- Que un color de marca deje texto ilegible o botones sin contraste.
- Que un dominio que no es de un club dado de alta muestre un acceso con marca de alguien.
- Que la marca del club tape los emblemas oficiales de Conquistadores, Aventureros o Guías
  Mayores donde el contenido es del ministerio (clases, especialidades, investidura).
- Que se oculte quién trata los datos de menores (ver «Excepciones»).
- Que un club vea o pise datos de otro por compartir sistema.
- Que el sitio de un club se quede sin servicio, o con la marca de la plataforma, porque el API
  tardó o falló un momento.

## Excepciones a «ninguna mención»

1. **Aviso de privacidad y consentimiento del tutor.** Se tratan datos de menores: el texto legal
   tiene que decir quién opera el servicio. En el sitio del club, la cara es el club, y el cuerpo
   del aviso nombra al operador una vez. Hoy `lib/legal.ts` aún tiene `LEGAL_ENTITY` sin rellenar.
2. **Dirección del remitente de los correos, al principio.** El nombre visible será el del club;
   la dirección técnica seguirá siendo la de la plataforma (`EMAIL_FROM`) hasta que el club
   conecte su propio dominio de envío (etapa 3).
3. **Emblemas y nombres oficiales del ministerio** en el contenido del currículo.

## Cómo funciona hoy (lo que condiciona el diseño)

**App web** (`conquistadores-app`, Next.js)

- **Sesiones por sitio.** La sesión va en cookies propias del dominio (`cq_at`, `cq_rt`,
  HttpOnly, SameSite=Lax, sin `domain`; `lib/api/server.ts`) y la app habla con el API a través
  de `/api/v1/[...path]`. No hay acceso con Google ni llaves de acceso. Iniciar sesión en el
  dominio de un club funciona con lo que ya existe. (Corrige `docs/dash/sprints.md`, Sprint 4.)
- **Una app, varios dominios.** `proxy.ts` decide por dominio (admin, eventos, dash,
  aventureros.app) con listas fijas. `app/manifest.ts` y los metadatos ya cambian por dominio.
- **Temas.** `data-ministry-theme` cambia cuatro variables: `--ministry-accent`,
  `--brand-gradient`, `--shadow-brand`, `--data-accent`.
- **Color con contraste seguro.** `lib/events-brand.ts` (probado).
- **Nombre de la plataforma escrito a mano** en unos 30 archivos.
- **El proxy `/api/v1` ya comprueba el origen** en lo que cambia datos (`sameOrigin` en
  `lib/api/server.ts`: si llega `Origin`, debe ser el del propio sitio). No mira `Sec-Fetch-Site`.
  (Corregido el 2026-12-18 al releer el código; la v2 decía que no lo comprobaba.)

**API** (`michstudio-cloud/adventist.club`, carpeta `backend/`; FastAPI, PostgreSQL en Neon,
desplegado en Render; clonado el 2026-12-18 en `<repositorio del API>`)

- **Club** = fila de `organizations` con `type = "club"`. De marca solo tiene `logo_url`
  (`022_club_ministries.sql`), que cambian el director y la administración de su campo
  (`services/club_logo.py`): cuadrado ≤ 512 px, ≤ 300 KB, en el almacén público de medios, con el
  hash en el nombre para que cada logo nuevo sea una dirección nueva.
- **Marca de eventos** (`027_event_branding.sql`, `services/event_brand.py`): logo, color y
  acento por evento, colores `#RRGGBB` validados por el esquema. Es el patrón a seguir.
- **Correos** (`services/email.py`, Resend): un único remitente (`EMAIL_FROM`), una plantilla
  con el logo de la plataforma (`base_template`, `_brand_bar`) y enlaces a `settings.frontend_url`.
  Solo verificación y recuperación aceptan otro sitio, con `host: "events"` (`link_origin`).
- **Dominios propios del sistema**: `settings.own_hosts` (para validar a dónde puede volver un
  enlace) sale de variables de entorno.
- **Confianza entre la app y el API**: la app envía `X-Proxy-Auth` con `PROXY_SHARED_SECRET`; solo
  entonces el API cree cabeceras como la IP real del cliente.
- **Migraciones**: SQL numerado en `backend/migrations/` (la última en `main` es `034`; `032` y
  `033` están tomadas por ramas con PR abierto), anotadas en `schema_migrations`.
- **Llaves de acceso (passkeys)**: hay un PR abierto en el API (`feat/passkeys`, migración 032).
  Una llave de acceso queda atada a un dominio (`WEBAUTHN_RP_ID`), así que una creada en la
  plataforma no sirve en el dominio de un club. En la etapa 1 el sitio de un club entra con
  contraseña (y verificación en dos pasos); las llaves por sitio quedan para después.

## Enfoques considerados

**Dónde vive la marca blanca**

1. **Una sola app que reconoce el dominio — elegido.** Mismo patrón que aventureros.app y
   eventos. Un club es datos. Las mejoras llegan a todos a la vez (lo que pidió el propietario).
2. Una instalación por club. Aislamiento fuerte, pero cada club es un despliegue que mantener.
3. Solo tema dentro del panel compartido, sin dominio propio. El propietario pidió más.

**De dónde sale la marca**

- A. Fichero en la app por club. Rápido, pero cada club nuevo es un despliegue nuestro.
- **B. En el API desde el primer día — elegido por el propietario (v2).** Marca y dominios son
  datos del club. Dar de alta un club es crear filas, no desplegar.
- C. Contrato único con el fichero como primera fuente y el API después (la propuesta de la v1).
  Descartado: dejaba el backend para una segunda fase.

En la v2 el fichero solo sobrevive como **dato de prueba** para `/styleguide` y las pruebas.

## Diseño

### 1. Datos en el backend

Migración nueva `035_club_sites.sql` (número confirmado al clonar: 032 y 033 están tomadas).

**`club_brands`** — una fila por club (`club_id` es clave y referencia a `organizations`).

| Columna | Qué es |
|---|---|
| `slug` | Único, minúsculas y guiones. Identifica el sitio del club. |
| `display_name`, `short_name` | Nombre que se muestra (si falta, el del club) y el corto del icono instalado (≤ 12). |
| `color`, `accent` | `#RRGGBB`, validados como en eventos. `accent` opcional. |
| `font` | Clave de la lista corta (§5). |
| `scheme` | `auto`, `light` o `dark`. |
| `wordmark_url`, `icon_url`, `cover_url`, `share_image_url` | Imágenes en el almacén público de medios. El logo cuadrado sigue en `organizations.logo_url`. |
| `cover_alt`, `tagline`, `contact_email` | Textos. |
| `published` | Mientras sea falso, la marca existe pero ningún sitio la muestra. |
| `updated_at`, `updated_by` | Auditoría (y registro en `audit`, como el logo). |

**`club_sites`** — los dominios de un club (varios por club).

| Columna | Qué es |
|---|---|
| `host` | Único, en minúsculas, sin puerto. |
| `kind` | `custom` (dominio del club) o `platform` (dirección bajo un dominio nuestro). |
| `status` | `pending` → `active` → `disabled`. Solo `active` resuelve. |
| `is_primary` | Uno por club: el canónico. Los demás redirigen a él. |
| `created_by`, `activated_by`, fechas | Quién lo pidió y quién lo activó. |

Los nombres reservados (`www`, `admin`, `api`, `events`, `dash`, `media`, los dominios de la
plataforma) no se pueden registrar ni como `host` ni como `slug`.

### 2. Qué ofrece el API

**Público, sin sesión**

- `GET /api/v1/sites/resolve?host=…` → `ClubSiteOut` si el dominio está `active` y la marca
  `published`; si no, 404. Devuelve **solo marca**: id y nombre del club, ministerio, `slug`,
  dominio canónico y los campos de `club_brands` más `logo_url`. Nada de miembros, dirección ni
  reuniones (la decisión del 2026-09-24 de no publicar el directorio de clubes sigue en pie; la
  portada pública con datos del club es otro permiso, Sprint 3). Con límite de peticiones y
  `ETag`.

**Del club** (mismo permiso que el logo: director del club y administración de su campo)

- `GET /clubs/{id}/brand` y `PATCH /clubs/{id}/brand`.
- `POST` y `DELETE /media/clubs/{id}/brand/{icon|wordmark|cover|share}`: mismo patrón y límites
  que el logo; portada e imagen al compartir admiten rectángulo y más peso (límites al
  constructor).
- `GET /clubs/{id}/sites` para ver sus dominios y su estado.

**De la plataforma** (solo MASTER, en la primera etapa)

- `POST /clubs/{id}/sites`, `PATCH /club-sites/{id}` (activar, desactivar, marcar principal),
  `DELETE /club-sites/{id}`. Activar un dominio es un acto nuestro mientras conectar el dominio
  en Vercel sea manual; pasa a autoservicio en la etapa 2.

**El sitio de cada petición.** La app envía al API el dominio por el que llegó la persona en una
cabecera `X-Site-Host`, que el API solo cree si viene con `X-Proxy-Auth` (el secreto compartido
que ya existe). Con eso el API sabe, sin fiarse del navegador, en qué sitio está pasando cada
cosa.

### 3. Correos por sitio

- `link_origin` deja de depender de `host: "events"` como único caso: si la petición trae un
  sitio de club verificado, los enlaces van a `https://<dominio canónico del club>`.
- `base_template` acepta una marca: logo, nombre y color del club en lugar de los de la
  plataforma; pie sin nombre de la plataforma.
- Remitente: nombre visible = el del club; dirección = `EMAIL_FROM` (excepción 2).
- **Etapa 1**: los correos del acceso (verificar correo, recuperar contraseña, bienvenida,
  invitación al club, consentimiento del tutor). Sin esto el acceso en el dominio del club se
  rompe: el enlace llevaría a otro sitio, donde la sesión es otra.
- **Etapa 2**: el resto de avisos (progreso, horas, solicitudes…). Como no nacen de una petición
  con sitio, usan el dominio principal del club de quien recibe, si lo tiene.
- `settings.own_hosts` pasa a incluir los dominios `active` de `club_sites`, para que los enlaces
  de invitación puedan volver al sitio del club.

### 4. El sitio en la app web

- `lib/club-brand.ts` (puro, probado): el tipo `ClubBrand` (espejo de `ClubSiteOut`),
  `validateBrand` y `clubBrandVars` (§6).
- `lib/site.ts` (puro) + `lib/site-server.ts`: `siteFor(host)` devuelve `{ kind: "platform" |
  "ministry" | "events" | "admin" | "dash" | "club", brand? }`. Los dominios de la plataforma se
  reconocen con las listas de hoy, sin llamar al API. Cualquier otro dominio se pregunta al API.
- **Caché y fallos** (requisitos; la forma queda al constructor):
  - una respuesta vale como mucho 60 s; un 404 también se recuerda (menos tiempo);
  - si el API no responde, se usa la última marca buena de ese dominio;
  - si no hay ninguna, el dominio muestra una página neutra de «no disponible», **nunca** la
    plataforma ni otro club;
  - un cambio de marca se ve en un minuto sin desplegar.
- `getSite()` en servidor; `SiteProvider` / `useSite()` en cliente (como `DashBaseProvider`).
- La app añade `X-Site-Host` en su proxy `/api/v1` y en el puente de sesión.
- En desarrollo, `<slug>.localhost` actúa como el sitio de ese club (se resuelve por `slug`).
  En despliegues de prueba, nunca en producción, una variable de entorno puede hacer que el
  dominio de la vista previa actúe como el sitio de un club. No hay parámetro en la dirección ni
  cookie que cambie de sitio.

### 5. Tipografía

Lista corta (6 a 8) de familias servidas con `next/font`; cada clave fija títulos y texto. La
misma lista de claves la valida el API. La lista concreta queda al constructor: todas con acentos
y ñ, pesos 400–700.

### 6. El tema del club

`clubBrandVars(brand)` generaliza `brandVars` de eventos y devuelve, para claro y oscuro:

- `--ministry-accent`, `--data-accent`, `--ring`: el color principal, ajustado con `readableOn`
  para llegar a AA sobre la superficie de cada aspecto.
- `--brand-gradient`: del color principal al segundo color (o a una variante del principal).
- `--shadow-brand`: sombra teñida del color principal.
- Texto sobre relleno de marca: blanco o tinta, el que más contraste dé.

Se aplican en la raíz (`<html data-club="<slug>">`), así tiñen acceso, panel, cuenta y portada
sin tocar cada pantalla. Las superficies neutras **no** cambian. En un sitio de club el tema del
ministerio no se aplica como tema del sitio; sus emblemas siguen en su contenido.

### 7. Qué se ve en el dominio del club

| Dirección | Qué muestra |
|---|---|
| `/` | Portada del club: logo, portada, línea de presentación y «Entrar». La portada con datos del club (reuniones, contacto) llega con el Sprint 3. |
| `/auth/*`, `/join`, `/invitacion`, verificación y recuperación | Las pantallas de acceso de siempre, con la marca del club. |
| `/dash/*` | El panel de la directiva. |
| Rutas de la cuenta (portafolio, clases, especialidades, perfil…) | Las de siempre, con la marca del club. |
| `/privacidad`, `/terminos`, `/consentimiento-tutor` | Los textos legales, con el club como cara y el operador nombrado en el cuerpo. |
| `/admin`, `/eventos`, `/styleguide`, `/home` | No existen en el sitio de un club (404). |

**Club del sitio y club de la persona.** `GET memberships/me` da la membresía activa, y todo lo
del club se pide con su id en la dirección; el API autoriza por membresía. En un sitio de club, la
zona con sesión solo se muestra si el club activo de la persona es el del sitio. Si no, aviso
«Esta cuenta no es de <club>» con:

- «Cambiar a <club>», solo si ese club está entre los suyos: usa la preferencia de siempre, por
  acción explícita. La app **nunca** cambia el club activo sola.
- «Pedir unirme» (`requestToJoin`, ya existe) si el club acepta solicitudes; si no, se le indica
  pedir el enlace de invitación.
- «Salir».

**Ministerio e idioma.** El ministerio es el del club, con o sin sesión, y el selector de
ministerio no se muestra. El idioma sigue las reglas de hoy.

### 8. Quitar el nombre de la plataforma

- `siteName` depende del sitio: en un sitio de club, el nombre de la marca.
- Metadatos: título, descripción, imagen al compartir, iconos, color del navegador y dirección
  canónica salen de la marca.
- `app/manifest.ts`: nombre, nombre corto, iconos y colores del club. Los iconos 192, 512 y
  «maskable» los compone una ruta de la app a partir de `icon_url` (o de la inicial y el color si
  falta).
- `SiteMark` sustituye a `BrandLogo` donde este hace de marca del sitio (armazones, acceso,
  pie); `BrandLogo` queda para los emblemas del ministerio.
- Los mensajes de i18n que nombran la plataforma reciben el nombre del sitio como parámetro (es,
  en, pt). Una prueba recorre los mensajes y falla si alguno lo trae fijo; lleva una lista
  explícita de excepciones (los textos legales).
- Enlaces «volver a la app», compartir, `robots` y `sitemap` usan el dominio del sitio.
- Fuera de esto, y dicho: el aviso de privacidad (excepción 1) y nombres técnicos que la persona
  no ve (p. ej. el dominio del almacén de medios).

### 9. En los dominios compartidos

En `dash.adventist.club` (clubes sin dominio propio) el sitio sigue siendo la plataforma, pero
dentro del panel se aplican el logo y los colores del club activo, leídos de `GET
/clubs/{id}/brand`. Es el nivel «marca en el sistema», que sale del mismo tema.

### 10. Dar de alta un club (etapa 1)

1. El club existe y tiene director (flujo de hoy).
2. Se guarda su marca (`PATCH /clubs/{id}/brand` y las imágenes). En la etapa 1 lo hacemos
   nosotros desde `/admin` (pantalla «Sitios de clubes», solo MASTER); el editor del director
   llega en la etapa 2.
3. El club apunta su dominio a la app; nosotros lo añadimos al proyecto en Vercel.
4. Se registra el dominio (`POST /clubs/{id}/sites`) y se activa.
5. Se marca la marca como publicada. El sitio responde en menos de un minuto.

Ningún paso toca código ni pide desplegar.

### 11. Certificados y documentos (etapa 2)

Plantilla de club: logo y color del club, y el emblema oficial del ministerio donde corresponde.
Los certificados de especialidad e investidura conservan su diseño oficial.

### 12. Editor «Marca» y dominio en autoservicio (etapa 2)

En `dash › Club › Marca`, para el director: logo, icono, dos colores (con aviso de contraste,
como el editor de eventos), tipografía, aspecto por defecto, portada y línea de presentación,
con vista previa en vivo de acceso, panel, portada e icono instalado. «Dominio»: el director
escribe su dominio, ve los registros DNS que debe poner y el estado; el backend lo añade a Vercel
y lo activa al verificarse (la llave de Vercel vive en el backend).

### 13. Seguridad

- Solo los dominios `active` resuelven a un club; activar es acto de la plataforma (etapa 1) o
  resultado de una verificación de DNS (etapa 2).
- `X-Site-Host` solo se cree con el secreto compartido; desde un navegador no vale.
- Cookies de sesión sin `domain`: la sesión de un sitio no vale en otro. Se mantiene.
- `safeNext` se mantiene en todo destino tras el acceso.
- El proxy `/api/v1` ya rechaza lo que cambia datos si hay `Origin` y no es el del propio sitio;
  se añade el rechazo cuando `Sec-Fetch-Site` es `cross-site`. Sin esas cabeceras se deja pasar
  (clientes que no son navegador no llevan las cookies). Se comprueba con la cola sin conexión de
  eventos antes de darlo por bueno.
- Al desactivar un dominio deja de resolver y sus sesiones quedan sin efecto.
- Imágenes de marca: solo del almacén de medios del sistema; el API rechaza otras direcciones,
  como ya hace con el logo de eventos. Los SVG de clubes no se incrustan en línea.
- La resolución pública no revela qué clubes existen más allá de los que ya tienen sitio público.

## Correcciones tras la revisión de seguridad del backend (2026-12-22)

Al construir el backend, la revisión encontró un riesgo que este diseño no había tratado: **el
dominio de un club lo controla el club** (su DNS), o quien lo compre si caduca. Todo secreto que el
sistema mande a ese dominio puede acabar en manos de quien lo controle. De ahí salen estas reglas,
que mandan sobre lo dicho más arriba:

1. **Recuperar contraseña** (cambia §3): el enlace va al dominio del club solo si la cuenta es
   miembro activo de ese club y no tiene ningún rol de administración (zona, asociación, unión,
   división, MASTER). En cualquier otro caso, el correo y el enlace son los de la plataforma.
2. **Consentimiento del tutor** (cambia §3 y §7): el correo y el enlace son **siempre los de la
   plataforma**. Ese enlace da tutela sobre un menor y el club es la otra parte, no el dueño.
   Decisión provisional de quien construye; el propietario puede revisarla.
3. **Invitaciones de organización** (cambia §3): un enlace de invitación solo puede volver al
   dominio de un club si la invitación es de ese mismo club.
4. **Imágenes de marca**: se guardan sin metadatos (una foto de portada no publica dónde se tomó).
5. **Sesiones al desactivar un dominio** (§13): **no está hecho**. Las sesiones no se pueden
   invalidar hoy una a una; queda como decisión del propietario antes del segundo club.
6. **Riesgo que permanece**: quien controla el dominio de un club puede suplantar ese sitio y
   capturar contraseñas y sesiones de quien entre ahí. Por eso: las cuentas de administración de la
   plataforma no deben iniciar sesión en el sitio de un club (propuesto para la app web); un
   dominio se desactiva el día que cambia de manos o deja de apuntar a la app; y vigilar eso de
   forma automática es parte de la etapa 2.

## Etapas

| Etapa | Qué entrega | Dónde se trabaja |
|---|---|---|
| **1 · Base para todos + Mahanaim** | Tablas y API de marca y dominios; resolución pública; correos del acceso por sitio; sitio por dominio en la app; tema; acceso, panel, cuenta, icono instalable y metadatos con la marca; sin nombre de la plataforma; portada simple; comprobación de origen. Mahanaim dado de alta por el flujo del §10. | API y app web |
| **2 · Autoservicio** | Editor «Marca», dominio en autoservicio (Vercel desde el backend), resto de correos, plantilla de certificado del club. Debe estar antes del segundo club de pago. | API y app web |
| **3 · Remate** | Dominio de envío de correo propio por club; textos legales por club. | API; revisión legal |

La etapa 1 se construye en este orden: backend primero (migración, API, correos, pruebas), luego
la app contra ese API. Son dos repositorios y dos PR que se publican en ese orden: el API nuevo
no rompe la app de hoy, y la app nueva necesita el API nuevo.

## Cómo se comprueba

- **API** (`pytest`): validación de marca y dominios, permisos (director sí, secretario no,
  MASTER para dominios), nombres reservados, resolución (activo y publicado → 200; cualquier otro
  caso → 404), `X-Site-Host` ignorado sin el secreto, enlaces de correo al dominio del club,
  plantilla con marca.
- **App** (`node --test`): variables del tema con contraste ≥ 4.5 para colores difíciles
  (amarillo, blanco, negro, gris medio) en claro y oscuro; `siteFor` con dominios de plataforma,
  de club y desconocidos; reglas de caché y de fallo; mensajes sin nombre fijo.
- `/styleguide`: acceso, armazón del panel e icono con dos marcas de muestra muy distintas.
- De punta a punta, con el API en local y un club de prueba: portada, acceso, recuperación de
  contraseña con enlace al dominio del club, manifiesto, metadatos, `/admin` y `/eventos` en 404.
- Con cuentas reales de Mahanaim: lo que pide su dominio y su correo.

## Queda al constructor

- Nombres exactos de archivos, componentes y rutas más allá de los citados.
- La lista concreta de tipografías.
- Límites de tamaño de portada e imagen al compartir.
- Cómo se compone la imagen al compartir cuando el club no sube una.
- Forma de la caché de resolución, cumpliendo los requisitos del §4.

## Decisiones tomadas por quien escribe (revisables)

1. La marca cambia identidad, no maqueta ni superficies neutras.
2. `/dash` es la dirección del panel también en el dominio del club.
3. Quien entra al sitio de un club sin ser de ese club ve un aviso; la app no le cambia el club
   activo por su cuenta.
4. Los emblemas oficiales del ministerio no se sustituyen.
5. En un sitio de club el ministerio es el del club y no hay selector de ministerio.
6. La marca va en una tabla propia (`club_brands`), no en más columnas de `organizations`.
7. En la etapa 1 los dominios los activa la plataforma; el autoservicio es la etapa 2.
8. En la etapa 1 la marca de Mahanaim la cargamos nosotros; el editor del director es la etapa 2.
9. La resolución pública devuelve solo marca, no datos del club.
10. La comprobación de origen deja pasar peticiones sin cabeceras de navegador.
11. Esto va antes que «hoja completa» (Sprint 2 actual).

## Pendiente del propietario

1. ~~Visto bueno para clonar el repositorio del API~~ — hecho el 2026-12-18.
2. ¿Mahanaim tiene dominio propio? Si no: comprar uno.
3. Marca de Mahanaim: logo, colores, y cómo se escribe el nombre (¿«Mahanaim» o «Mahanahim»?).
4. Nombre legal del operador para el aviso de privacidad (`LEGAL_ENTITY` sigue sin rellenar).
5. ¿Vale que al principio la dirección técnica de los correos siga siendo la de la plataforma?
