# Entrada al club — diseño (26 dic 2026)

Primera parte del Sprint 3 de dash. La segunda (página pública del club) tiene su propio diseño.

## Para qué

El registro en el sitio propio de un club solo ofrece «Conquistador(a)», «Padre, madre o tutor» e
«Instructor(a)», y deja una cuenta suelta: la persona tiene que buscar el club y pedir unirse aparte.
Un club con varios ministerios (Aventureros, Conquistadores, Guías Mayores, Jóvenes) y con personal
(consejeros, secretaría, directiva) no cabe en esa pantalla. El propietario pidió que el registro
sirva «a todo el club».

**Listo cuando:** una persona nueva abre el sitio del club, se registra diciendo de qué ministerio
es (o que viene a servir), verifica su correo y su solicitud aparece en «Solicitudes» de la
dirección con su ministerio; la dirección la aprueba y el miembro queda con ese ministerio.

## Metas, fuera de alcance y lo que sería un fracaso

- Metas: (1) el registro en un sitio de club refleja los ministerios de ESE club; (2) quien viene a
  servir puede decirlo; (3) registrarse en el sitio de un club termina en una solicitud a ese club
  sin pasos aparte; (4) el club sabe a qué ministerio pertenece cada miembro.
- Fuera: la página pública del club (`/c/<slug>`), invitaciones con ministerio, alta de un menor por
  su tutor sin correo propio (hoy un menor se registra con su correo y su tutor autoriza), unidades
  por ministerio, cambios en el registro de los hosts de la plataforma.
- Fracaso: que registrarse dé un cargo (consejero, secretaría, director) sin que la dirección lo
  decida; que un menor aparezca ante el club antes de que su tutor autorice; que una solicitud
  llegue a la dirección desde un correo sin verificar; que la lista pública de clubes siga
  enseñando datos internos.

## Enfoques considerados

1. **Solo interfaz:** el formulario guarda el club en `next` y, tras verificar el correo, abre la
   hoja «Solicitar unirme». Barato, pero se pierde si la persona verifica en otro navegador o
   aparato (lo normal en un teléfono), y el ministerio seguiría sin guardarse.
2. **Intención en el servidor (elegido):** el registro guarda «quiere entrar a este club, en este
   ministerio»; al verificar el correo, el servidor crea la solicitud con las reglas de siempre. No
   depende del navegador y el ministerio queda en la membresía.
3. **Estado nuevo de membresía («pendiente de verificar»):** una sola tabla, pero toca la máquina de
   estados, sus índices únicos y todas las consultas que cuentan solicitudes abiertas. Más riesgo
   para lo mismo.

## Decisiones (del constructor; el propietario dijo «dale»)

- D1. El ministerio de una persona en su club vive en la membresía (`club_memberships.ministry_id`),
  no en la cuenta. Es nulo en las membresías anteriores y nunca obligatorio para aprobar.
- D2. La persona elige su ministerio al pedir entrar; la dirección o la secretaría pueden
  corregirlo al aprobar y después. No se valida por edad: las edades son solo una guía en pantalla.
- D3. «Sirvo en el club» es una pista (`requested_post`), nunca un permiso: el rol lo sigue dando
  quien aprueba, con las reglas de `can_grant_club_role`. Solo adultos.
- D4. La intención de entrar se guarda en una tabla propia y se consume al verificar el correo. Si
  la solicitud no se puede crear (el club dejó de recibir, tope de solicitudes), el correo queda
  verificado igual y la respuesta dice por qué no hubo solicitud.
- D5. Tutores: se registran como hoy; no son miembros del club y no generan solicitud.
- D6. El ministerio activo de la persona (el selector) toma por defecto el de su membresía.
- D7. Sin sesión, los nodos de la organización dejan de enseñar `metadata` en crudo y, para clubes,
  dirección y coordenadas (decisión del 24 de septiembre: el directorio de clubes no es público).

## Datos — migración `038_membership_ministry.sql` (aditiva e idempotente)

- `club_memberships.ministry_id uuid NULL REFERENCES ministries(id)`.
- `club_memberships.requested_post varchar(20) NULL`, con CHECK en
  `('COUNSELOR','INSTRUCTOR','CLUB_SECRETARY','OTHER')`.
- Tabla `signup_join_intents`: `user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE`,
  `club_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE`,
  `ministry_id uuid NULL REFERENCES ministries(id)`, `requested_post varchar(20) NULL` (mismo CHECK),
  `guardian_email` (mismo tipo que `club_memberships.guardian_email`) `NULL`,
  `message varchar(500) NULL`, `created_at timestamptz NOT NULL DEFAULT now()`.
