# Carpeta de la clase — diseño (30 dic 2026)

Primer sprint de la serie para cerrar los huecos de la visión (`docs/dash/sprints.md`, V1). **Aprobado por el propietario el 30 de
diciembre de 2026** con tres reglas para toda la serie: todo archivo pasa por R2, cuidar lo que ve cada rol, y que
todo se actualice en tiempo real (D6 a D8).

## Para qué

El propietario lo dijo así el 30 de diciembre de 2026: cada requisito se sigue haciendo en el libro físico, pero en la
cuenta se arma la carpeta digital; el consejero va marcando lo que el niño cumple; y al terminar se descarga toda la
carpeta en un PDF para imprimirla y tenerla como evidencia.

Un conquistador de la clase de Amigo abre su clase, escribe su respuesta a un requisito y sube la foto de lo que
hizo. Su consejero la ve, la firma o se la devuelve con una observación. El papá la mira desde «Familia». El día de
la investidura, cualquiera de los tres descarga la carpeta entera.

## Lo que hay hoy (leído del código el 30 dic 2026)

- Una clase es una inscripción del portafolio (`honor_enrollments.program_id`). Cada requisito ya admite una
  respuesta de hasta 2 000 caracteres (`member_note`) y hasta seis evidencias: fotos de 10 MB o PDF de 20 MB. Las
  fotos se recodifican en el navegador, sin ubicación ni datos de la cámara.
- El miembro contesta y sube en `/clases/[id]`. La dirección y los instructores del club leen y dictaminan en
  `/portfolio/enrollments/[id]`: completo, incompleto con observación, o reabrir.
- **El consejero firma pero no lee.** La firma en bloque (`POST /clubs/{club}/classes/{program}/sign`) le deja
  marcar completo un requisito de un miembro de su unidad. Abrir la inscripción le responde 403: no ve respuestas ni
  fotos, no puede devolver un requisito y no tiene lista de pendientes.
- El tutor con consentimiento aprobado lee el portafolio entero de su hijo, fotos incluidas.
- Las «carpetas» del portafolio (`GET /portfolio/albums`, `/portfolio/albums`) solo listan especialidades: la consulta
  une con la especialidad y una clase no tiene.
- El API genera PDF con ReportLab: certificados, pases de evento y la ficha de una especialidad
  (`services/honor_sheet.py`, con ajuste de texto, paginado y QR). No hay PDF de una inscripción.
- El almacén privado (`services/private_storage.py`) firma direcciones de subida y de lectura, pero el servidor nunca
  descarga un archivo.
- Nada de esto se ha visto con una sesión iniciada en producción, y subir una foto desde un teléfono real sigue sin
  comprobar.

## Metas, lo que no es meta y lo que sería un fracaso

**Metas**

1. El consejero de una unidad lee la carpeta de clase de sus miembros y dictamina cada requisito.
2. La carpeta de una clase se descarga en un PDF que se puede imprimir.
3. La clase aparece entre las carpetas del miembro, junto a sus especialidades.

**No es meta**

- Vídeo, el álbum compartido de una actividad (V3) y la agenda (V2).
- Que el consejero revise especialidades: eso sigue siendo de la dirección y de los instructores.
- Avisos nuevos al tutor (V4).
- El PDF con la marca de cada club, o el PDF de una especialidad (su prueba es el certificado).
- Firmar sin señal.

**Sería un fracaso**

- Que un consejero vea la carpeta de un miembro de otra unidad, o el resto del portafolio de uno de la suya.
- Un PDF con fotos de menores que se pueda abrir con un enlace, sin sesión.
- Que el consejero pueda firmar su propia carpeta, o la de un menor sin tener vigente la carta de su iglesia.

## Caminos considerados

**Quién lee y dictamina**

1. **El consejero, solo sobre las clases de su unidad (elegido).** Es lo que la firma en bloque ya le permite, más
   leer y devolver. No abre nada más.
2. Meter al consejero entre los revisores del club. Más corto, pero le abre las especialidades y a todos los
   miembros del club, no solo a su unidad.
3. Dejarlo como está y que lea la dirección. No cumple lo pedido: quien acompaña al niño es su consejero.

**Cómo sale el PDF**

1. **Lo arma el servidor con ReportLab (elegido).** Un archivo de verdad, igual en cualquier teléfono, con la base
   de la ficha de especialidad. Pide que el servidor descargue las fotos del almacén privado.
2. Una página para imprimir desde el navegador. Sin trabajo en el API, pero en un teléfono depende del diálogo de
   impresión y las direcciones de las fotos caducan a los 15 minutos.
3. Una biblioteca de PDF en el navegador. Una dependencia grande nueva para lo mismo.

## Decisiones

### D1 · El alcance del consejero

