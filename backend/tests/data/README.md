DATOS DE PRUEBA. No son currículo oficial de nada y **no se cargan nunca en una base de
datos real**: existen sólo para que `tests/test_programs.py` ejercite
`migrations/import_programs.py` sin red y sin depender de las páginas descargadas de la wiki.

El contenido oficial vive fuera del repositorio hasta que una persona lo coteja con el manual
vigente (decisión D2) y entra por `migrations/data/programs/<ministerio>/<slug>.json`.

`event_roster_sample.csv` es un padrón SINTÉTICO (`{P}` = prefijo de la corrida) para
`tests/test_event_roster_import.py`, que ejercita `migrations/import_event_roster.py`.

`iad_curriculum/` imita la forma de la fuente de las clases de la Interamericana (mismos nombres de
archivo y de claves) para las pruebas de `migrations/import_iad_curriculum.py`. Todos sus textos,
secciones y especialidades son INVENTADOS y no se cargan nunca en una base de datos real; los de
verdad no están en este repositorio.