- Una intención vale 30 días; pasada esa fecha se ignora y se borra.

Se aplica a mano en la base antes de publicar el API, como las anteriores.

## Contrato del API (nombres fijos: la interfaz depende de ellos)

Ministerio siempre viaja como su `slug` al entrar y como `{id, slug, name}` (`MinistryRef`) al salir.
`post` es uno de `COUNSELOR | INSTRUCTOR | CLUB_SECRETARY | OTHER`.

**C1. `GET /sites/resolve`** — dos claves nuevas en la respuesta:
`ministries: MinistryRef[]` (todos los del club, en el orden pathfinders, adventurers,
master-guides, youth; el resto por nombre) y `accepts_requests: bool`. `version` cambia cuando
cambia cualquiera de las dos. Nada más del club sale por aquí.

**C2. `POST /auth/register`** — campo nuevo opcional
`join: { club_id: uuid, ministry?: slug, post?: Post, message?: string(≤500) }`. Usa el
`guardian_email` que el registro ya tiene.

- Solo con `role` `STUDENT` o `INSTRUCTOR`, y sin `invitation_token`, `club`,
  `club_director_request` ni `event_director_request`: si no, 422 `join_not_allowed`.
- Club inexistente o no activo: 404 `club_not_found`. No recibe solicitudes: 409 `club_closed`.
- Sin `birth_date`: 422 `birth_date_required` (después de los códigos anteriores y antes de los de
  ministerio y cargo). Con menos de 18 años la persona es menor aunque `is_minor` venga en falso.
  `POST /memberships/requests` no la exige: las cuentas que ya existen pueden no tenerla.
- `ministry` debe ser del club: 422 `ministry_not_in_club`. Si el club tiene más de un ministerio
  es obligatorio: 422 `ministry_required`. Con uno solo, se toma ese.
- `post` de un menor (por la fecha o por `is_minor`): 422 `post_not_for_minors`.
- Menor sin `guardian_email`: 422 `guardian_email_required`.
- Todo se valida antes de crear la cuenta; cuenta e intención van en una transacción.
- La respuesta añade `join: { club_id, club_name, status: "AWAITING_VERIFICATION" }` (nulo sin `join`).

**C3. Verificar el correo** (`POST /auth/verify-email` y `POST /auth/verify-email-link`) — al
marcar la cuenta como verificada, en la misma transacción, se consume la intención con las reglas
de `request_to_join` (incluidos el correo de autorización al tutor y el aviso al club que ya manda
una solicitud normal). La respuesta añade `join`, nulo si no había intención:

- creada: `{ club_id, club_name, membership_id, status: "PENDING_CONSENT" | "PENDING_APPROVAL" }`
- no creada: `{ club_id, club_name, membership_id: null, status: "FAILED", reason }`, con `reason`
  uno de `club_closed | club_not_found | too_many_requests | recent_rejection | already_member | other`.

Un fallo al crear la solicitud nunca deshace la verificación. La intención se borra en ambos casos.
La respuesta «ya verificado» (doble clic) lleva `join: null`.

**C4. `POST /memberships/requests`** — `JoinRequestCreate` acepta `ministry?: slug` y `post?: Post`
con las reglas de C2 (mismos códigos). `JoinRequestOut` añade `ministry: MinistryRef | null` y
`requested_post: Post | null`.

**C5. Cola de solicitudes** (`GET /clubs/{id}/requests`) — cada fila añade
`ministry: MinistryRef | null` y `requested_post: Post | null`.

**C6. Decidir una solicitud** — el cuerpo de aprobar acepta `ministry?: slug` (422
`ministry_not_in_club`). Sin él se conserva el de la solicitud. El `role` que ya acepta no cambia.
«Aprobar todas» conserva ministerio y rol pedidos, y deja en la cola toda solicitud que lleve
`requested_post`: a quien viene a servir se le decide una por una.

**C7. Miembros** — las filas del padrón y `GET /memberships/me` añaden
`ministry: MinistryRef | null`. Cambiar el ministerio de un miembro activo:
`PATCH /clubs/{club_id}/members/{membership_id}/ministry` con `{ ministry: slug | null }`; dirección y
secretaría del club y la administración con alcance sobre él; auditoría `MEMBERSHIP_MINISTRY`.

**C8. Ministerio activo** — orden: la elección guardada mientras siga disponible; si no, el de la
membresía activa; si no, el principal del club; si no, `pathfinders`.

