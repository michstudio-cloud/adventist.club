# Agenda del club — diseño (31 dic 2026)

Segundo sprint de la serie para cerrar los huecos de la visión (`docs/dash/sprints.md`, V2). **Aprobado por el propietario el 31 de
diciembre de 2026.** Valen las tres reglas de la serie: todo archivo pasa por R2, cada rol ve lo suyo y todo
se actualiza en tiempo real (D8 a D10).

## Para qué

El propietario lo dijo así el 30 de diciembre de 2026: la dirección programa desde la agenda qué requisitos y qué
especialidades se ven cada día; el miembro entra a su cuenta y ve lo que viene; el papá también; y el consejero va
marcando lo que cada niño cumple.

La directora abre «Agenda», pone la reunión del sábado a las 16:00 en el templo, escribe que hay que llevar la Biblia
y la pañoleta, y programa una especialidad para todo el club y un requisito de Amigo para la unidad Águilas. El niño
lo ve en `dash.` y su papá en «Familia», y los dos lo tienen en el calendario de su teléfono. El sábado el consejero
pasa lista y, desde la misma reunión, firma el requisito a los que vinieron.

## Lo que hay hoy (leído del código el 31 dic 2026)

- **Una reunión ya admite fecha por venir.** `club_meetings` guarda el día (`held_on`, sin hora), el tipo (`REUNION`,
  `CAMPAMENTO`, `SERVICIO`, `OTRO`), título, notas, el programa del día (hasta 20 renglones con hora opcional) y el
  ministerio (vacío = todo el club). Se puede crear hasta 180 días adelante. `sprints.md` decía que solo guardaba el
  día en que se hizo; no es así.
- **No tiene** hora, lugar, «qué llevar» ni estado. No se puede cambiar de fecha, cancelar ni borrar: el `PATCH` solo
  admite título, notas, programa y ministerio.
- **El plan es uno por unidad y por reunión** (`club_meeting_unit_plans`): una clase, a lo más un requisito y una nota
  de 120 caracteres. No admite especialidades ni un plan para todo el club.
- **Ni el miembro ni el tutor leen reuniones.** `can_view_roster` los rechaza. Solo leen su asistencia pasada
  (`GET /users/{id}/attendance`). Además el detalle de una reunión trae a todos los asistentes: no se les puede abrir
  tal cual.
- **El director de un ministerio no ve las reuniones de todo el club** (`meeting_sight`), a propósito: no pasa esa
  lista.
- **La firma en bloque no sabe de reuniones.** `POST /clubs/{club}/classes/{program}/sign` firma un requisito a quien
  se le mande, haya venido o no. En la hoja de la reunión, «Hoy toca» es solo un enlace a la matriz de la clase.
- **Especialidades:** cada miembro se inscribe por su cuenta y dictaminan la dirección o un instructor; el consejero
  no las firma. Llevarlas como grupo es V5.
- **No hay zona horaria** en el club ni en ningún sitio: «hoy» es la fecha en UTC en el API y la del aparato en la web.
- **No hay nada de calendario:** ni código ni dependencia de iCalendar. Sí hay un patrón para enlaces secretos (el pase
  de evento: se guarda la huella para buscar y una copia cifrada para volver a enseñarlo).
- **El canal de tiempo real** solo sabe avisar de una inscripción (`{"kind":"enrollment"}`) y los miembros solo oyen
  su propio tema: no hay tema que llegue a todo un club.
- **En la web** existen, sin usar fuera de la guía de estilo, las piezas `Agenda`, `AgendaItem`, `Week` y `CalMonth`
  (`components/cq/desk/`). La dirección crea reuniones desde «Reunión»; no hay pantalla de agenda para nadie.

## Metas, lo que no es meta y lo que sería un fracaso

**Metas**

1. La dirección programa reuniones y salidas con fecha, hora, lugar y «qué llevar»; las cambia de fecha, las cancela
   y las repite cada semana.
2. El plan del día admite varios puntos, para todos o para una unidad: un requisito de clase, una especialidad o una
   nota.
3. El miembro y su tutor ven lo que viene, lo que les toca y qué llevar.
4. Cada persona puede suscribir su agenda al calendario de su teléfono.
5. El día de la reunión, el consejero firma el requisito programado a los presentes, desde la reunión.
6. Lo que cambia la dirección lo ven los demás sin recargar.

