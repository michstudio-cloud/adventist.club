# Clases cargadas — diseño (29 dic 2026)

Segundo punto del rumbo acordado el 26 de diciembre (`docs/dash/sprints.md` del repositorio web). Aprobado por el
propietario el 29 de diciembre de 2026.

## Para qué

Un club de Conquistadores, de Guías Mayores o de Jóvenes no puede hoy inscribir ni firmar una clase: el catálogo solo
tiene publicadas las seis de Aventureros. Lo demás son borradores de otra división (Conquistadores, de la División
Norteamericana; Guía Mayor, de la Asociación General) o no existe (Líder Juvenil). El propietario decidió que el
currículo es el de la **División Interamericana**, y que por ahora se carga **solo el enunciado de cada requisito, con
su fuente**.

Al terminar, el catálogo tiene en borrador, listas para publicar, las clases de la Interamericana de Conquistadores,
Guías Mayores y Líder Juvenil, y las pantallas que ya existen las enseñan bien.

## Lo que hay hoy (producción, leído el 29 dic 2026)

| Ministerio | Programas | Estado | Fuente |
| --- | --- | --- | --- |
| `adventurers` | 6 clases, 121 requisitos | PUBLISHED | mundoja.org (Interamericana) |
| `pathfinders` | 6 clases básicas y 6 avanzadas, 196 requisitos | DRAFT | Pathfinder Wiki (`authority` NAD) |
| `master-guides` | `guia-mayor` (CURRICULUM) | DRAFT | Pathfinder Wiki (`authority` GC) |
| `master-guides` | 5 certificaciones EMC (TRAINING) y 2 borradores «ejemplo, sustituir» | DRAFT | mundoja.org |
| `youth` | nada | — | — |

- **Nadie está inscrito en ninguna clase** (0 inscripciones con programa): se puede reescribir un borrador sin tocar a
  nadie.
- Las especialidades (809 de `pathfinders`, todas publicadas) tienen el nombre en español en `honors.name`.
- No hay pantalla ni ruta para crear o editar un programa: el catálogo se carga con importadores
  (`backend/migrations/import_*.py`), que escriben en borrador, y se publica con `--publish` o con
  `POST /programs/{id}/publish`.

## Fuente

`docs/curriculo-mundoja/data/*.json` del repositorio **web** (privado): 18 archivos, 397 requisitos y 411 incisos,
recogidos de mundoja.org el 7 de diciembre de 2026 y comprobados contra el texto original con `verify.py`. Forma de cada
archivo: `levels[]` → `sections[]` (`position`, `numeral`, `name`) → `requirements[]` (`position`, `text`, `options[]`
anidados, `app_kind`, `honors[]`, `choose`, `quantity`, `nature`, `notes`). `nature`, `app_kind` y `notes` son una
clasificación nuestra, no un dato de la fuente.

## Metas, lo que no es meta y lo que sería un fracaso

**Metas**
- Las clases de la Interamericana, en el catálogo, con el modelo de datos de hoy.
- Cada requisito guarda de dónde salió.
- Las pantallas que ya existen (catálogo, matriz del club, administración) las enseñan sin rarezas.

**No es meta**
- El cuadernillo virtual (actividades por requisito y revisión del consejero): es el sprint siguiente y rediseña
  incisos y «elige N».
- Cambiar el esquema de la base. **No hay migración.**
- Un editor de programas.
- Traducciones: solo español.
- Reglas nuevas de quién inscribe, firma o inviste.

**Sería un fracaso**
- Que un texto guardado no coincida con el de la fuente.
- Que los textos del currículo aparezcan en el repositorio del API, que es público.
- Que la carga toque un programa publicado, o a Aventureros.
- Que una clase no se pueda completar porque un requisito no se puede firmar.

## Caminos considerados

1. **Cargar con el modelo de hoy** (elegido). Un requisito de la fuente es una fila; los incisos van como renglones de
   su texto; «elige dos de los siguientes» se queda en el texto; la avanzada es un programa aparte que pide la básica.
   No toca la base y es lo que pidió el propietario («solo el enunciado»).
2. **Ampliar antes el modelo** (incisos como filas hijas, «elige N» como regla, nivel como columna). Más fiel, pero el
   cuadernillo virtual va a rediseñar justo eso con las actividades delante; hacerlo ahora sería hacerlo dos veces.
