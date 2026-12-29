# Dirección por ministerio — diseño (29 dic 2026)

Toca los dos repositorios: la web (`conquistadores.app`) y el API (`adventist.club`, carpeta
`backend/`). Este documento se copia igual en los dos.

## Para qué

Un club de la plataforma es una sola organización que trabaja con varios ministerios (Aventureros,
Conquistadores, Guías Mayores, Jóvenes). En la iglesia cada ministerio tiene su propio director, y
por encima de todos está el director JA. Hoy el panel solo conoce «la dirección del club»: quien
dirige ve y toca a todo el club, y desde el club no se puede invitar a otro director. El propietario,
mirando la ventana «Invitar» del club de prueba, pidió: «necesito para los directores de los otros
clubes, y director JA de la iglesia», y eligió que cada director de ministerio vea **solo su
ministerio**, y que **cada ministerio tenga sus propias reuniones y su propia lista**.

**Listo cuando**, en el club de prueba (cuatro ministerios):

1. La dirección del club invita por correo a la directora de Aventureros. Ella acepta, entra al
   panel y su etiqueta dice «Dirección de Aventureros». En Miembros, Solicitudes, Invitaciones,
   Reunión, Asistencia, Clases, Puntos, Horas y Oficiales solo hay gente y cosas de Aventureros.
2. Ella crea una unidad y una reunión: nacen en Aventureros. El director de Conquistadores no las
   ve; cada uno pasa su propia lista el mismo día sin pisar la del otro.
3. Si pide por el API una fila de otro ministerio recibe 404; si intenta un ajuste del club, 403.
4. La dirección del club invita al director JA. Él entra, ve todo el club y su etiqueta dice
   «Dirección JA».
5. La dirección del club sigue viéndolo todo, ahora con el ministerio en cada fila.
6. Un club donde nadie del personal tiene ministerio funciona exactamente igual que hoy.
7. Nadie puede cambiarse su propio ministerio, y la secretaría no cambia el del personal.

## Metas, fuera de alcance y lo que sería un fracaso

- **Metas:** (1) una sola regla de alcance, aplicada en el API a toda lectura y escritura del
  personal del club; (2) unidades, reuniones e invitaciones con ministerio; (3) invitar desde el
  club a un director de ministerio y al director JA; (4) etiquetas que digan el ministerio;
  (5) nada cambia para el personal sin ministerio.
- **Fuera:** los flujos de eventos que suponen un director por club (`link_director`, solicitudes
  de director, pases); los ajustes de la hoja de reunión, que siguen siendo uno por club; vistas
  comparativas por ministerio para la dirección del club (más allá de la etiqueta en cada fila y los
  filtros que ya existen); que una persona tenga dos ministerios; un nivel «iglesia» en el árbol de
  organizaciones; el relevo de la dirección del club, que sigue siendo de la administración;
  repartir datos antiguos (en producción hoy solo hay membresías de dirección, todas sin
  ministerio, y ninguna unidad ni reunión con dueño que repartir).
- **Fracaso:** que alguien con alcance de un ministerio lea o toque, por cualquier ruta, a una
  persona, unidad, reunión, invitación o solicitud de otro ministerio; que alguien pueda ampliar su
  propio alcance; que un club se quede sin nadie con alcance de club; que un club cuyo personal no
  tiene ministerio note algún cambio; que una lista de asistencia de un ministerio borre filas de
  otro.

## Enfoques considerados

1. **El alcance es el ministerio de la membresía, resuelto en el API (elegido).** La membresía ya
   tiene `ministry_id` (038). Con ministerio, el personal ve solo ese ministerio; sin ministerio, ve
   el club. Unidades, reuniones e invitaciones ganan su `ministry_id`. Una función de alcance
   decide en cada ruta. Es aditivo y no cambia nada para quien no tiene ministerio.