Una sola función nueva decide, junto a `can_bulk_sign` y con sus mismas condiciones: la inscripción es de una clase
(`program_id`) en modo `CLUB`; el miembro está hoy en una unidad que el consejero dirige (`led_unit_ids`); no es su
propia inscripción; si el miembro es menor, el consejero puede tratar con menores (`may_handle_minors`); y el miembro
cae dentro de su alcance de ministerio (`_covers_member`).

Con eso el consejero puede, sobre esa inscripción y solo esa:

- leer el detalle, la lista de evidencias y la dirección firmada de cada una;
- dictaminar un requisito: completo, o incompleto con observación obligatoria;
- reabrir un requisito completo **solo si lo firmó él**. Lo que firmó la dirección o un instructor, y lo que se
  cumplió solo (con una especialidad, con otra clase o con horas), no lo reabre: hoy cualquier revisor del club
  reabre la firma de otro, y reabrir uno automático rompe su enlace para siempre;
- ver sus pendientes en la cola de revisión, que para él solo trae clases de sus unidades;
- descargar el PDF (D2).

No puede investir, ni emitir, ni leer `GET /portfolio/{user}` (el portafolio entero), ni las carpetas de
especialidades del miembro. `CLUB_REVIEW_ROLES` y `MEMBER_VIEW_ROLES` no cambian.

Cuando un miembro envía un requisito de su clase, al consejero de su unidad le llega un aviso en la campana, sin
correo. El aviso cuenta solo lo de sus unidades y lleva a la carpeta de ese miembro. El correo «Por revisar» de la
dirección, su cuenta y su tope de uno cada 12 horas no cambian.

### D2 · La carpeta en PDF

`GET /api/v1/portfolio/enrollments/{id}/folder.pdf`, con `locale` opcional y `photos=0` para la versión sin fotos.
Lo abre quien puede leer la inscripción: el miembro, su tutor con consentimiento, la dirección, los instructores, el
consejero de D1 y la jerarquía. Solo para inscripciones de clase; una de especialidad responde 404.

Contenido, en tamaño carta y en vertical:

- **Portada:** club, nombre del miembro, clase y ministerio, unidad, fecha de inicio, avance («18 de 24»), fecha de
  investidura si la hay y fecha en que se generó.
- **Por cada sección**, su título, y por cada requisito:
  - el rótulo y el enunciado;
  - el estado, y si está completo, quién lo firmó y cuándo;
  - la respuesta del miembro;
  - la observación de quien revisó, si quedó incompleto;
  - las fotos, hasta tres por renglón, con su descripción, fecha y lugar;
  - un PDF adjunto se nombra, no se incrusta;
  - un requisito de horas enseña las horas aprobadas; uno cumplido con una especialidad u otra clase, con cuál.
- **Pie:** número de página y «adventist.club».

El servidor descarga cada foto del almacén privado con una función nueva (`private_storage`), la reduce a 1 000 px
de lado mayor y la guarda como JPEG dentro del PDF. Una foto que no se pueda leer deja un recuadro con «No se pudo
cargar la foto» y el PDF sale igual. Tope: 200 fotos por carpeta; pasado el tope, las demás se cuentan sin imagen.

Una foto demasiado grande para la memoria del servidor también deja su recuadro: el tope se mide por formato
(un WebP o un PNG pesan mucho más al abrirse que un JPEG) y se comprueba antes de abrirla. La web ya reduce cada
foto a 2 000 px de lado mayor, así que ninguna foto subida desde la app lo alcanza.

El PDF se arma en la misma petición y no se guarda en ningún sitio: no hay archivos de fotos de menores esperando en
el servidor. Si al medirlo no cabe en el tiempo de una respuesta, se baja el número de fotos por requisito dentro del
PDF (las tres primeras, y «2 más en la plataforma»); no se prepara aparte.

La respuesta lleva `Cache-Control: no-store` y el nombre `carpeta-<clase>-<nombre>.pdf`. Límite de 10 descargas por
persona y hora.

### D3 · La clase entre las carpetas

`GET /portfolio/albums?include=classes` añade las inscripciones de clase. Cada carpeta dice de qué tipo es (`kind`:
`honor` o `class`); la de clase trae `program` (nombre y ministerio) y `honor` vacío. **Sin el parámetro la respuesta
es la de hoy:** la web publicada lee `honor` sin comprobar que exista, y una carpeta de clase la rompería. En la web
nueva las clases van primero.

### D4 · La web

- **Miembro:** `/clases/[id]` gana una cabecera «Mi carpeta» con el avance y «Descargar en PDF». `/portfolio/albums`
  enseña las carpetas de clase.
- **Consejero:** en su pantalla «Clase», cada miembro abre su carpeta en `/portfolio/enrollments/[id]`, que ya
  pinta el dictamen según los permisos que manda el API. Su portada gana la lista «Por revisar».
