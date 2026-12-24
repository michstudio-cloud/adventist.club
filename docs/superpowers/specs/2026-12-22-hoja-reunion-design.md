# Hoja completa de la reunión (Sprint 2 de dash) — diseño

Fecha: 2026-12-22 · Estado: **aprobado por el propietario el 2026-12-23**. Lo leyó un revisor
contra el código de los dos repositorios; sus hallazgos están incorporados.

Copia del diseño que vive en el repositorio de la app web. Abarca dos repositorios: el API (este, carpeta `backend/`) y la app web. Los planes
saldrán por separado, uno por repositorio, y el del API va primero.

## Intención

El sábado, un consejero pasa lista de su unidad desde el teléfono, muchas veces sin señal en el
templo. Hoy marca solo presente, ausente o justificado, y los puntos de uniforme o puntualidad se
dan aparte, a mano, en otra pantalla. La directora no ve el programa del día ni qué va a trabajar
cada unidad.

Este sprint convierte la lista en **la hoja de la reunión** del lienzo
(pantallas «Consejero · Pasar lista» y «Director · Reunión por unidades»): un solo lugar donde se marca quién llegó, cómo llegó y qué
trajo, y de donde salen los puntos. Mahanaim es el primer club que la va a usar.

**Listo cuando:** un consejero sin señal abre la hoja, marca a su unidad y guarda; al volver la
señal se envía sola, y los puntos de la unidad coinciden con lo marcado.

## Decisiones del propietario (2026-12-22)

- Los puntos de la hoja van **al miembro y a su unidad**: suman al nivel personal y la unidad
  muestra la suma de los suyos.
- Sin señal, el consejero puede **abrir y guardar** la hoja, no solo guardar una que ya tenía
  cargada. No puede abrir (crear) una reunión nueva sin señal.
- La sesión pasa a durar **30 días** para miembros y personal de club. Las cuentas de
  administración de la plataforma siguen en 7.

## Metas

1. Estado «tarde» en la asistencia.
2. Marcas por miembro y reunión (de inicio: Uniforme, Biblia, Cuota), configurables por club, cada
   una con sus puntos.
3. Puntos que salen de la hoja y no se duplican al guardar otra vez.
4. Programa de la reunión y requisito planeado por unidad.
5. Reuniones futuras desde el panel.
6. La hoja funciona sin señal: abrir, marcar, guardar y enviar después.
7. Corregir dos fallos del guardado actual que pueden borrar asistencia (abajo, «Fallos que se
   corrigen»).
8. Sesión de 30 días para miembros y personal de club, para que la lista se envíe sola la mayoría
   de los sábados.

## Lo que no entra

- «Cerrar reunión», «Descargar hoja del día», «Recordar al consejero» y «Avisar a la familia»
  (botones del lienzo): son de sprints posteriores. No se dibujan.
- Firmar requisitos sin señal. La firma sigue en «Clases», con conexión.
- Tesorería. La marca «Cuota» solo se guarda; el Sprint 7 la leerá.
- Borrar una reunión, o quitar a un miembro de una hoja ya guardada.
- Abrir una reunión nueva sin señal.
- Traducciones: el panel sigue en español fijo, como en el Sprint 1.

## Lo que haría de esto un fracaso

- Que un envío atrasado pise una corrección más reciente sin avisar a nadie.
- Que guardar una hoja borre la asistencia de alguien que no venía en el envío.
- Que un punto se cuente dos veces (hoja y puntos manuales, o dos guardados).
- Que la cola de los jueces de eventos deje de funcionar por tocarla.
- Que un club pueda inflar el nivel personal de sus miembros con valores sin tope.

## Lo que existe hoy (leído en el código, 2026-12-22)

API (`origin/main`, 43648ce más la fusión del PR 19):

- `club_meetings` (fecha, tipo, título, notas) y `club_attendance` (clave `meeting_id` +
  `membership_id`, `status` PRESENT | ABSENT | JUSTIFIED). Los «enums» son `varchar` con CHECK.