2. **Cada ministerio como un club aparte bajo un nodo común.** Usa el árbol que ya existe, pero el
   sitio, la marca, los dos espacios, la sesión y «una membresía activa por persona» están atados a
   un solo club, y el propietario ya decidió que el club es uno.
3. **Filtrar solo en la web.** No protege nada: el API seguiría entregándolo todo.

El propietario dejó el cómo a quien construye; se va con el 1.

## Decisiones

**D1 — Alcance.** Para una persona y un club, el alcance es `club` o `ministerio M`:

- `club` si es MASTER o administración de estructura con el club en su ámbito (como hoy);
- `club` si su membresía ACTIVE en ese club no tiene ministerio;
- `club` si el club tiene menos de dos ministerios;
- `ministerio M` en otro caso, con M = `club_memberships.ministry_id` de esa membresía.

Vale para todo el personal: CLUB_DIRECTOR, CLUB_SECRETARY, INSTRUCTOR y COUNSELOR. El alcance
**solo recorta**: cada permiso de hoy (`rbac.py`) sigue decidiendo qué puede hacer cada rol, y el
consejero sigue además limitado a sus unidades. El alcance se lee de la membresía, no de
`users.role`.

Un club de un solo ministerio queda, por la tercera regla, exactamente como hoy. Si la
administración le añade un segundo, su personal con ministerio pasa a alcance de ministerio en ese
momento: es lo que se quiere, y va en «Seguridad» como aviso.

**D2 — De qué ministerio es cada cosa.**

| Cosa | Su ministerio |
|---|---|
| Miembro, y todo lo suyo (puntos, horas, progreso, evidencias, perfil, cargo) | el de su membresía activa en el club |
| Solicitud de entrada | el de la membresía pendiente |
| Unidad | `club_units.ministry_id` (nuevo) |
| Reunión, y su asistencia, hoja y planes | `club_meetings.ministry_id` (nuevo) |
| Invitación | `club_invitations.ministry_id` (nuevo) |
| Clase | `programs.ministry_id` (ya existe) |

Lo que no tiene ministerio solo lo ve y lo toca el alcance `club`.

**D3 — Fuera de alcance.** En una lista, no aparece. Una fila pedida por su id responde 404 con el
mismo texto que hoy usa esa ruta para «no es de este club». Los totales y contadores cuentan solo
lo del alcance de quien pregunta.

**D4 — Lo que es del club entero** queda solo para el alcance `club`, con los roles de hoy: perfil
del club, logo, marca y sitios, ubicación y propuesta de ubicación, abrir o cerrar solicitudes,
ajustes de la hoja, y cambiar el ministerio de alguien. Con alcance de ministerio: `403` con código
`club_wide_only`. «Aprobar todas» sí queda para el alcance de ministerio, y aprueba solo las suyas.

**D5 — El ministerio ya da autoridad**, así que deja de ser un dato libre:

- `PATCH /clubs/{id}/members/{mid}/ministry` solo con alcance `club`.
- Si la fila es de personal (rol distinto de STUDENT), solo un CLUB_DIRECTOR sin ministerio o la
  administración. La secretaría sigue pudiendo cambiar el de un miembro.
- **El ministerio de una dirección no se cambia por esta ruta desde el club** (403), ni para
  dárselo ni para quitárselo: quitárselo crearía una dirección del club sin pasar por la
  administración, y dárselo degradaría a un igual. Una dirección de ministerio cambia de ministerio
  bajándola de rol y volviéndola a nombrar (D6). La administración sí puede.
- Nadie cambia el suyo (403).
- Al aprobar una solicitud, quien tiene alcance de ministerio no puede corregir el ministerio a
  otro (403).
- Al cambiar el ministerio de alguien, en la misma transacción sale de una unidad de otro
  ministerio y deja de ser consejero de unidades de otro ministerio. Una unidad sin ministerio no
  cuenta como «de otro»: ahí se queda.