- **Tutor:** en «Familia», la tarjeta de cada hijo gana «Carpeta de <clase>», en lectura, con la descarga.
- La descarga pasa por el proxy con sesión, que ya deja pasar archivos con su nombre.

### D5 · Sin migración

Nada de esto pide tablas ni columnas nuevas.

### D6 · Tiempo real

Un canal único para toda la plataforma, que V1 estrena con la carpeta.

- **Cómo se conecta.** La web pide por su proxy, con sesión, `POST /api/v1/live/ticket`: un pase firmado que dura
  60 segundos. Con él abre `GET /api/v1/live/stream?ticket=…` directamente contra el API (eventos enviados por el
  servidor, SSE). El pase va en la dirección porque esa conexión no lleva cookies; no sirve para nada más y abre
  una sola conexión: cada reconexión pide otro.
- **A quién llega cada cosa.** El servidor, no el cliente, decide los temas de cada conexión al abrirla:
  `user:<id>` propio; `user:<id>` de cada hijo menor con consentimiento aprobado; `unit:<id>` de las unidades que
  dirige como consejero; `club:<id>` si es dirección o instructor en regla de ese club.
- **Qué viaja.** Solo «algo cambió»: `{"kind": "enrollment", "id": "<inscripción>"}`. Nunca nombres, respuestas ni
  fotos. Al recibirlo, la pantalla vuelve a pedir lo suyo por la vía de siempre, y ahí se aplican los permisos.
- **Qué lo dispara en V1.** Guardar o enviar una respuesta, subir o quitar una evidencia, un dictamen, la firma en
  bloque y la investidura. Se publica después de confirmar la transacción, a `user:<dueño>`, a `unit:<su unidad>`
  y a `club:<su club>`.
- **Vida de la conexión.** Un latido cada 20 segundos; el servidor la cierra a los 10 minutos y la web vuelve a
  pedir pase, con lo que los temas se recalculan. Cinco conexiones por persona como mucho.
- **Si el canal falla,** la web vuelve a pedir al recuperar el foco y cada 30 segundos mientras la pantalla está
  visible. Nada depende del canal para ser correcto.
- **Límite conocido.** El reparto vive en la memoria del proceso del API, que hoy es uno solo (plan gratuito de
  Render, un proceso de uvicorn). Con más de una instancia hay que pasarlo a un repartidor compartido; queda escrito
  en el estado del API.

### D7 · Todo archivo pasa por R2

Las fotos y los PDF de la carpeta ya viven en el almacén privado de R2 y se leen con dirección firmada. El PDF de la
carpeta se arma leyendo de R2 y no se guarda. Las fotos de las lecciones y los logos ya usan el almacén público de
R2. V1 no añade ningún otro sitio donde guardar archivos.

### D8 · Qué ve cada rol

| Rol | Lee la carpeta de clase | Dictamina | Inviste | PDF | Avisos en vivo |
| --- | --- | --- | --- | --- | --- |
| El miembro | La suya | No | No | La suya | Su carpeta |
| Tutor con consentimiento, hijo menor | La de su hijo | No | No | La de su hijo | La de su hijo |
| Consejero | Las de sus unidades | Sí; reabre solo lo que firmó | No | Sí | Sus unidades |
| Instructor del club, verificado | Las del club | Sí | No | Sí | El club |
| Dirección (según su ministerio) | Las de su alcance | Sí | Sí | Sí | El club |
| Secretaría | No | No | No | No | No |
| Asociación y jerarquía | Como hoy | Como hoy | Como hoy | Si puede leerla | No |
| Otro miembro, o sin sesión | No | No | No | No | No |

«Consejero» es quien dirige la unidad, tenga el cargo que tenga, igual que en la firma en bloque de hoy: una
secretaria que dirige una unidad lee y dictamina las carpetas de esa unidad. Las filas «como hoy» no cambian en este
sprint. Cada fila tiene su prueba en el API: lo que se permite y lo que se
niega.

## Contrato entre el API y la web

Los nombres de este apartado son los que usan los dos planes. Lo que no se nombra aquí no cambia.

- `GET /api/v1/portfolio/enrollments/{id}`, la lista de evidencias y la dirección firmada de una evidencia: también
  para el consejero de D1. `permissions` llega como hoy (`is_owner`, `can_review`, `can_issue`) y gana
  `can_view_portfolio`: si quien mira puede abrir el portafolio entero de esa persona. Para el consejero:
  `can_review` cierto, `can_issue` y `can_view_portfolio` falsos. Cada requisito gana `can_reopen`: si quien mira
  puede reabrirlo. La web enseña «Reabrir» y «Ver portafolio» solo con esos dos campos en cierto; si el API no los
  manda, hace lo de hoy.
- `POST /api/v1/portfolio/enrollments/{id}/requirements/{position}/review`: también para el consejero de D1. Reabrir
  lo que no firmó él, o un requisito cumplido solo, responde 403 con el código `reopen_not_allowed`.