- `PUT /clubs/{id}/meetings/{mid}/attendance` **reemplaza** la lista dentro del alcance de quien
  guarda. Por cada PRESENT mantiene un `activity_logs` de asistencia; de ahí salen 5 puntos de
  nivel (`XP_ATTENDANCE`) y las horas de los requisitos de tipo HOURS.
- `POST /meetings` no valida la fecha: **ya se pueden crear reuniones futuras**. Lo que se rechaza
  (422) es pasar lista en una fecha futura.
- **Un consejero con unidad ya puede abrir la reunión** (`recording_scope`).
- Los puntos manuales (`xp_awards`) tienen categorías `puntualidad` y `uniforme`, tope de 100
  positivos por miembro y semana, aviso al miembro y regla de no borrar nunca. La barra de buena
  conducta suma `conducta` + `puntualidad` + `uniforme` de las últimas 8 semanas.
- El nivel personal se calcula al leer (`xp.breakdown`), no se guarda.
- Las migraciones son SQL plano numerado; la última es la 035. Se aplican a mano en Neon antes de
  publicar el API.

App:

- `RollCallBoard` (`components/club/attendance-tab.tsx`) es la única hoja; la usan dash y
  `/panel/club`. Tres botones fijos, marcas solo en memoria.
- `lib/roll-save.ts` relee la reunión, fusiona en el teléfono y envía la lista completa.
- La fecha de una reunión nueva está limitada a hoy en la pantalla.
- La cola sin conexión de eventos (`components/events/outbox.tsx`, lógica pura en
  `lib/events-outbox.ts`) envía después, con reintentos. El service worker de eventos
  (`/sw-events.js`) guarda páginas y lecturas de eventos; **nada de dash se guarda en el teléfono**.
- En todos los sitios hay un service worker en la raíz (`/sw-patches.js`); el de eventos lo incluye
  para no pisarlo.

## Enfoques considerados

**Puntos de la hoja**

| Enfoque | Qué cuesta | |
|---|---|---|
| Guardados en la fila de asistencia, con los valores congelados en la reunión | Dos columnas y una copia de la configuración por reunión | **Elegido** |
| Escribirlos como `xp_awards` con una clave de origen | Hereda el tope semanal, un aviso por marca, la regla de no borrar y la barra de conducta | Descartado |
| Calcularlos al leer con la configuración actual del club | Cambiar un valor reescribe los puntos de reuniones pasadas | Descartado |

**Guardado**

| Enfoque | Qué cuesta | |
|---|---|---|
| Guardado nuevo que fusiona por miembro contra lo que el cliente veía | Un endpoint nuevo; el viejo se queda para la versión anterior de la app | **Elegido** |
| Ampliar el `PUT /attendance` que reemplaza la lista | Mantiene los borrados y que gane el último en llegar | Descartado |

**Sin señal**

| Enfoque | Qué cuesta | |
|---|---|---|
| Cola propia del panel + copia local de los datos + páginas guardadas por un service worker de dash | Código nuevo, pero la cola de eventos no se toca | **Elegido** |
| Generalizar la cola de eventos para los dos | Rehacer un flujo de jueces que funciona | Descartado |
| Background Sync del navegador | No existe en Safari de iPhone | Descartado |

## Diseño

### 1. Estados

`LATE` se suma a PRESENT, ABSENT y JUSTIFIED. **Asistió** quiere decir PRESENT o LATE: cuenta para
el porcentaje de asistencia, para el registro de horas (`activity_logs`) y para los 5 puntos de
nivel. La diferencia es que LATE no gana puntualidad.

En pantalla hay tres botones, como en el lienzo: Presente, Tarde, Ausente. Al elegir Ausente
aparece debajo el interruptor «Justificada». Decisión mía: el lienzo no dibuja «justificado», pero
el dato ya existe y secretaría lo usa.

### 2. Configuración de la hoja, por club

Tabla nueva `club_sheet_settings`, una fila por club (sin fila = valores de inicio):