3. **Escribirlas a mano desde administración.** No existe editor, y son 300 requisitos.

## Decisiones

### D1 · Dónde viven los textos
Los archivos del currículo se quedan en el repositorio web, que es privado. El repositorio del API es público: recibe
**solo el código** del importador y sus pruebas, con datos inventados. El importador recibe la carpeta por argumento
(`--data-dir`), sin valor por defecto. Una prueba del API fija la lista de archivos de `backend/data` y
`backend/migrations/data`: falla si este sprint añade alguno. Antes de subir la rama, quien orquesta busca en ella
frases reales de la fuente y no debe encontrar ninguna (esa búsqueda no se guarda en el repositorio).

### D2 · Qué programas escribe

| Archivo de la fuente | Nivel | Ministerio | `slug` | `kind` | `issuer_level` | Orden | Hoy |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `pathfinders--amigo` … `--guia` (6) | BASIC | `pathfinders` | `amigo`, `companero`, `explorador`, `orientador`, `viajero`, `guia` | CLASS | CLUB | 1–6 | se reescribe el borrador |
| los mismos 6 | ADVANCED | `pathfinders` | `amigo-de-la-naturaleza`, `companero-de-excursionismo`, `explorador-de-campo-y-bosque`, `orientador-de-nuevas-fronteras`, `viajero-al-aire-libre`, `guia-de-vida-primitiva` | CLASS | CLUB | 11–16 | se reescribe el borrador |
| `master-guides--guia-mayor` | BASIC | `master-guides` | `guia-mayor` | CURRICULUM | ASSOCIATION | 1 | se reescribe el borrador |
| `master-guides--guia-mayor-avanzado` | BASIC | `master-guides` | `guia-mayor-avanzado` | CURRICULUM | ASSOCIATION | 2 | nuevo |
| `master-guides--guia-mayor-instructor` | BASIC | `master-guides` | `guia-mayor-instructor` | CURRICULUM | ASSOCIATION | 3 | nuevo |
| `youth-leader--lider-juvenil` | BASIC y SEMINARS | `youth` | `lider-juvenil` | CURRICULUM | ASSOCIATION | 1 | nuevo |

- Todos con `authority` `IAD`, `source` `mundoja.org`, `source_url` la página de la clase y `license`
  `© GC Youth Ministries, permiso pendiente` (la misma marca que llevan las de Aventureros ya publicadas).
- Nombres de las avanzadas: los de la tabla, en español, con «Compañero de Excursionismo» bien escrito (hoy dice
  «Excursionsimo»). La fuente no las nombra: solo dice «Sección avanzada».
- Líder Juvenil es un solo programa: después de las secciones de sus requisitos van las de sus seminarios.
- **No se tocan:** las 6 de Aventureros (publicadas y de la misma fuente), las 5 EMC (ya son de la Interamericana y
  tienen más detalle que la fuente nueva: los códigos de taller) ni los 2 borradores de ejemplo. Embajadores no tiene
  requisitos que cargar.
- La tabla vive en el código del importador: son nombres de clases, no textos del currículo.
- `code` (único por ministerio): un programa que ya existe conserva el suyo; los tres nuevos reciben uno nuevo.
- `description`: siempre se sobrescribe. Es la introducción del nivel (`levels[].intro`) cuando la fuente la trae, y
  vacía cuando no. La traen las avanzadas de **Viajero** y **Guía**, que en la fuente son solo dos y tres títulos de
  otro plan: sin esa introducción no se entienden. Esos títulos entran como requisitos FREE. También la trae Guía
  Mayor Instructor.
- Una sección sin requisitos en la fuente no se escribe (las hay en la avanzada de Orientador y en los seminarios).

### D3 · Reescribir en su sitio, y solo borradores
Como los importadores que ya existen: por (ministerio, `slug`), la última versión se reescribe **en su sitio** (mismo
`id`) solo si está en DRAFT y solo si el contenido cambió desde la última vez que este importador la escribió (huella en
`audit_log`, acción `PROGRAM_IMPORT`). Un programa PUBLISHED o ARCHIVED no se toca: se informa y se sigue. Al reescribir
se borran sus secciones (los requisitos y sus textos caen con ellas) y sus traducciones: los textos en inglés de la otra
división desaparecen de la base (siguen en `migrations/data/ay_classes.json`). Sin `DATABASE_URL` solo valida; con ella,
simulacro por defecto (una transacción y ROLLBACK) y `--commit` para escribir.