- `GET /api/v1/portfolio/review/queue`: para el consejero, solo clases de sus unidades.
- `GET /api/v1/clubs/{club}/classes/{program}/matrix`: cada miembro gana `can_open_folder`: si quien mira puede
  abrir la carpeta de ESE miembro. La web enlaza la carpeta solo con ese campo en cierto; si el API no lo manda, no
  enlaza. Una cuenta puede dirigir una unidad y ver la matriz del club entero (una secretaria, por ejemplo): el
  permiso es por miembro, no por cuenta.
- `GET /api/v1/portfolio/albums?include=classes`: cada carpeta gana `kind` (`"honor"` o `"class"`) y `program`
  (`{id, slug, name, ministry, image_url}` o `null`); en una de clase `honor` es `null`. Sin `include`, la respuesta de hoy, sin
  campos nuevos obligatorios.
- `GET /api/v1/portfolio/enrollments/{id}/folder.pdf?locale=es&photos=1`: `application/pdf` con
  `Content-Disposition: attachment`. 404 `folder_not_available` si la inscripción es de una especialidad; 429 al
  pasar el límite. 503 `folder_busy` con `Retry-After` si el servidor está armando otra carpeta o esa persona ya
  tiene una en curso: la web dice «inténtalo en un momento».
- `POST /api/v1/live/ticket` (con sesión): `{"ticket": "…", "expires_in": 60, "stream_url": "https://…/api/v1/live/stream"}`.
- `GET /api/v1/live/stream?ticket=…` (sin cookies ni cabecera de sesión; `Access-Control-Allow-Origin: *`):
  `text/event-stream`. Cada cambio es `event: change` con `data: {"kind":"enrollment","id":"<uuid>"}`. Latido
  `: ping` cada 20 segundos. A los 10 minutos, `event: bye` con `data: {}` (sin línea de datos el navegador lo
  descarta) y cierre. 401 con un pase inválido, caducado o ya usado; 429
  `too_many_connections` a la sexta conexión de una persona.
- El aviso al consejero usa el tipo `PENDING_REVIEWS` que la web ya conoce, con enlace a
  `/portfolio/enrollments/<id>`.

## Lo que se deja a quien construye

- La maquetación del PDF, sobre las piezas de `services/honor_sheet.py`.
- Cuántas fotos se descargan a la vez y el tiempo máximo de cada una.
- Dónde va la lista «Por revisar» en la portada del consejero.
- Los textos de la interfaz, en español, inglés y portugués.

## Riesgos

- **El PDF tarda.** Una carpeta con muchas fotos puede pasar del tiempo que el servidor da a una respuesta. Se mide al
  construir con 60 fotos; la salida está en D2.
- **El almacén en producción:** si subir una foto falla en un teléfono real, este sprint no se puede dar por listo.
- **Memoria del servidor.** El plan gratuito de Render da poca memoria: el PDF trata las fotos de una en una.
- **El canal detrás de Cloudflare y Render.** Una conexión larga puede cortarse; por eso el latido y el respaldo.

## Listo cuando

1. Un consejero abre la carpeta de un miembro de su unidad, lee su respuesta, ve su foto, lo firma, y devuelve otro
   requisito con una observación que el miembro lee.
2. El mismo consejero recibe 403 en la carpeta de un miembro de otra unidad y en una especialidad de uno de la suya.
3. El miembro, su tutor y su consejero descargan el PDF, con la respuesta, la foto y la firma. Sin sesión, 401.
4. La clase aparece en las carpetas del miembro.
5. Con dos navegadores abiertos, el consejero firma y la pantalla del miembro cambia sola en menos de cinco
   segundos; y al revés, el miembro envía y la lista «Por revisar» del consejero lo enseña.
6. Las pruebas del API y de la web pasan, y el recorrido se hizo en local en un navegador a 375 px.

## Publicación

API primero (sin migración), después la web. El API nuevo no cambia nada de lo que la web publicada pide. La web
nueva tolera el API anterior: sin los permisos nuevos el consejero sigue viendo lo de hoy, la descarga se oculta si
el API responde 404 y las carpetas se quedan en las especialidades.

## Revisión del diseño

Lo leyó un revisor independiente el 30 de diciembre de 2026, contra el código. De ahí salen el parámetro de D3, el
aviso sin correo y el límite al reabrir de D1, y que el PDF no se guarde (D2).

## Pendiente del propietario

- Confirmar que el consejero también puede **devolver** un requisito como incompleto, no solo leer y firmar.
- Confirmar que el tutor descarga la carpeta de su hijo sin pedir permiso al club.
- Confirmar que quien dirige una unidad cuenta como su consejero aunque su cargo sea otro (secretaría, por ejemplo).