**No es meta**

- Inscribir a una unidad en una especialidad o firmarla en grupo: **decidido por el propietario el 31 de diciembre de
  2026**, la especialidad en la agenda solo se anuncia. Lo demás es V5.
- Avisos, correos y recordatorios de la víspera (V4). Cancelar o mover una fecha no manda nada: se ve en la agenda y
  en el calendario suscrito.
- El álbum de la actividad (V3).
- Las próximas fechas en la página pública del club, y los eventos de la asociación dentro de la agenda.
- Confirmar asistencia («voy» / «no voy»).
- Editar de una vez una serie de reuniones repetidas: cada una se cambia por separado.
- Firmar sin señal.

**Sería un fracaso**

- Que un miembro o un tutor vea quién asistió, las notas internas de la reunión o la agenda de un club que no es el
  suyo.
- Que el enlace del calendario enseñe el nombre de un menor, o que siga funcionando después de regenerarlo.
- Que se firme un requisito a quien no estuvo presente, o que un consejero firme a un miembro de otra unidad.
- Que la hora salga corrida una hora en el calendario del teléfono.
- Que la web publicada hoy deje de poder preparar una reunión mientras llega la nueva.

## Caminos considerados

**Dónde vive una fecha de la agenda**

1. **En la reunión que ya existe (elegido).** La agenda es la lista de reuniones por venir: se le añaden hora, lugar,
   «qué llevar» y cancelación. Una sola cosa que mantener, y la lista de asistencia y la hoja ya cuelgan de ella.
2. Una tabla de «eventos de agenda» aparte, que el día señalado se enlaza con su reunión. Admite fechas sin lista (un
   plazo de cuota, por ejemplo), pero duplica fecha, ministerio y permisos, y hay que mantener las dos a la par.
3. No tocar los datos y solo abrir la lectura. No cumple: sin hora ni lugar no hay agenda que enseñar.

**El plan del día**

1. **Una tabla nueva de puntos del plan, y la antigua se deja de leer (elegido).** Cada punto es de todos o de una
   unidad, y es un requisito de clase, una especialidad o una nota. Los planes de hoy se copian como puntos.
2. Cambiar la tabla de hoy en el sitio. Más corto, pero el API publicado guarda el plan apoyándose en su clave
   (reunión, unidad): entre la migración y el despliegue fallaría cada guardado.
3. Dejar el plan de unidad como está y añadir «extras» en otra tabla. Dos sitios para lo mismo, y la firma tendría que
   mirar los dos.

**La hora**

1. **Hora de reloj del club más la zona horaria del club (elegido).** La reunión es a las 16:00 en su ciudad, cambie o
   no el horario. La zona solo se usa para el calendario y para saber qué día es «hoy».
2. Guardar un instante con zona (`timestamptz`). Obliga a convertir en cada pantalla y mueve la reunión de hora cuando
   cambia el horario de verano.

**El enlace del calendario**

1. **Un enlace secreto por persona (elegido).** Trae lo que esa persona ve: lo suyo y lo de sus hijos. Se regenera
   sin afectar a nadie más y nunca lleva nombres.
2. Un enlace por club o por ministerio. Uno solo para todos: si se filtra hay que cambiárselo a todo el club, y no
   puede traer el plan de cada unidad.
3. Un archivo para descargar una vez. No se actualiza cuando la dirección mueve una fecha.

## Decisiones

### D1 · La reunión gana hora, lugar y «qué llevar»

`club_meetings` gana:

| Columna | Tipo | Regla |
| --- | --- | --- |
| `starts_at` | `time`, opcional | Hora de reloj del club. |
| `ends_at` | `time`, opcional | Solo con `starts_at`. |
| `ends_on` | `date`, opcional | Último día de una salida de varios días: posterior a `held_on` y a lo más 30 días después. |
| `place` | texto, 160 | Lugar. |
| `bring` | texto, 500 | «Qué llevar». Lo leen miembros y tutores. |
| `cancelled_at`, `cancelled_by_id`, `cancel_reason` (200) | | Cancelación (D2). |
| `updated_at` | `timestamptz` | Cambia con cada edición, cancelación o cambio del plan. |