- `points_enabled` (sí/no; de inicio sí).
- `punctuality_points` (0 a 10; de inicio 2).
- `marks`: lista de 0 a 6 marcas. Cada una: `key`, `label` (hasta 24 letras), `points` (0 a 10),
  `requires_attendance` (sí/no) y `enabled`.

Valores de inicio:

| key | Nombre | Puntos | Pide haber asistido |
|---|---|---|---|
| `uniforme` | Uniforme | 2 | sí |
| `biblia` | Biblia | 2 | sí |
| `cuota` | Cuota | 0 | no |

Esas tres claves están reservadas: se pueden apagar, renombrar o cambiar de valor, no borrar. El
club puede añadir marcas propias (por ejemplo «Cuaderno»); su clave la genera el API. Total: 6.

**La asistencia vale 5 y no es configurable.** Es el valor del nivel personal, que es de toda la
plataforma. Con `points_enabled` apagado las marcas se siguen guardando, valen 0 y la hoja no
enseña puntos; los 5 de nivel por asistir siguen como hoy. Un club cuyo ministerio principal es
Aventureros empieza con los puntos apagados, porque su manual los desaconseja; los demás, con los
puntos encendidos.

**Topes, para que un club no pueda inflar el nivel de sus miembros:**

- La puntualidad más las marcas activas suman como máximo **20** por reunión. El API rechaza una
  configuración que lo pase. De inicio suman 6.
- Los puntos de la hoja de un miembro (sin contar los 5 de asistir) suman como máximo **50 por
  semana** (lunes a domingo) en un club. El API aplica el tope al guardar la fila: si ya llegó, la
  fila guarda lo que cabe. Hace falta porque un club puede crear varias reuniones el mismo día
  cambiándoles el título, y hoy eso ya da 5 por reunión.

**Alcance:** al publicarse, la hoja nueva llega a todos los clubes con los valores de inicio. Es la
regla del propietario: un solo sistema, una mejora llega a todos.

Leen la configuración quienes ven el listado del club; la cambian dirección y secretaría.
Queda en la bitácora como `CLUB_SHEET_UPDATE`.

### 3. La configuración se congela en cada reunión

`club_meetings.sheet` guarda una copia de la configuración. Se toma **la primera vez que se guarda
la hoja de esa reunión**, no al crearla, para que una reunión preparada con semanas de
anticipación use los valores vigentes el día que se pasa lista. Después no cambia: cambiar la
configuración del club no altera reuniones ya pasadas.

**Reuniones anteriores a este sprint:** la migración les pone una copia «heredada», con los puntos
apagados y sin marcas. Volver a guardar una de ellas funciona como hoy (más «tarde») y nunca
reparte puntos hacia atrás ni deja media lista con puntos y media sin ellos.

### 4. La fila de la hoja

`club_attendance` gana:

- `marks`: las claves marcadas.
- `points`: lo que la fila gana **además** de los 5 de asistencia: puntualidad (solo si PRESENT) más
  el valor de cada marca puesta.
- `conduct_points`: la parte de `points` que cuenta para la barra de buena conducta: puntualidad
  más la marca `uniforme`.
- `unit_id`: la unidad del miembro en el momento de guardar. Hoy no hay historial de unidades; sin
  esto, los puntos de una reunión pasada cambiarían de unidad cuando el miembro cambie.

El API calcula `points` al guardar, con la copia congelada. El cliente nunca los envía. Una marca
que pide haber asistido se descarta si el estado es ABSENT o JUSTIFIED.

Como hay una sola fila por miembro y reunión, **guardar otra vez la reescribe**: no hay forma de
duplicar puntos.

### 5. A dónde llegan los puntos

- **Nivel personal** (`xp.breakdown`): el componente `attendance` pasa a ser 5 × asistencias +
  suma de `points` de las filas del miembro. No se añade un componente nuevo para no romper a
  quien lee el desglose.