- La huella incluye los tipos y destinos ya resueltos contra la base (dependen de qué especialidades hay), no solo el
  archivo. «Sin cambios» exige además que la **última** escritura de ese programa (`PROGRAM_IMPORT`, de cualquier
  importador) sea de este.
- `import_ay_classes.py`, el importador de la otra división, reescribe cualquier borrador sin mirar: volver a correrlo
  desharía esta carga. Se le pone un freno: no reescribe un programa cuya `authority` es `IAD`; lo informa y sigue.

### D4 · Cómo se guarda un requisito
- **Una fila por requisito de la fuente**, no por inciso. `position` corre de 1 a N en el programa.
- **Rótulo** (`label`, 12 caracteres): numeral de la sección, punto, número del requisito en su sección: «II.3». Si la
  fuente no da numeral a la sección (todas las de Líder Juvenil, los prerrequisitos de Guía Mayor Avanzado e
  Instructor, la sección única de las avanzadas de Viajero y Guía), el número de orden de la sección en la fuente, en
  arábigos: «3.2». En los seminarios de Líder Juvenil, «S» y ese número: «S1.1». El rótulo es único dentro de su
  sección.
- **Texto** (`program_requirement_texts.description`, locale `es`): el `text` de la fuente y debajo sus incisos, uno por
  renglón. Los de primer nivel, en la forma que la web ya convierte en campos de respuesta («a. …», la letra sale de
  su posición); los de segundo nivel, con 4 espacios de sangría, y los de tercero, con 6. Ninguna palabra de la fuente
  se cambia, se resume ni se quita: lo único que se añade son esas letras y sangrías, y el requisito «Base» de abajo.
  Una prueba lo fija: quitando letras y sangrías, lo guardado es el texto de la fuente seguido de los de sus incisos.
- **Sección**: `name` el de la fuente; `slug` derivado del nombre.
- No se guardan `nature`, `choose`, `quantity` ni `notes`: no hay dónde, y los tres primeros ya están dichos en el
  texto. Tampoco los requisitos previos de la página ni los enlaces a cartillas.
- **Tipo** (`kind`):
  - **HONOR con especialidad**: la fuente lo clasifica como especialidad (`app_kind` HONOR), nombra **una sola**, pide
    una sola, y ese nombre coincide (sin mayúsculas ni acentos) con exactamente una especialidad publicada de
    `pathfinders`. Se esperan muy pocos enlaces (tres, al leer la fuente).
  - **PROGRAM**: ninguna sección avanzada de la fuente pide su clase básica, así que el importador pone en las seis,
    como primer requisito de su primera sección, uno propio: rótulo «Base», texto «Haber completado la clase de
    {nombre}.», fuente `adventist.club`, apuntando a la básica. De los 7 requisitos que la fuente clasifica como
    PROGRAM solo uno apunta a un programa: el prerrequisito de Guía Mayor Avanzado que pide estar investido de Guía
    Mayor (→ `guia-mayor`). El de Guía Mayor Instructor pide además años de servicio, y los cinco de las avanzadas de
    Viajero y Guía no nombran ningún programa del catálogo: FREE.
  - **FREE**: todo lo demás. También una especialidad que no se encontró, que es ambigua o que no está publicada;
    varias especialidades en un requisito; «dos especialidades de…»; y **todas las cantidades, las horas incluidas**.
- **Horas como FREE** (cambio respecto a lo dicho al aprobar): un requisito HOURS no lo puede firmar nadie, solo se
  cumple con horas registradas y aprobadas, y dos en la misma clase contarían las mismas horas. El catálogo no ha usado
  nunca ese tipo. Para un club que empieza, dejaría clases que no se pueden terminar.
- `evidence_required`: verdadero en HONOR y PROGRAM, falso en FREE (como en lo ya cargado).
- El importador **informa**, por programa, cuántos requisitos de cada tipo y la lista de especialidades nombradas que
  no enlazó y por qué.