Las **notas** (`notes`) siguen siendo internas del personal: no salen en la agenda de miembros y tutores ni en el
calendario. El **programa del día** sí sale.

El club gana `organizations.time_zone`, un nombre de zona de la IANA (por ejemplo `America/Matamoros`). Se valida con
`zoneinfo`; la imagen del API añade el paquete `tzdata` para no depender de la del sistema. Se lee y se guarda con el
perfil del club, con los permisos que ese perfil ya tiene: **solo la dirección de todo el club**. La web se la pide a
esa dirección la primera vez que abre «Agenda», proponiendo la del navegador. Guardar una hora en una reunión de un
club sin zona responde 409 `club_time_zone_missing`: a quien no puede ponerla (la dirección de un ministerio, la
secretaría o quien dirige una unidad) la web le dice que la pida a la dirección del club y le deja guardar la fecha
sin hora. Una reunión sin hora no la necesita.

### D2 · Mover, cancelar, borrar y repetir

Con los permisos que hoy tiene el `PATCH` de una reunión (dirección y secretaría, dentro de su ministerio):

- **Mover:** el `PATCH` admite `held_on`, las horas, `ends_on`, lugar y «qué llevar». La fecha solo cambia mientras
  nadie tenga renglón en la lista (409 `meeting_has_attendance`, el código de hoy); valen el tope de 180 días y la
  regla de duplicados de hoy.
- **Cancelar:** `cancelled: true` con un motivo opcional. Solo sin renglones en la lista. Una reunión cancelada sigue
  en la agenda, marcada «Cancelada» con su motivo, y no admite lista, hoja ni firma (409 `meeting_cancelled`).
  `cancelled: false` la reactiva.
- **Borrar:** `DELETE`, solo sin renglones en la lista; se lleva su plan. Para lo que se creó por error.
- **Repetir:** `POST /meetings/{id}/repeat` con `until` copia esa reunión cada siete días hasta esa fecha, dentro de
  los 180 días. Copia tipo, ministerio, título, horas, lugar, «qué llevar» y programa; **no** el plan ni las notas.
  Una fecha que ya tiene una reunión igual se salta y se informa. Las copias son reuniones sueltas: no queda serie.

Quien dirige una unidad sin ser dirección ni secretaría puede, como hoy, crear una reunión y preparar el plan de sus
unidades; no mueve, cancela, borra ni repite.

### D3 · El plan del día

Tabla nueva `club_meeting_plan_items`:

| Columna | Regla |
| --- | --- |
| `id`, `meeting_id` | Se borra con su reunión. |
| `unit_id` | Vacío = para todos los de la lista de esa reunión. Con unidad = solo esa unidad. |
| `kind` | `CLASS`, `HONOR` o `NOTE`. |
| `program_id`, `requirement_id` | Solo en `CLASS`: la clase, obligatoria, y un requisito suyo, opcional. |
| `honor_id` | Solo en `HONOR`: una especialidad publicada del catálogo. |
| `note` | Hasta 200 caracteres. Obligatoria en `NOTE`, opcional en las otras («requisitos 1 a 3», «traer cuerda»). |
| `position`, `created_at`, `updated_at`, `updated_by` | Orden dentro de la reunión. |

- Hasta 30 puntos por reunión.
- **Encaje con el ministerio,** como hoy: en una reunión de un ministerio solo entran sus unidades (o las que no
  tienen), sus clases y, si la especialidad tiene ministerio, las suyas. Mismos códigos 409 que el plan de hoy.
- **Quién lo escribe:** un punto de una unidad, quien hoy puede planear esa unidad (dirección y secretaría dentro de
  su alcance, y quien la dirige). Un punto «para todos», solo dirección y secretaría con alcance sobre esa reunión.
- **Una especialidad solo se anuncia.** El punto la nombra y enlaza a su página; inscribirse y entregar siguen como
  hoy. No cuenta firmados ni se firma desde la reunión.
- **Copia de lo que hay.** La migración copia cada plan de `club_meeting_unit_plans` como un punto `CLASS` de su
  unidad, y solo si esa unidad aún no tiene un punto `CLASS` en esa reunión: correrla dos veces no duplica. La tabla
  antigua se queda sin uso y se retira en una migración posterior.