- **Puntuación del club** (`GET /score`): la fuente `attendance` suma también `points`.
- **Barra de buena conducta**: suma además `conduct_points` de las últimas 8 semanas.
- **Puntos de la reunión, por unidad**: por cada fila, 5 si asistió más `points`, agrupado por el
  `unit_id` guardado en la fila. Es el «Puntos de hoy» del lienzo. Con `points_enabled` apagado
  no se muestra.
- **Qué unidad manda.** Dentro de una reunión, la unidad guardada en la fila: el detalle de la
  reunión agrupa a quien tiene fila por esa unidad y a quien no la tiene por su unidad actual, e
  incluye, solo para dirección y secretaría y sin poder editarlas, las filas de quienes ya no
  están activos. Así las tarjetas de unidad y «Puntos de hoy» de una reunión pasada coinciden. La
  puntuación de la temporada (`GET /score`) sigue agrupando por la unidad de hoy, como está
  documentado en `club_score.py`; no cambia.
- **Puntos manuales**: el API rechaza (409 `category_on_sheet`) un punto **positivo** de categoría
  `puntualidad` si la puntualidad de la hoja vale más de 0, y de categoría `uniforme` si la marca
  `uniforme` está activa y vale más de 0. Los negativos siguen permitidos, porque así se corrige
  un punto manual antiguo. La pantalla «Puntos» esconde esas categorías cuando aplica.

Queda igual: el tope semanal de puntos manuales no cuenta los de la hoja.

### 6. Guardar la hoja

`PUT /clubs/{id}/meetings/{mid}/sheet`

Cada entrada: `membership_id`, `status`, `marks` y, opcional, `base`: el estado y las marcas que
el cliente veía para ese miembro (`null` si no tenía fila).

Reglas:

- **Solo se escriben los miembros que vienen en el envío.** Nadie se borra por no venir.
- Por entrada, el API compara lo que hay ahora con `base`:
  - igual a lo que se pide → sin cambio;
  - igual a `base`, o sin `base` → se aplica;
  - distinto de `base` y distinto de lo pedido → **conflicto**: no se aplica y se devuelve lo que
    hay ahora, con quién lo guardó y cuándo.
- Una entrada inválida (miembro fuera de la unidad de quien guarda, miembro que ya no está activo,
  menor sin que quien guarda tenga carta, la propia fila, marca desconocida) se **rechaza sola**,
  con su motivo. Las demás entran. Hoy una sola entrada mala tumba el envío entero, y eso dejaría
  una hoja atascada para siempre en la cola sin conexión.
- Fallan enteros, como hoy: sin permiso (403), reunión de otro club (404), fecha futura (422).
  «Futura» pasa a ser posterior a mañana en UTC, para no rechazar a un club al este de Greenwich.
- La respuesta es el detalle de la reunión más `conflicts` y `rejected`.
- Sigue bloqueando la fila de la reunión para que dos guardados simultáneos no se crucen. Esto
  cierra la carrera que `ESTADO.md` dejó anotada en el Sprint 1.
- Bitácora: `ATTENDANCE_RECORD` por miembro cambiado, ahora con las marcas de antes y después.

El `PUT /attendance` anterior se queda para la versión vieja de la app, acepta LATE y recibe las
dos correcciones de abajo. La app nueva ya no lo usa. **No pone marcas ni congela la
configuración**: una fila que solo ha pasado por él tiene 0 puntos de hoja (en una reunión con la
copia ya congelada sí los recibe; ver «Cambios al construir (2026-12-23)»). Si cambia el estado de
una fila que ya tenía marcas, recalcula sus puntos con la copia de la reunión (y quita las marcas
que piden haber asistido si deja de haber asistido). Así nada cambia para ningún club hasta que
se publica la app nueva.

### 7. Fallos que se corrigen

Los dos están en el guardado actual y los leí en el código; no los reproduje.

1. Al volver a guardar una hoja vieja, la fila de un miembro que **ya salió del club** se borra
   (no puede venir en el envío porque se rechazaría, y lo que no viene se quita).
2. Con la verificación de líderes activada, un consejero sin carta no ve a los menores; al guardar,
   las filas de esos menores se borran.