### D5 · Especialidades de otro ministerio
Las especialidades viven en `pathfinders`. El código de hoy admite que un requisito de otro ministerio apunte a una de
ellas, de punta a punta (publicar mira solo el estado de la especialidad; se completa sola por el linaje de la
especialidad; las recomendaciones la usan tal cual), así que la regla de D4 vale igual para Guía Mayor y Líder Juvenil.
Se deja una prueba.

### D6 · Otros idiomas
Solo se escribe `es`. Con `?locale=en` o `pt-BR` el API ya devuelve el texto en español para un programa sin
traducción (lista, detalle y matriz): no hay nada que corregir. Se deja una prueba que lo fije.

### D7 · Publicar es aparte
Todo entra en borrador. El importador tiene `--publish`, con la misma comprobación que
`POST /programs/{id}/publish` (toda especialidad de destino, publicada) y, para una avanzada, que su básica esté
publicada o se publique en la misma corrida. **Publicar en producción lo decide el propietario después de verlas.**

### D8 · Cargar en producción sin la credencial
Además de escribir por `DATABASE_URL`, el importador puede escribir el mismo cambio como **un archivo SQL** de una sola
transacción (`--sql-out ARCHIVO`), calculado contra la base a la que está conectado (una copia de producción): así
quien lo aplica en producción no necesita la credencial en su máquina. El archivo lleva los textos: se escribe fuera
del repositorio del API. Un segundo modo, `--check`, compara lo que hay en una base con la fuente, requisito por
requisito (huella del texto), y sale con error si algo difiere.

### D9 · La web
- **Rótulos de la matriz del club.** Hoy antepone el número romano de la sección al rótulo, y saldría «II.II.3» (ya
  pasa con Aventureros). Regla: si el rótulo es solo un número con una letra opcional («3», «2a»), se antepone el
  romano; si no, se enseña tal cual. La matriz es la única pantalla que lo compone; las demás enseñan el del API.
- **Cabecera de sección de la matriz.** Hoy numera las secciones 1, 2, 3… en romanos por su orden, y con secciones
  saltadas o sin numeral diría «II» encima de «IV.1». Regla: el prefijo de la cabecera es lo que va antes del punto en
  el primer rótulo de la sección que tenga punto; si ninguno lo tiene, el romano del orden, como hoy.
- **Incisos anidados.** El lector de incisos (`lib/requirement-items.ts`) deja de leer en el primer renglón que no es
  «a. …», así que un renglón sangrado bajo «b.» dejaría a «c.» sin campo. Regla: un renglón sangrado (se mira la
  sangría antes de recortar) se salta y no corta la serie de letras; no es un inciso de primer nivel ni un campo.
- **Administración → Clases**: que enseñe los cuatro ministerios y los tipos que hay (clases de Aventureros y de
  Conquistadores, Guía Mayor y sus dos niveles, EMC, Líder Juvenil), con lo que ya hace: vista previa, publicar,
  archivar.
- **Catálogo y matriz**: que un miembro o el personal de `master-guides` o de `youth` vea sus programas donde hoy un
  Conquistador ve los suyos, hasta donde las reglas de hoy lo permiten. No se añade ningún permiso. Lo que las reglas
  de hoy no permitan (por ejemplo investir un programa de la Asociación desde el club) se anota, no se construye.
- **Escalera básica → avanzada**: la web deduce la pareja por el principio del `slug`; con los `slug` de D2 sigue
  valiendo. Se comprueba.
- `docs/curriculo-mundoja/README.md` deja de decir «sin confirmar en git» y explica cómo se carga.

## Lo que se deja a quien construye
- El nombre del módulo y de sus funciones, la forma exacta de los renglones sangrados, y cómo se deriva el `slug` de una
  sección.
- La tabla explícita de requisitos PROGRAM que no son «la básica de esta avanzada» (son 7 en la fuente: se leen y se
  decide cada uno; ante la duda, FREE).
- Cómo normalizar un nombre de especialidad para compararlo.
- Qué pantallas de la web componen rótulos, además de la matriz.

## Listo cuando
1. Sin base, el importador valida los 18 archivos y dice qué escribiría: 16 programas (6 + 6 + 3 + 1) y sus cuentas;
   Aventureros, EMC y Embajadores, «no se cargan» con su motivo.
2. Sobre una copia de producción, `--commit` reescribe en su sitio los 13 borradores (mismo `id`), crea 3, y no cambia
   ni una fila de Aventureros, de las EMC ni de los dos ejemplos. Una segunda corrida no escribe nada.