- **La web publicada sigue funcionando.** `PUT` y `DELETE /meetings/{id}/units/{unit_id}/plan` se conservan sobre la
  tabla nueva: el `PUT` crea o sustituye el primer punto `CLASS` de esa unidad y el `DELETE` lo quita. El detalle de la
  reunión sigue mandando `plans` con la forma de hoy (el primer punto `CLASS` de cada unidad) y añade `plan_items` con
  todo.

### D4 · La agenda de una persona

`GET /api/v1/users/{user_id}/agenda?club_id=…` la lee la propia persona, su tutor y quien hoy puede leer su
asistencia en ese club (la regla de `GET /users/{id}/attendance`, sin cambios). Nadie más: 404.

**Qué reuniones trae.** Las del club que cumplen una de estas:

- la persona tiene membresía activa y la reunión es de todo el club o del ministerio de esa membresía;
- la persona dirige una unidad y la reunión es de todo el club o del ministerio de esa unidad;
- la persona es personal del club y la reunión es de todo el club o cae en lo que ya ve (`meeting_sight`).

Así el director de un ministerio ve aquí, en lectura, las fechas de todo el club que no administra.

**Qué trae de cada una.** Fecha, horas, último día, tipo, título, lugar, «qué llevar», programa, ministerio y si está
cancelada. Del plan, los puntos «para todos» y los de la unidad de la persona (o de las que dirige). En un punto
`CLASS`, además: si esa persona sigue esa clase, el identificador de su inscripción para enlazar su carpeta, y si ese
requisito ya lo tiene completo.

**Qué no trae nunca.** Asistentes, puntos, la hoja, las notas internas, quién creó la reunión, ni puntos del plan de
otras unidades.

Ventana: desde hoy (en la zona del club) y 60 días por defecto; `from` y `to` la mueven, con 180 días de tope.

### D5 · El calendario

- **Un enlace por persona.** `POST /api/v1/users/{user_id}/agenda/feed` lo crea o lo regenera; `GET` lo vuelve a
  enseñar. Solo la propia persona. Se guarda la huella del secreto para buscarlo y una copia cifrada para volver a
  mostrarlo, como el pase de evento. Regenerarlo deja el anterior sin efecto al instante.
- **La dirección** es `GET /api/v1/agenda/feed/{secreto}.ics`, pública, directa contra el API (no pasa por el proxy de
  la web, que exige sesión). La web la ofrece como `webcal://` y con «Copiar».
- **Qué trae.** La agenda de esa persona en su club (D4; una persona tiene una sola membresía activa) más la de cada
  hijo menor con consentimiento aprobado, cada uno en su club, sin repetir reuniones, de 30 días atrás a 180 adelante. Se calcula en cada lectura: si se retira un
  consentimiento o una membresía, esas fechas desaparecen.
- **Cada reunión** es un evento: título (o el nombre del tipo) y, entre paréntesis, el club; lugar; y en la descripción
  «qué llevar», el programa y los puntos del plan que le tocan a alguno de los suyos, **sin decir a quién**. Nunca un
  nombre de persona.
- **Las horas** salen como instantes en UTC, calculados con la zona del club. Sin hora, evento de día completo. Sin
  hora de fin, dura dos horas. Con `ends_on`, llega hasta ese día.
- **Cancelada:** `STATUS:CANCELLED` y «Cancelada:» delante del título. Borrada: deja de salir.
- El archivo se escribe a mano (escapado y plegado de renglones a 75 octetos), sin dependencia nueva, y no se guarda en
  ningún sitio. Va en español: las cuentas no guardan idioma.
- **Cuidado del secreto.** Un secreto que no existe responde 404 igual que cualquier ruta. El secreto va en la ruta,
  y lo que hoy tapan el registro de accesos y Sentry es solo la consulta (`?ticket=`): hay que añadir que tapen lo que
  sigue a `/agenda/feed/`. Tope de 120 lecturas por enlace y hora (429). `Cache-Control: private, max-age=900`.