En el guardado nuevo no existen, porque nada se borra por omisión. En el viejo, lo «quitado» deja
de incluir membresías no activas y miembros que quien guarda no puede ver.

Anotados y fuera de este sprint: se puede rechazar a mano el registro de horas de una reunión y la
hoja sigue diciendo «presente»; y se puede registrar asistencia suelta, sin reunión.

### 8. Programa de la reunión

`club_meetings.programme`: lista de hasta 20 renglones, cada uno con hora opcional (`HH:MM`) y
título (hasta 80 letras). `POST /meetings` lo acepta y un `PATCH /meetings/{mid}` nuevo cambia
título, notas y programa. Lo edita dirección o secretaría; lo ve todo el personal.

Al crear una reunión, el panel propone el programa de la última reunión del mismo tipo.

### 9. Requisito planeado por unidad

Tabla nueva `club_meeting_unit_plans`: por reunión y unidad, una clase (`program_id`), un requisito
de esa clase (opcional) y una nota corta (opcional). Lo fija dirección, secretaría o el consejero
de esa unidad (`PUT`/`DELETE /meetings/{mid}/units/{uid}/plan`).

El detalle de la reunión lo devuelve con cuántos miembros de la unidad tienen ya ese requisito
firmado («Amigo · requisito II.3 firmado a 7»). En la hoja del consejero aparece como «Hoy toca» y
enlaza a «Clases», donde se firma como hoy.

Los miembros de una unidad pueden estar en clases distintas o sin inscribir. El plan no los
obliga: es un recordatorio y un conteo.

### 10. Reuniones futuras

El API ya las acepta. En el panel: la fecha deja de estar limitada a hoy (hasta 180 días), y
«Reunión» enseña las próximas, donde dirección y secretaría preparan programa y planes. Un
consejero puede abrir la de hoy, como ya permite el API.

### 11. Pantallas

- **Hoja** (`RollCallBoard`, la misma para dash y `/panel/club`), como «Consejero · Pasar lista»:
  encabezado con la unidad, la fecha y contadores presentes / tarde / ausentes; «Todos presentes»;
  una tarjeta por miembro con los tres estados y, debajo, las marcas activas de esa reunión; barra
  fija con «Guardar lista» y el estado del guardado. Si hay plan, «Hoy toca».
- **Reunión por unidades** (dirección y secretaría), como en el lienzo: programa del día en fichas,
  una tarjeta por unidad con presentes / tarde / ausentes, «Uniforme 8 de 8», el plan y su conteo,
  «Faltaron hoy» y «Puntos de hoy».
- **Preparar la reunión**: editor del programa y selector de plan por unidad.
- **Configuración de la hoja**, dentro de «Club»: puntos sí/no, puntualidad, lista de marcas.
- **Puntos**: sin las categorías que ya cubre la hoja.

Todo con las clases `cq-*` existentes, y un espécimen por estado nuevo en `/styleguide`.

### 12. Sin señal

Tres piezas, todas del panel, sin tocar la cola de eventos.

**a. Copia local de los datos.** Cada vez que el panel carga con señal, guarda en el teléfono
(IndexedDB, por usuario y club): las reuniones de hoy a 14 días con su detalle, las unidades y la
configuración de la hoja. Las pantallas leen de la red y, si no responde, de la copia, diciendo de
cuándo es («Lista del jueves 17»). Las lecturas no dependen de la caché del service worker,
porque sus direcciones cambian con la fecha.

**b. Borrador y cola.** Cada toque se guarda como borrador en el teléfono, así que cerrar la app no
pierde lo marcado. «Guardar lista» deja **un** envío por reunión y usuario; volver a guardar antes
de que salga lo sustituye y conserva la `base` original. Se envía al volver la señal, al volver a
la pestaña y cada pocos segundos, con la espera creciente de eventos. Las funciones puras de
reintento (`classifyFailure`, `backoffMs`, `afterFailure`, `dueItems`) se mueven a un módulo común
que `lib/events-outbox.ts` reexporta: eventos sigue importando lo mismo.