3. `--check` pasa: cada texto guardado es el de la fuente con sus incisos.
4. En local, publicadas: un miembro de Conquistadores se inscribe en Amigo; su consejero firma en la matriz; los
   rótulos dicen «II.3»; la avanzada pide la básica; la clase se puede completar firmando.
5. Con la app en inglés o portugués se ve el texto en español.
6. Administración enseña los cuatro ministerios.
7. Esta carga no añade al repositorio del API ningún texto del currículo (los de Aventureros y EMC que ya estaban ahí
   no son de este sprint).

## Publicación
No hay migración ni cambio de contrato: API y web se pueden publicar en cualquier orden. Después, la carga en
producción (borradores), ensayada antes en una copia; y publicar las clases, cuando el propietario lo diga.

## Pendiente del propietario
- El permiso de la División para estos textos. Quedan marcados «permiso pendiente», como los de Aventureros.
- Publicar las clases en producción.
- Si las horas de servicio deben contarse solas (tipo HOURS) cuando los clubes usen el registro de horas.

## Cambios al construir (29 dic 2026)

Lo que se decidió mientras se construía y completa o corrige lo de arriba. El detalle de uso está en el `ESTADO.md` de
cada repositorio.

**Carga (API)**
- Los incisos de segundo y tercer nivel llevan solo sangría (4 y 6 espacios); las letras «a. b. c.» son solo del primer
  nivel.
- «Pide una sola» especialidad quiere decir: sin cantidad o con cantidad 1, y sin «elige N».
- La carpeta de la fuente tiene que traer exactamente los 18 archivos conocidos, con los niveles conocidos. Un archivo
  de más o de menos detiene la carga entera, con su nombre.
- El requisito «Base» va en la primera sección de cada avanzada, antes del primero de la fuente.
- Códigos de los tres programas nuevos: `GUIA-MAYOR-AV`, `GUIA-MAYOR-IN`, `LIDER-JUVENIL`. Si otro programa del
  ministerio ya tiene el código, la carga se detiene antes de escribir.
- El archivo SQL (`--sql-out`) es una sola transacción: fija la codificación, comprueba con una guarda que la base es
  la misma sobre la que se calculó (los programas que escribe y aquello a lo que apuntan) y solo entonces escribe. Hay
  que aplicarlo de una vez, en una sola sesión. `--commit` pasa por la misma guarda.
- `--check` mira la última versión de cada programa, esté en borrador o publicada, y dice en qué estado están. Compara
  textos, secciones, rótulos, nombres, quién inviste, la fuente y la marca de permiso de cada requisito, y que los
  requisitos que piden otro programa apunten a él. No compara si un requisito quedó enlazado a una especialidad ni a
  cuál: eso depende del catálogo de especialidades del día.
- En producción la carga sigue los pasos de `docs/ESTADO.md` del API: copia previa como vuelta atrás, calcular y
  ensayar sobre una copia, aplicar, comprobar sobre una copia nueva; y publicar, cuando se decida, con un archivo
  calculado sobre una copia tomada después de la carga.

**Web**
- Un renglón es «anidado» si está **más sangrado que el renglón de «a.»**, no si tiene cualquier sangría: las
  especialidades publicadas guardan sus listas enteras con dos espacios y habrían perdido sus campos.
- Los campos por inciso ya no se comen los espacios ni los saltos de línea al escribir (pasaba antes de este sprint).
- Hay campos por inciso solo si **toda** la respuesta guardada tiene esa forma; una respuesta escrita antes en la caja
  única, también si era una lista a renglón seguido, se queda entera en su caja. Nada se reparte ni se pierde.
- Si un requisito se enseña con una caja o con campos se decide una vez, al abrirlo, y no cambia mientras se escribe.
- En la matriz del club, un programa que inviste la Asociación (Guía Mayor, Líder Juvenil) no ofrece «Investir» y dice
  por qué. Si no se sabe quién inviste, la matriz se porta como antes y el rechazo del API se lee en español.
- Administración → Clases tiene cinco grupos: Conquistadores, Aventureros, Guía Mayor, Certificaciones de Guías Mayores
  y Jóvenes.
- Una certificación terminada dice «investidura» donde «certificación» sería exacto: se deja para cuando se trabajen
  las certificaciones.