- **Lo que se acepta.** Los registros propios de Render y de su red guardan la dirección entera, secreto incluido, y
  eso no está en nuestra mano. El enlace solo da lectura de fechas, sin nombres, y se regenera: es el mismo trato que
  el enlace privado de cualquier calendario.

### D6 · Firmar a los presentes

Desde la reunión, cada punto `CLASS` **con requisito** ofrece «Firmar a los presentes».

- `GET /clubs/{club}/meetings/{meeting}/plan/{item}/candidates` da la lista de a quién le toca ese punto, dentro de lo
  que quien pregunta puede leer, con el estado de cada uno: `ready` (presente, inscrito, sin firmar, y lo puedo
  firmar), `done`, `not_present`, `not_enrolled` o `not_allowed`.
- `POST …/plan/{item}/sign`, con `membership_ids` opcional y `note` opcional, firma el requisito a los `ready`; con
  `membership_ids`, solo a esos (el consejero desmarca a quien vino pero no lo hizo).
- **Presente** es tener en esa reunión un renglón `PRESENT` o `LATE`. Sin lista guardada no hay a quién firmar.
- La reunión no puede ser futura (la regla de la lista, con su día de margen) ni estar cancelada.
- **Quién firma a quién:** exactamente la firma en bloque de hoy (`can_bulk_sign`, por miembro): el consejero a los de
  su unidad, la dirección y los instructores a los de su alcance, nunca a uno mismo, y a un menor solo con la carta de
  la iglesia vigente. Valen también sus saltos de hoy (horas, congelado, ya completo).
- La respuesta dice cuántos se firmaron y a quién se saltó, **por miembro** y con su motivo: los seis de la firma en
  bloque más `not_present`, `not_enrolled` y `not_allowed`. Un miembro pedido en `membership_ids` que no está `ready`
  no es un error: sale entre los saltados. Cada firma queda en la auditoría con la reunión de la que salió.
- **Avisa como la firma en bloque:** el aviso en la campana a cada miembro firmado y, si con esa firma su tarjeta
  queda lista, el aviso y el correo de «lista» de hoy. Lo que este sprint no añade son avisos de la agenda.
- Para esto el núcleo de la firma en bloque deja de confirmar por su cuenta la transacción; su ruta de hoy no cambia
  de comportamiento.

Los puntos `CLASS` sin requisito siguen enlazando a la matriz de la clase. `HONOR` y `NOTE` no se firman.

### D7 · La web

**`admin.`**

- **«Agenda» nueva** (`/dash/agenda`) para dirección y secretaría; en el teléfono va bajo «Más». Mes (`CalMonth`) y
  lista de lo que viene (`Agenda`, `AgendaItem`). «Nueva fecha» es el formulario de hoy más hora, hora de fin, último
  día, lugar, «qué llevar» y «Repetir cada semana hasta…». Al abrir una fecha: editar, mover, cancelar, borrar, el
  plan del día y «Abrir la reunión». El director de un ministerio ve además, en lectura, las fechas de todo el club.
- **El plan del día** sustituye al plan de unidad de «Reunión» (`unit-plan.tsx`): una lista de puntos, «para todos» y
  por unidad, con un selector de tipo. El de clase reutiliza el selector de hoy; el de especialidad usa el catálogo
  (`use-honor-catalog`).
- **En la reunión,** «Hoy toca» enseña los puntos. Los de clase con requisito abren «Firmar a los presentes»: la lista
  de D6 con casillas y, al firmar, cuántos se firmaron y a quién se saltó y por qué.
- **Consejero:** «Mi unidad» gana «Próximas reuniones», con lo que le toca a su unidad y el acceso a prepararla.
- **Tutor:** en «Familia», la tarjeta de cada hijo gana «Lo que viene» (las tres próximas) y «Ver agenda», que abre
  una pantalla bajo `/dash/familia` con la agenda de ese hijo (`GET /users/{hijo}/agenda`). No es `/agenda`: esa es la
  de quien tiene la sesión, y un tutor sin cargo no sale de «Familia».
- **Instructor:** su panel solo tiene «Hoy», sin «Reunión». El API le deja firmar a los presentes, pero este sprint no
  le añade pantalla.

**`dash.` y la app del miembro**