- Sigue quedando en la auditoría (`MEMBERSHIP_MINISTRY`).

**D6 — Direcciones.** Hay tres, y las tres son el rol CLUB_DIRECTOR:

| Nombre | Qué es | Quién la concede | Cómo |
|---|---|---|---|
| Dirección del club | CLUB_DIRECTOR sin ministerio | la administración (como hoy) | como hoy |
| Dirección JA | CLUB_DIRECTOR sin ministerio + cargo `DIRECTOR_JA` | un CLUB_DIRECTOR con alcance `club`, o la administración | solo por invitación |
| Dirección de ministerio | CLUB_DIRECTOR con ministerio | un CLUB_DIRECTOR con alcance `club`, o la administración | por invitación o por cambio de rol en la nómina |

- En la tabla y en todo D6, «con alcance `club`» para conceder o tocar direcciones quiere decir
  **CLUB_DIRECTOR sin ministerio**: una dirección con ministerio no concede ni toca direcciones
  aunque su club tenga un solo ministerio y, por D1, lo vea entero.
- La dirección JA tiene exactamente los permisos de la dirección del club; el cargo solo cambia la
  etiqueta. Un cargo sigue siendo un título, nunca un permiso.
- Una dirección de ministerio solo existe en un club de dos o más ministerios
  (`422 ministry_direction_needs_ministries` al invitar o al cambiar el rol). La dirección JA, en
  cualquier club.
- Un CLUB_DIRECTOR sin ministerio puede cambiar el rol de una dirección de ministerio o darla de
  baja. Una dirección sin ministerio (del club o JA) no se cambia ni se quita desde el club.
- **Lo que le queda a una dirección de ministerio que deja de serlo.** Al bajarla de rol, la cuenta
  queda con el rol nuevo. Al darla de baja, la cuenta vuelve a STUDENT. En los dos casos
  `club_approval` y su fecha quedan vacíos, para que la persona pueda volver a entrar a un club.
  Es nuevo: hasta hoy el club no podía quitar a un director.
- La secretaría no concede ni toca direcciones. Una dirección de ministerio tampoco.
- Toda dirección nueva queda con los mismos efectos que hoy deja `_appoint_director`
  (`club_approval` aprobado, que abre el periodo de gracia, y su auditoría), también cuando la
  persona ya era miembro del club y lo que cambia es su membresía. Sigue valiendo «una persona no
  dirige dos clubes».
- **La administración sigue nombrando a la dirección del club, y esta siempre queda sin
  ministerio:** `PATCH /users/{id}` con rol CLUB_DIRECTOR y aceptar una invitación de organización
  CLUB_DIRECTOR vacían el ministerio de la membresía. Si la persona ya era miembro de ese club, su
  membresía cambia en el sitio en vez de fallar.
- **Siempre queda alguien con alcance `club`:** el último CLUB_DIRECTOR sin ministerio de un club
  no puede irse, ni ser dado de baja, ni recibir un ministerio (409, el aviso de hoy para el único
  director). Las direcciones de ministerio no cuentan para esto.

**D7 — Invitaciones del club.**

- Roles: STUDENT, COUNSELOR, INSTRUCTOR, CLUB_SECRETARY y, nuevo, CLUB_DIRECTOR.
- Campos nuevos: `ministry` (slug o `null`) y `post` (`"DIRECTOR_JA"` o `null`).
- Quien invita con alcance de ministerio: la invitación nace en su ministerio (si no lo manda, se
  pone; si manda otro, 403).
- Quien invita con alcance `club`: `ministry` es opcional y tiene que ser del club
  (`422 ministry_not_in_club`). Sin ministerio, la persona entra sin ministerio, como hoy.
- CLUB_DIRECTOR: siempre con correo y de un solo uso, como el resto del personal; solo la crea un
  CLUB_DIRECTOR con alcance `club` o la administración; lleva **o** un ministerio **o**
  `post = DIRECTOR_JA`, nunca los dos ni ninguno (`422 director_kind_required`). `post` solo vale
  con CLUB_DIRECTOR.