No hace falta clave de idempotencia: el envío es un PUT con `base`, y repetirlo no cambia nada.

**c. Páginas guardadas.** Un service worker de dash (`/sw-dash.js`) guarda las páginas del panel y
sus archivos estáticos, apoyado en la biblioteca del de eventos (`sw-events-lib.js`).

- **Dónde manda.** Mahanaim y los clubes que vengan instalan la app desde **su dominio**, y el
  icono abre `/`. Por eso en el sitio de un club y en `dash.adventist.club` el alcance es `/`:
  incluye el worker de parches, como hace el de eventos, y `components/cq/patch-cache.tsx` deja de
  registrar el suyo en esos sitios para no desalojarlo. Fuera del panel no hace nada más que la
  caché de parches. En los sitios de la plataforma (conquistadores.app y demás) el alcance es
  `/dash`, sin barra final, para que cubra también la portada del panel.
- **Abrir desde el icono sin señal.** En los sitios con alcance `/`: si la página de inicio no
  responde por falta de red y el teléfono tiene copia del panel para esa cuenta, sirve la copia
  de `/dash`. En los sitios de la plataforma esto no se promete: sin señal hay que abrir la
  dirección del panel.
- **Qué guarda y cuándo.** El de eventos solo guarda cargas completas de página; la navegación
  interna de Next no pasa por ahí. Así que, cada vez que el panel carga bien con señal, la página
  pide al worker que guarde `/dash` y `/dash/reunion` (y la hoja de la unidad del consejero).
- **Nunca pisa una copia buena con una pantalla de error.** Las páginas del panel responden 200
  también cuando no pudieron leer los datos del club; el worker no guarda esas respuestas.
- **Por usuario.** Las cachés se vacían al entrar y al salir de la cuenta, a pedido de la página
  (el worker no ve esas peticiones cuando su alcance es `/dash`), igual que en eventos. La cola y
  los borradores no se vacían.

**d. Sesión.** El token de renovación pasa a durar 30 días para las cuentas que no son de
administración (decisión del propietario); las de administración siguen en 7. La cookie de la app
dura lo mismo. No se renueva al usarla: son 30 días desde que se inició sesión. Al vencer, la
lista espera en el teléfono y la app pide iniciar sesión.

**Lo que ve el consejero:**

| Situación | Texto |
|---|---|
| Guardado con señal | «Lista guardada. Los puntos de la unidad ya se actualizaron.» |
| Guardado sin señal | «Guardada en este teléfono. Se envía al volver la señal.» |
| Enviándose | «Enviando…» |
| Conflicto | Por miembro: qué hay ahora y quién lo puso, con «Dejar lo que hay» y «Usar lo mío» |
| Entrada rechazada | Por miembro, el motivo en palabras («Ya no está en tu unidad») |
| Sesión vencida | «Inicia sesión para enviar la lista.» El envío espera. |
| Sin reunión y sin señal | «No hay reunión abierta. Hace falta señal para abrirla.» |

«Usar lo mío» reenvía esa entrada con la `base` actualizada a lo que hay ahora.

**Condición:** funciona sin señal si esa persona abrió el panel en ese teléfono con señal después
de que la reunión existiera. Por eso importa poder crear reuniones con anticipación.

### 13. Orden de publicación

1. Migración 036 en Neon (la aplica el propietario o Claude con su autorización expresa).
2. API. Acepta lo viejo y lo nuevo; la app vieja nunca envía LATE.
3. App. Antes, la lectura de asistencia se vuelve tolerante a estados que no conoce, para que una
   versión en caché no enseñe contadores rotos.

## Pruebas

- **API** (pytest con Postgres local): cada regla de la sección 6, que guardar dos veces no cambia
  puntos, la copia congelada, LATE en porcentajes y horas, el rechazo de puntos manuales
  cubiertos, los permisos de cada endpoint, los dos fallos corregidos, los dos topes de puntos y
  la duración de la sesión según el tipo de cuenta.