**C9. Nodos sin sesión** — `GET /org-nodes`, `/org-nodes/type/{t}`, `/org-nodes/{id}` y
`/org-nodes/{id}/children`, cuando quien llama no tiene sesión: `metadata` sale como `{}` y, en los
nodos de tipo club, `address`, `latitude`, `longitude`, `location`, `place_id` y `maps_url` salen
nulos. Las claves se conservan. Con sesión no cambia nada en esta vuelta. Antes de cambiarlo se
revisa qué pantallas sin sesión de la interfaz leen esos campos; si alguna necesita una clave de
`metadata` que no sea personal, se nombra una por una en una lista cerrada.
Un token presentado que no se puede leer (caducado, mal formado, de otro tipo o de una cuenta que no
existe) contesta 401 en estas cuatro lecturas, para que la interfaz lo renueve en vez de tomar el
nodo recortado por el completo. Una cuenta suspendida, o a la que le falta el segundo factor, cuenta
como sin sesión. Las cuatro llevan `Vary: Authorization` y, con sesión,
`Cache-Control: private, no-store`.

## Interfaz

**En el sitio de un club** (cuando `useSite()` da un club), el bloque «¿Quién eres?» del registro:

```
¿Quién eres?
  ( ) Aventurero(a)        4 a 9 años            ← uno por ministerio del club
  ( ) Conquistador(a)      10 a 15 años
  ( ) Guía Mayor           16 años en adelante
  ( ) Joven                Sociedad de Jóvenes
  ( ) Padre, madre o tutor Autorizo y acompaño a un menor
  ( ) Sirvo en el club     La dirección confirma tu cargo
        ¿En qué sirves?    Consejero(a) · Instructor(a) · Secretaría · Otro cargo
        ¿Con qué ministerio?  (solo si el club tiene más de uno)
Fecha de nacimiento        → si es menor, «Sirvo en el club» y «Padre…» se desactivan
                             y pide el correo del tutor
```

- La fecha de nacimiento sustituye a la casilla «Soy menor de edad» en el sitio del club: de ella sale
  si la persona es menor o adulta. El club solo ve la edad, nunca la fecha.

- Envío: con `join` va siempre `birth_date`.
  Miembro → `role: STUDENT` + `join{club_id, ministry}`; servir → `role: INSTRUCTOR` si eligió
  Instructor(a), si no `STUDENT`, + `join{club_id, ministry, post}`; tutor → como hoy, sin `join`.
- Si `accepts_requests` es falso: el formulario de hoy más «Este club no recibe solicitudes por
  ahora. Puedes crear tu cuenta y pedirlo después.», sin `join`.
- Tras registrarse con `join`: «Revisa tu correo. Al verificarlo, tu solicitud llegará a la
  dirección de {club}.»
- Pantalla de verificación, según `join`: «Tu solicitud llegó a la dirección de {club}.»;
  menor: «Le escribimos a tu tutor para que autorice. Después la verá la dirección de {club}.»;
  `FAILED`: el motivo en una frase y «Volver al inicio». Los enlaces de esa pantalla, en un sitio de
  club, vuelven a la portada del club y no al panel general.
- Hosts de la plataforma: el registro no cambia.

**Hoja «Solicitar unirme»** (cuenta ya creada): selector de ministerio si el club tiene más de uno
y, para adultos, «Vengo a servir» con las mismas cuatro opciones. Manda `ministry` y `post`.

**dash › Solicitudes:** cada fila enseña el ministerio y, si lo hay, «Quiere servir: Consejero(a)».
Al aprobar, el rol viene preseleccionado según la pista (Consejero → `COUNSELOR`, Instructor →
`INSTRUCTOR`, Secretaría → `CLUB_SECRETARY`, Otro → miembro) y el ministerio se puede corregir.

**dash › Miembros:** el ministerio de cada miembro, un filtro por ministerio (solo si el club tiene
más de uno) y «Cambiar ministerio».

Textos nuevos del sitio del club en `es`, `en` y `pt`; los del panel, fijos en español como el resto.

## Orden de publicación

Migración 038 → API → interfaz. La interfaz nueva tolera el API anterior (sin `ministries` en
`/sites/resolve` usa el ministerio principal y no manda `join`); el API nuevo funciona con la
interfaz anterior.

## Lo que queda al constructor

Nombres de funciones y archivos, forma de las pruebas, y dónde vive cada pieza siguiendo los
patrones de cada repositorio (router delgado → servicio; lógica pura en `lib/*.ts` con su prueba).