- `unit_id` tiene que ser una unidad del mismo ministerio (`409 unit_ministry_mismatch`).
- El tope de 20 vigentes pasa a contarse por club y ministerio (sin ministerio cuenta como uno más).
- Listar, revocar y renovar: según el alcance (D3).
- **Al aceptar:** la membresía nace con el ministerio de la invitación. Con CLUB_DIRECTOR, además lo
  de D6; con `DIRECTOR_JA`, además el cargo abierto.
- **Quien acepta ya es miembro ACTIVE de ese club.** Con una invitación de personal o de dirección,
  su membresía cambia de rol y de ministerio en el sitio, con la misma auditoría, **solo si quien
  invitó habría podido hacer ese cambio a mano sobre esa fila** (D5 y D6): una invitación nacida con
  alcance de ministerio solo mueve a gente de ese mismo ministerio; la de un CLUB_DIRECTOR sin
  ministerio mueve a cualquiera salvo a una dirección sin ministerio. En otro caso, y siempre con
  una invitación de STUDENT, el 409 de hoy («Ya eres miembro de este club»), sin gastar el enlace.
- La vista previa del enlace devuelve también `ministry` y `post`.

**D8 — Unidades.** `club_units.ministry_id`. Con alcance de ministerio nace en el suyo; con alcance
`club` es opcional. El nombre es único por club **y ministerio**. Un miembro solo entra a una unidad
de su mismo ministerio cuando la unidad tiene uno (`409 unit_ministry_mismatch`). El consejero de
una unidad con ministerio es personal de ese ministerio o personal sin ministerio.

El ministerio de una unidad se puede poner o cambiar después (`PATCH` de la unidad, campo
`ministry`), solo con alcance `club`, y solo si todos sus miembros activos ya son de ese ministerio
y su consejero es de ese ministerio o no tiene (`409 unit_ministry_mismatch` si no). Es la salida
para una unidad nacida sin ministerio.

**D9 — Reuniones.** `club_meetings.ministry_id`.

- Con alcance de ministerio la reunión nace en el suyo. Con alcance `club` es opcional; sin
  ministerio es «del club entero».
- **Consejeros.** Un consejero ve las reuniones del ministerio de alguna de sus unidades y las del
  club entero, y en todas pasa solo sus unidades, como hoy. Esto vale también para el consejero sin
  ministerio: para las reuniones manda el ministerio de sus unidades, no D1. La reunión que crea un
  consejero nace en el ministerio de sus unidades; si llevan más de uno tiene que decir cuál
  (`422 ministry_required`), y si ninguna tiene ministerio, nace sin él.
- La lista de una reunión con ministerio M son los miembros activos de M, y nadie más. Así guardar
  la lista (que reemplaza las filas) nunca alcanza a otro ministerio.
- La lista de una reunión del club entero son todos los miembros activos, como hoy. La ven y la
  pasan el alcance `club` y los consejeros (sus unidades); el personal con alcance de ministerio que
  no es consejero no la ve.
- **Cifras.** Los porcentajes, puntos e historial de una persona cuentan todas las reuniones en las
  que estuvo en lista, también las del club entero, y los ve quien ve a esa persona. Los totales
  de reuniones («N reuniones») cuentan las reuniones que ve quien pregunta.
- El ministerio de una reunión solo se puede poner o cambiar con alcance `club` y mientras no tenga
  ninguna fila de asistencia (409 si ya tiene).
- La identidad de una reunión (fecha, tipo, título) pasa a ser única por club **y ministerio**: dos
  ministerios pueden tener su reunión el mismo día.
- El plan de una unidad en una reunión con ministerio solo admite clases de ese ministerio.

**D10 — Lecturas y escrituras que pasan por el alcance.** Todas las del personal del club:

- Nómina, exportación CSV, cambio de rol, baja, unidad de un miembro, ministerio de un miembro.
- Solicitudes: listar, aprobar, rechazar, aprobar todas.
- Invitaciones (D7), unidades (D8), cargos, reuniones y asistencia (D9).
- Resumen de asistencia, horas de servicio, cola y decisiones de actividad.
- Puntos: dar y leer la semana. Puntaje del club: el personal con alcance de ministerio ve solo sus
  unidades; los miembros lo ven como hoy.
- Clases: con alcance de ministerio solo se ofrecen clases de ese ministerio; inscribir «a todos»
  son los miembros del alcance; matriz, firma e investidura, por miembro.
- Revisión de especialidades y portafolio: cola, revisar, emitir, ver portafolio y evidencias.
- Perfil de un miembro y `GET /users` del club.
- Eventos: una dirección de ministerio entra a las inscripciones del club solo en eventos de su
  ministerio. Lo demás de eventos no se toca.

**D11 — Avisos y nombres.** El aviso de solicitud pendiente llega a las direcciones con alcance
`club` y a las del ministerio de la persona. El de requisitos por revisar llega a quien hoy lo
recibe (direcciones e instructores verificados), recortado igual: los de alcance `club` y los del
ministerio de la persona. El nombre de director que
se enseña al tutor y el que va por defecto en un certificado es el de la dirección del ministerio
del miembro; si no hay, el de la dirección sin ministerio más antigua.

**D12 — Lo que el API le dice a la web.** `MembershipOut` (`GET /memberships/me`) gana:

- `scope`: `"club"` o `"ministry"` (el resultado de D1);
- `titles`: los cargos abiertos de esa membresía (por ejemplo `["DIRECTOR_JA"]`).

Unidad, reunión e invitación devuelven `ministry` (`{id, slug, name}` o `null`). No hay parámetros
nuevos de filtro: quien tiene alcance `club` filtra en pantalla, como ya hace la nómina.

## Datos — migración `040_ministry_reach.sql` (aditiva e idempotente)

- `club_invitations`: `ministry_id uuid NULL REFERENCES ministries(id)`; `post varchar(12) NULL`
  con `CHECK (post IN ('DIRECTOR_JA'))`; el `CHECK` de `role` admite también `CLUB_DIRECTOR`;
  `CHECK (post IS NULL OR (role = 'CLUB_DIRECTOR' AND ministry_id IS NULL))`.
- `club_units`: `ministry_id uuid NULL REFERENCES ministries(id)`; el índice único del nombre pasa a
  `(club_id, ministerio o vacío, lower(name))` entre las activas.
- `club_meetings`: `ministry_id uuid NULL REFERENCES ministries(id)`; `ux_club_meetings_identity`
  pasa a incluir el ministerio.
- `club_officers`: el `CHECK` de `title` admite `DIRECTOR_JA`.
- Sin relleno de filas. Vuelta atrás: quitar las tres columnas y restaurar los dos índices y los dos
  `CHECK`, después de borrar invitaciones CLUB_DIRECTOR y cargos DIRECTOR_JA.

## Web

- **Acceso.** `DashAccess` gana `scope` y `ministry`, leídos de `memberships/me`. `isDirector` sale
  de la membresía en las dos entradas del panel (`/dash` y `/panel/club`), no de `user.role`.
- **Etiqueta** (las cuatro apariciones del panel, la nómina y la pantalla de aceptar):

  | Rol | Alcance | Etiqueta |
  |---|---|---|
  | CLUB_DIRECTOR | club | «Dirección de club» (como hoy) |
  | CLUB_DIRECTOR | club, con cargo `DIRECTOR_JA` | «Dirección JA» |
  | CLUB_DIRECTOR | ministerio | «Dirección de Aventureros» |
  | CLUB_SECRETARY | ministerio | «Secretaría de Aventureros» |
  | INSTRUCTOR, COUNSELOR | ministerio | «Instructor(a) · Aventureros», «Consejero(a) · Aventureros» |