- **`/agenda` nueva:** lo que viene, por fecha; cada una con hora, lugar, «qué llevar», el programa y lo que le toca.
  Un requisito lleva a su carpeta; una especialidad, a su página.
- **En `/panel`,** la tarjeta «Próxima reunión».
- **Navegación:** «Agenda» entra en «Mi club». En el teléfono, dentro del sitio de un club, ocupa el lugar que deja
  «Clubes», que ahí ya se oculta.
- Textos en español, inglés y portugués; el panel de `admin.` sigue en español, como hoy.

**En los tres sitios,** «Suscribirse al calendario» abre el enlace de D5 con «Copiar» y «Regenerar enlace».

Las horas se enseñan tal como se guardaron, sin convertir: son las del club.

### D8 · Todo archivo pasa por R2

V2 no guarda ningún archivo. El calendario se arma en cada lectura y no se almacena.

### D9 · Tiempo real

- Un aviso nuevo: `{"kind":"agenda","id":"<club>"}`. Dice solo «la agenda de este club cambió».
- Un tema nuevo, `agenda:<club>`, que oyen: cada miembro activo de ese club, su personal, quien dirige una unidad, y
  el tutor de un menor de ese club con consentimiento aprobado. No lleva contenido, así que no pide la carta de la
  iglesia.
- Lo disparan, al confirmar la transacción: crear, editar, mover, cancelar, reactivar, borrar y repetir una reunión, y
  crear, cambiar o quitar un punto del plan.
- La firma de D6 avisa como la firma en bloque de hoy (`enrollment`). Las pantallas de agenda escuchan los dos avisos
  y vuelven a pedir lo suyo por la vía normal.
- Sigue valiendo lo de V1: un solo proceso, cinco conexiones por persona, y la web vuelve a pedir cada 30 segundos si
  el canal falla.

### D10 · Qué ve cada rol

| Rol | Lee la agenda | Programa, mueve, cancela | Plan del día | Firma a los presentes | Calendario | Aviso en vivo |
| --- | --- | --- | --- | --- | --- | --- |
| El miembro | Todo el club y su ministerio; del plan, lo de todos y lo de su unidad | No | No | No | El suyo | Sí |
| Tutor con consentimiento, hijo menor | La de su hijo | No | No | No | El suyo, con lo de sus hijos | Sí |
| Quien dirige una unidad | Las de los ministerios de sus unidades y las de todo el club | Crea, como hoy; no mueve ni cancela | Los puntos de sus unidades | A los de sus unidades | El suyo | Sí |
| Instructor del club | Su agenda personal | No | No | Como en la firma en bloque; sin pantalla en este sprint | El suyo | Sí |
| Secretaría | Las de su alcance | Sí | Sí | Como en la firma en bloque | El suyo | Sí |
| Dirección de todo el club | Todas | Sí | Sí | Sí | El suyo | Sí |
| Dirección de un ministerio | Las suyas; las de todo el club, en lectura | Las suyas | Las suyas | A los de su ministerio | El suyo | Sí |
| Asociación y jerarquía | Como hoy leen las reuniones | No | No | Como hoy | No | No |
| Miembro de otro club, o sin sesión | No | No | No | No | Solo con un enlace secreto | No |

Cada fila tiene su prueba en el API: lo que se permite y lo que se niega.

## Contrato entre el API y la web

Los nombres de este apartado son los que usan los dos planes. Lo que no se nombra aquí no cambia.

- **Reunión.** `POST /clubs/{club}/meetings` y `PATCH …/meetings/{id}` admiten `starts_at` y `ends_at` (`"HH:MM"`),
  `ends_on`, `place` y `bring`; el `PATCH`, además, `held_on`, `cancelled` y `cancel_reason`. Toda salida de reunión
  gana esos campos, `cancelled_at`, `updated_at` y `time_zone` (la del club, o `null`).
- `DELETE /clubs/{club}/meetings/{id}`: 204; 409 `meeting_has_attendance`.
- `POST /clubs/{club}/meetings/{id}/repeat` con `{"until": "AAAA-MM-DD"}`:
  `{"created": [reunión…], "skipped": [{"held_on": "…", "reason": "duplicate_meeting"}]}`.