- **App, lógica pura** (`node --test`): cálculo de contadores con LATE y estados desconocidos,
  sustitución de envíos en la cola, elección entre red y copia local, textos de cada situación.
- **App, en el navegador** (local, con el API local): la hoja completa con una cuenta de consejero
  y una de dirección; guardado con el API caído y envío al levantarlo; conflicto provocado desde
  otra sesión.
- **No se puede comprobar en esta máquina:** un teléfono real en modo avión que abre la app desde
  el icono. Queda para la prueba con Mahanaim.

## Lo que queda a criterio de quien lo construya

- Nombres de funciones, archivos y clases CSS nuevas.
- Forma exacta de las respuestas JSON, respetando los campos nombrados aquí.
- Cómo se dibuja el conflicto y el editor de programa, dentro del sistema `cq-*`.
- Si el desglose de `attendance` necesita un texto nuevo en el perfil («Reuniones»).

## Decisiones mías, para que el propietario las revise

1. «Justificada» se conserva como variante de Ausente.
2. La asistencia vale 5 fijo; el club configura puntualidad y marcas, de 0 a 10 cada una y 20
   en total por reunión.
3. Valores de inicio: puntualidad 2, uniforme 2, Biblia 2, cuota 0.
4. La cuota se puede marcar aunque el miembro falte (alguien la entrega por él).
5. Hasta 6 marcas por club, tres reservadas y el resto propias.
6. Los puntos de puntualidad y uniforme de la hoja alimentan la barra de buena conducta.
7. Los puntos positivos manuales de `puntualidad` y `uniforme` se rechazan cuando la hoja ya los da.
8. El programa de una reunión nueva se copia de la anterior.
9. El plan por unidad es un recordatorio con conteo; no inscribe ni firma.
10. La configuración se congela al primer guardado de la hoja, no al crear la reunión.
11. Tope de 50 puntos de hoja por miembro y semana en un club, además de los 5 por asistir.
12. Los clubes de Aventureros empiezan con los puntos apagados.
13. Las reuniones anteriores a este sprint nunca reparten puntos de hoja.
14. Sin señal desde el icono solo se promete en el dominio de un club y en `dash.adventist.club`,
    no en conquistadores.app.
15. La puntuación de la temporada por unidad sigue usando la unidad actual del miembro.

## Cambios al construir (2026-12-23)

Se añadió sobre lo aprobado, para que el propietario lo revise:

- Restablecer la contraseña cierra las sesiones anteriores (migración 037, `users.sessions_valid_after`;
  `/auth/refresh` y la verificación del segundo factor rechazan lo anterior al restablecimiento). Motivo: la
  sesión pasó de 7 a 30 días y antes nada cerraba una sesión abierta salvo desactivar la cuenta.
  Además, cada sesión lleva una huella con clave de la contraseña con la que se abrió (`pwf`, nunca el hash) y se
  rechaza cuando la contraseña ya es otra: el corte por fecha tiene resolución de un segundo y por sí solo dejaría
  pasar una sesión abierta con la contraseña anterior en el mismo segundo del restablecimiento. Las sesiones
  anteriores a la huella las juzga solo el corte por fecha.
- `/auth/refresh` rechaza un token más viejo que lo permitido hoy para esa cuenta: una cuenta que pasa a
  administración no sigue renovando una sesión de más de 7 días.
- Los planes por unidad del detalle siguen el alcance de quien lee: un consejero recibe solo los de sus
  unidades, y quien no puede ver menores recibe los conteos sin ellos.
- El guardado anterior (`PUT …/attendance`), sobre una reunión que ya tiene la copia congelada, puntúa cada
  fila que escribe con las mismas reglas y el mismo tope semanal que el guardado nuevo.
- Añadir o quitar una marca no toca el registro de asistencia: el registro solo se crea o se borra cuando
  cambia «asistió». Así un cambio de marca no reabre un registro que alguien rechazó a mano.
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
- El orden de publicación de la sección 13 tiene ahora dos migraciones (036 y 037). El orden que manda es el de
  `docs/ESTADO.md`.