- **Invitar.** Opciones nuevas, solo para la dirección con alcance `club`: «Director(a) de
  ministerio» (pide el ministerio) y «Director(a) JA de la iglesia». Con alcance `club` y un club de
  varios ministerios, la ventana pide el ministerio: obligatorio para un miembro, y «Todo el club» o
  un ministerio para el personal. Con alcance de ministerio no se pregunta. El miembro se nombra
  según el ministerio («Aventurero(a)», «Guía Mayor»…). La fila de cada invitación y la tarjeta del
  enlace recién creado enseñan el ministerio.
- **Aceptar.** «Entrarás como Dirección de Aventureros», «…como Dirección JA».
- **Nómina.** Los filtros por ministerio solo con alcance `club`. «Cambiar ministerio» según D5. La
  hoja de rol ofrece «Dirección de <ministerio>» a la dirección con alcance `club`, para un miembro
  que ya tiene ministerio, y le deja cambiar o dar de baja a una dirección de ministerio.
- **Unidades y reuniones.** Con alcance `club` y varios ministerios, al crear se elige ministerio
  (en reuniones también «Todo el club»), y cada tarjeta lleva su ministerio. La portada de la
  dirección ya sabe enseñar varias reuniones del mismo día; la del consejero hoy elige una sola y
  tiene que dejar elegir cuando hay más de una. El formulario de la unidad deja poner su ministerio
  (D8).
- **Club y Solicitudes.** Con alcance de ministerio: el perfil del club se lee pero no se edita, no
  aparecen Marca, sitio ni ajustes de la hoja, ni el interruptor de solicitudes.
- **Copias sin señal del teléfono.** Su clave incluye el alcance, para que una copia de alcance
  `club` no se enseñe a la misma cuenta después de recibir un ministerio.
- **Idiomas.** Los textos nuevos en es, en y pt.
- «Familia» y la app del miembro no cambian.

## Seguridad

- El alcance se decide en el API con la membresía; la web solo deja de enseñar lo que el API ya
  niega.
- El ministerio del personal solo lo cambia quien está por encima (D5) y nadie el suyo.
- Las direcciones nacen por invitación con correo y un solo uso, y quedan en la auditoría con quién
  invitó. Un director del club ya puede crear a un igual (dirección JA): es lo pedido, y es nuevo.
- D6 impide que un club quede sin alcance `club`.
- Riesgo que queda: los flujos de eventos fuera de alcance eligen «el director» del club por nombre
  y no miran ministerios. Si la administración le quita un ministerio al club, el personal de ese
  ministerio se queda sin ver a nadie hasta que alguien le cambie el ministerio. Si le añade el
  segundo a un club que tenía uno, su personal con ministerio se estrecha en ese momento; y si lo
  deja en uno, una dirección de ministerio pasa a ver el club entero y sus ajustes (D4), aunque
  sigue sin poder tocar direcciones (D6).

## Orden de publicación

1. Migración 040 (aditiva; el API de hoy la ignora).
2. API. La web de hoy no manda `ministry` en invitaciones, unidades ni reuniones: nacen sin
   ministerio, como hoy. Ninguna membresía de personal en producción tiene ministerio, así que nadie
   cambia de alcance al publicar.
3. Web.

Para volver atrás: publicar la web y el API anteriores. Las filas con ministerio quedan visibles
para todo el personal del club, como antes de este cambio; las direcciones invitadas siguen siendo
CLUB_DIRECTOR del club entero, así que antes hay que cambiarles el rol o darlas de baja.

## Lo que queda al constructor

- Dónde vive la función de alcance y cómo se une a `reading_scope` / `recording_scope` y a las
  copias sueltas de ese recorte (nómina, puntos, cola de revisión, cola de actividad, `/users`).