- **Plan.** `POST /clubs/{club}/meetings/{id}/plan`, `PATCH` y `DELETE …/plan/{item}`. Entrada:
  `{"unit_id": uuid|null, "kind": "CLASS"|"HONOR"|"NOTE", "program_id"?, "requirement_id"?, "honor_id"?, "note"?,
  "position"?}`. Salida, y cada elemento de `plan_items` en el detalle de la reunión:
  `{id, kind, unit: {id, name}|null, program: {id, name}|null, requirement: {id, label}|null,
  honor: {id, slug, name, image_url}|null, note, position, members, signed, ready, can_edit, can_sign}`.
  `members`, `signed` y `ready` cuentan solo en `CLASS` con requisito y solo a quien puede ver quien pregunta; `ready`
  es a cuántos se les puede firmar ahora.
- `GET …/plan/{item}/candidates`:
  `{"members": [{membership_id, name, unit: {id, name}|null, attendance, state}]}` con los `state` de D6.
- `POST …/plan/{item}/sign` con `{"membership_ids"?: [uuid…], "note"?}`:
  `{"signed": 3, "skipped": [{"membership_id": "…", "reason": "not_present"}]}`. 409
  `meeting_cancelled`; 409 `meeting_not_yet` si la reunión aún es futura; 422 `plan_item_not_signable` si el punto no
  es de clase con requisito.
- **Agenda de una persona.** `GET /api/v1/users/{user}/agenda?club_id=&from=&to=&locale=` (`locale` opcional, como
  en la carpeta en PDF: el enunciado de un requisito va por idioma):
  `{"club": {id, name, time_zone}, "entries": [{id, held_on, ends_on, starts_at, ends_at, kind, title, place, bring,
  programme, ministry, cancelled, cancel_reason, updated_at, plan: [{id, kind, scope: "all"|"unit", unit, program,
  requirement: {id, label, text}|null, honor, note, enrollment_id, done}]}]}`.
- **Calendario.** `GET` y `POST /api/v1/users/{user}/agenda/feed`: `{"url": "https://…/api/v1/agenda/feed/<secreto>.ics",
  "created_at": "…"}`; el `GET` sin enlace creado, 404 `feed_not_found`. `GET /api/v1/agenda/feed/{secreto}.ics`:
  `text/calendar; charset=utf-8`.
- **Club.** El perfil del club lee y guarda `time_zone`; un nombre que no existe, 422. 409 `club_time_zone_missing`
  al guardar una hora sin zona.
- **Canal.** `event: change` con `data: {"kind":"agenda","id":"<club>"}`.

**Precisiones al escribir los planes (31 dic 2026).** Valen para los dos:

- Toda salida de reunión trae también `cancel_reason`.
- `position`, en el `POST` y el `PATCH` de un punto, es el lugar (1 = el primero) que debe ocupar entre los puntos
  de la reunión: el API lo coloca ahí y renumera los demás. Reordenar es un solo `PATCH`.
- En la agenda de una persona, un `to` anterior a `from` es 422 `invalid_range`; un `to` a más de 180 días se
  recorta, sin error. Quien no tiene nada que ver con ese club recibe `entries` vacío.
- Códigos que se añaden: 403 `club_direction_only` (poner la zona sin ser la dirección del club); 422
  `invalid_hours`, `invalid_ends_on`, `not_cancelled`, `plan_item_shape` y `honor_not_available`; 409 `plan_full`
  (el punto 31). Una especialidad de otro ministerio responde el 409 `program_not_in_club_ministry` de las clases.
- Los motivos de salto de la firma son nueve: `not_found`, `out_of_reach`, `own_enrollment`, `closed`,
  `already_complete`, `hours_only`, `not_present`, `not_enrolled` y `not_allowed`.
- `POST …/repeat` y `POST …/agenda/feed` responden 200. El `GET` del perfil del club trae `time_zone` arriba del
  todo; una vez puesta se puede cambiar, no vaciar.

## Lo que se deja a quien construye

- El aspecto de «Agenda», sobre las piezas de `components/cq/desk/`, y su espécimen en la guía de estilo.
- La lista de zonas que ofrece la web (las de México primero).
- Los textos, y el idioma del calendario (el de la cuenta si lo guarda; si no, español).
- Si la agenda del miembro se guarda para verla sin señal, como el resto de su app. «Familia» sigue sin guardarse.
- Cómo se reordenan los puntos del plan en la pantalla.

