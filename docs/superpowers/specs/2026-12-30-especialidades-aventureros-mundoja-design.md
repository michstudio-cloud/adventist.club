# Especialidades de Aventureros: el español, alineado con mundoja.org

Fecha: 30 de diciembre de 2026. Aprobado por el propietario en la conversación («pasar el español
de las especialidades de Aventureros al texto y los nombres de mundoja»).

## Qué y por qué

Las seis clases de Aventureros de la plataforma son el texto de mundoja.org, y piden
especialidades por el nombre que mundoja les da. El catálogo, en cambio, solo usaba mundoja en las
34 Espirituales: las otras 130 llevaban una traducción propia (hecha con IA) del *Adventurer Award
Book 2020*, con nombres propios. Resultado: la clase pide «Bloques» y el catálogo dice «Bloques de
construcción», y en 57 especialidades el requisito en español no es el que un club de la División
Interamericana encuentra en mundoja.

A partir de ahora **mundoja gobierna el español** de las 164: nombre y lista de requisitos. El
inglés sigue siendo el libro de la Asociación General.

## Metas, y lo que no se toca

- Las 164 fichas de mundoja en `adventurer_awards_mundoja_es.json`, copiadas tal cual por
  `fetch_mundoja_awards.py` (reproducible desde la caché de páginas).
- El importador carga la lista de mundoja siempre que la ficha sea de esa especialidad.
- No se corrigen erratas de mundoja: se copian y se listan para el propietario.
- No cambian: los `slug`, el inglés, las descripciones, las imágenes, los enlaces de las clases
  (van por `slug`), el pt-BR, ni las listas escritas en el editor (filas sin `source`).
- Fracaso aunque «funcione»: cargar bajo una especialidad los requisitos de otra.

## Enfoques

1. **Mundoja en todo, con una lista corta de fichas retenidas** (elegido). Una regla, un dato por
   ficha, y las excepciones a la vista en el importador con su motivo.
2. Solo los nombres. Deja las 57 listas que difieren; descartado por el propietario.
3. Corregir a mano lo que mundoja trae mal. Rompe el «copiado tal cual» y nos hace autores de un
   texto ajeno; descartado.

## Decisiones

- **Emparejamiento por contenido, no solo por nombre.** El cotejo por nombre unió «Aves» de mundoja
  con `birds` y «Pajaritos» con `feathered-friends`; por contenido (y por clase) es al revés:
  «Pajaritos» es *Birds* (Aves Madrugadoras) y «Aves» es *Feathered Friends* (Rayos de Sol). El mapa
  lo recoge así y una prueba compara cada ficha con todas las especialidades.
- **Ficha retenida: `swimmer-iii`.** La página «Nadador III» de mundoja trae los requisitos de
  raquetas de nieve. Conserva la traducción del libro y el nombre de mundoja.
- **Las tres Espirituales con otra versión** (Amigo de Jesús, Temperancia, Mayordomo sabio) pasan a
  la lista de mundoja, como las demás. Desaparece `--mundoja-always`.
- **Nombres**: las palabras de mundoja, con las mayúsculas de la plataforma (solo la primera y los
  nombres propios), como ya se hacía en las 34. Cuando la página de la clase que pide la
  especialidad la nombra distinto que su ficha (8 casos), vale el nombre de la clase, que es el
  que el dirigente lee al lado. `birds` se queda con «Pajaritos»: la clase la llama «Aves
  Madrugadoras», que es el nombre de la clase.
- **El lector de fichas** aprende cuatro cosas, cada una con su prueba: las pestañas escritas como
  `{tab …}` (Lectura I–IV), la frase de cierre de esas fichas, la etiqueta «Categoría: …» pegada a
  un requisito y los incisos en dos columnas.
- La traducción del libro se queda en `adventurer_awards_es.json`: da las introducciones y la
  lista de la ficha retenida.

## Efecto en una base ya cargada

El importador reemplaza las listas de una especialidad cuando cambia su contenido, y eso cambia los
identificadores de sus requisitos. En producción no hay inscripciones, avances ni certificados de
estas 164 (comprobado el 30 de diciembre de 2026), así que nadie pierde nada. Se ensaya antes en
una copia y la carga en producción la decide el propietario.

## Para el propietario

Erratas de mundoja que se copian tal cual, ayudas publicadas en la web que describen pasos que
cambian, y la página «Nadador III»: van en el informe de la carga.