- Cómo recibe `can_grant_club_role` el club y la fila sobre la que se actúa.
- La forma del cambio en el sitio al aceptar siendo ya miembro.
- Los nombres de componentes, pruebas, claves de texto y códigos de auditoría nuevos.
- Las maquetas de la ventana «Invitar», de la hoja de rol y del selector de ministerio.
- Una prueba del API que recorra, con una dirección de ministerio, cada ruta de D10 contra una fila
  de otro ministerio.

## Cambios al construir (29 dic 2026)

Lo que la construcción del API cambió o precisó sobre el texto de arriba. Donde no coincidan, vale
esto.

- **Hay una segunda migración, `041_club_approval_via.sql`** (columna `users.club_approval_via`),
  después de la 040 y también antes del API: sin ella falla toda lectura de `users`.
- **Una dirección que nombra el club no abre el periodo de gracia** (D6), sea de ministerio o JA:
  queda aprobada, pero esos días son un acto de la administración, y un club podría dárselos a quien
  quisiera.
- **Quien no tiene membresía activa cuenta como «del club entero»** en el club de su cuenta (D2): si
  no, el personal de un ministerio abriría por id a quien las listas no le enseñan.
- **La administración vacía el ministerio solo cuando de verdad nombra** (D6): un formulario que
  reenvía el rol que ya tenía no amplía el alcance de nadie.
- **La última dirección del club tampoco sale por otra puerta** (D6): ni por un traslado, ni por una
  solicitud que aprueba otro club, ni abriendo un club nuevo, si el suyo está activo y tiene dos o
  más ministerios. Un club con menos queda como estaba.
- **Solo cuenta como «alguien con el club entero» la dirección que nombró la administración** (D6):
  si contara una JA invitada por el club, un director entregaría el club sin la asociación
  invitándola y saliendo. La JA invitada sale cuando quiere.
- **Toda dirección que nombró el club se libera al terminar** (D6), también la JA: si no, quien deja
  el cargo no podría volver a entrar a ningún club.
- **Un enlace de dirección o de personal vale mientras quien lo hizo pueda hacerlo** (D7): no debe
  durar más que la autoridad de la que salió. Contesta como uno vencido.
- **`PUT …/meetings/{id}/attendance` contesta 404 si nombra a quien no está en la lista o al alcance**
  (D9), aunque ya tuviera una fila guardada: aceptarla diría que esa fila existe.
- **El ministerio de una reunión tampoco cambia mientras un plan suyo no encaje en el nuevo** (D9):
  si no, un ministerio vería por ella la clase de otro.
- **Un cargo fuera de alcance es el 404 de la ruta, y el cargo `DIRECTOR_JA` no se edita ni se cierra
  desde el club** (D6): la dirección JA no se cambia desde el club, y su título tampoco.
- **El cargo `DIRECTOR_JA` se cierra solo cuando acaba la dirección JA** (D6): si no, la página del
  club seguiría enseñando a quien ya no lo es.
- **El correo de requisitos por revisar tiene su tope de 12 horas por alcance** (D11): con uno por
  club, el aviso de un ministerio callaría el de los demás.
- **El director que lee el tutor, y el que va por defecto en un certificado, nunca es una cuenta
  suspendida o sin aprobar** (D11): el tutor leería el nombre de alguien que no puede responder. Si
  no hay otra, no sale ninguno.
- **Una fila fuera de alcance contesta lo que esa ruta contesta para la de otro club** (D3): en
  algunas rutas de una persona es un 403, no un 404, y cambiarlo delataría la diferencia.
- **Códigos que se añadieron**, para que la web distinga cada caso: `post_only_for_director` (422),
  `meeting_has_attendance` (409), `own_ministry` (403), `staff_ministry_forbidden` (403),
  `direction_ministry_forbidden` (403), `last_club_direction` (409) y `direction_title_fixed` (403).