## Riesgos

- **Las zonas horarias.** Un error aquí se nota como una hora de diferencia en el calendario. Las pruebas cubren una
  zona con horario de verano (`America/Matamoros`) y una sin él, a los dos lados del cambio.
- **Los calendarios tardan en refrescar.** Google Calendar vuelve a leer un calendario suscrito cada varias horas, y
  eso no lo controla el API: un cambio de última hora se ve enseguida en la app, no en el calendario.
- **La copia del plan.** Un plan guardado por el API antiguo entre la migración y el despliegue se quedaría en la tabla
  vieja. La copia no se vuelve a correr a ciegas, porque resucitaría un punto borrado ya con el API nuevo: tras
  desplegar, una consulta mira si algún plan antiguo cambió después de la migración (`updated_at`) y, si lo hay, se
  pasa a mano.
- **El canal** gana un tema que oye todo el club: más conexiones abiertas en un servidor pequeño.
- **`PUBLIC_BASE_URL`** del API tiene que ser su dirección pública con https, o el enlace del calendario sale mal.

## Listo cuando

1. La directora programa el sábado a las 16:00 con lugar y «qué llevar», añade una especialidad para todos y un
   requisito para una unidad, y la repite cuatro semanas.
2. Un niño de esa unidad lo ve en `dash.` y su papá en «Familia». Un miembro de otro ministerio no ve una reunión que
   es solo de ese ministerio. Ninguno recibe asistentes ni notas. Sin sesión, 401.
3. Con dos navegadores abiertos, la directora cambia la hora y la pantalla del niño cambia sola en menos de cinco
   segundos. La cancela y aparece «Cancelada».
4. El papá suscribe el calendario en su teléfono y la reunión sale a su hora. Regenera el enlace y el anterior
   responde 404.
5. El sábado el consejero pasa lista y firma a los presentes: quedan firmados los que vinieron y siguen esa clase; el
   ausente no. El consejero de otra unidad no puede.
6. Con la web publicada hoy contra el API nuevo, preparar una reunión sigue funcionando.
7. Las pruebas del API y de la web pasan, y el recorrido se hizo en local en un navegador a 375 px.

## Publicación

Primero la migración 042, que solo añade: el API publicado sigue funcionando con ella puesta. Después el API, y la
consulta que comprueba la copia del plan (Riesgos). Al final la web. La web nueva tolera el API anterior: si la agenda
responde 404, no enseña «Agenda».

La 042 se ensaya antes en una rama de la base, y en producción solo se aplica con la palabra del propietario.

## Revisión del diseño

Lo leyó un revisor independiente el 31 de diciembre de 2026, contra el código. De ahí salen: quién pone la zona
horaria (D1), la respuesta por miembro y los avisos de la firma (D6), que tapar el secreto en la ruta es trabajo nuevo
y lo que se acepta de los registros ajenos (D5), que la copia del plan no se repite a ciegas, la pantalla del tutor y
el instructor sin pantalla (D7).

## Confirmado por el propietario

El propietario aprobó el diseño entero el 31 de diciembre de 2026, con estas decisiones que se le presentaron como
tomadas por quien escribió el diseño:

- **Repetir cada semana** entra en este sprint, aunque no estaba en la lista.
- El miembro y el tutor ven el **programa del día**, pero no las **notas** de la reunión.
- **Cancelar o mover una fecha no manda aviso** hasta V4.
- El consejero **no** mueve ni cancela reuniones; solo la dirección y la secretaría.
- El director de un ministerio ve, en lectura, las fechas de todo el club.
- El enlace del calendario es **uno por persona**, y el del tutor trae lo de sus hijos sin nombres.
- La **zona horaria** del club la pone solo la dirección de todo el club; los demás no pueden poner hora hasta
  entonces.
- Firmar desde la reunión **avisa al miembro** igual que la firma en bloque de hoy.
- El secreto del calendario va en la dirección, y los registros de Render la guardan entera (D5).

Queda un dato por poner, ya en uso: la **zona horaria de Mahanaim**. La elige la dirección en pantalla la primera vez que abre
«Agenda».
