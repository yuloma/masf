# Recetas de operación con Make

Desde un checkout de MASF, `make` o `make help` muestra las recetas disponibles sin consultar Docker ni exigir una instalación. Se necesita GNU Make y Bash. Estas recetas operan el controlador de Docker Compose; para el servicio nativo se mantienen los comandos de systemd de la [guía de Docker](docker.md#autenticación-y-diagnóstico).

## Usar la instalación existente

Si existe `~/.local/share/masf-pilot/control`, las recetas lo reutilizan, incluidos sus manifiestos, credenciales y overrides. `MASF_ROOT` permite cambiar ese directorio; `MASF_CONTROL` selecciona explícitamente otro ejecutable compatible con `docker compose`. Es una ruta a un ejecutable, sin argumentos añadidos.

Para actualizar la web, `update` reutiliza también `$MASF_ROOT/observe` si existe. `MASF_OBSERVER_CONTROL` permite seleccionar otro wrapper del observador, con el mismo contrato. Si no hay wrapper del observador, busca el servicio `observer` en el proyecto del controlador. Solo recrea un observador que ya esté en marcha; una instalación sin web o con el observador detenido conserva esa situación. Los wrappers deben usar el mismo Engine local y la imagen del controlador que se construye.

```bash
make start
make ps
make status
make logs
make logs-follow
make doctor-offline
make doctor
make scan
make stop
```

`start` deja el controlador en segundo plano con la política de reinicio de Compose. `stop` detiene únicamente ese servicio y conserva configuración, SQLite y trabajos. `restart` lo recrea con la imagen local vigente; úsalo con la cola en reposo. `status` necesita el controlador en marcha; los diagnósticos y `scan` usan un contenedor efímero. `scan` siempre ejecuta `--dry-run`, por lo que no admite nuevas tareas.

```bash
make status MASF_CONTROL=/ruta/privada/control
make start MASF_ROOT=/ruta/privada/masf
```

Cuando no existe un wrapper, se usan los manifiestos `examples/docker/compose.yaml` y `engine.yaml` del checkout, con `--env-file /dev/null`. Las variables exportadas en el host o pasadas a Make eligen las rutas existentes. Las recetas no crean directorios ni sobrescriben el registro: prepara primero la instalación siguiendo [INSTALL.md](../INSTALL.md).

| Variable | Valor predeterminado sin wrapper |
| --- | --- |
| `MASF_ROOT` | `~/.local/share/masf-pilot` |
| `MASF_CONFIG_DIR` | `$MASF_ROOT/config`; debe contener `pilot.toml` |
| `MASF_STATE_DIR` | `$MASF_ROOT/state` |
| `MASF_JOBS_DIR` | `$MASF_ROOT/jobs` |
| `MASF_PROJECT` | `masf-control`; conserva el nombre de tu instalación |
| `MASF_CONTROLLER_IMAGE` | `masf-controller:pilot` |
| `MASF_DOCKER_SOCKET` | `/var/run/docker.sock`; se selecciona explícitamente ese Engine local |
| `MASF_UID`, `MASF_GID` | UID y GID del usuario actual |
| `MASF_DOCKER_GID` | Grupo del socket seleccionado |

Conserva las rutas absolutas y permisos de la [guía de despliegue](docker.md#desplegar-el-controlador). Sin wrapper, se utiliza `GH_TOKEN`, después `GITHUB_TOKEN` y, si faltan ambos, `gh auth token`. Exporta las rutas `MASF_CODEX_AUTH`, `MASF_CURSOR_AUTH` y/o `MASF_CLAUDE_AUTH` de los proveedores elegidos antes de arrancar o recrear el controlador. Un wrapper propio conserva su forma de preparar el entorno y debe apuntar a la misma instalación e imagen que se construye.

## Construir y actualizar desde la rama principal

`build` construye el controlador y el runner del checkout actual. El controlador incluye el SHA en su etiqueta OCI de revisión. El runner empaqueta las CLIs Linux ya instaladas en el host: por defecto Codex y Cursor. Selecciona los proveedores que usa tu registro.

```bash
make build MASF_PROVIDERS='codex cursor'
make build-controller
make build-runner MASF_PROVIDERS=claude
```

El runner y su base conservan los nombres del constructor existente, `masf-runner:pilot` y `masf-runtime:pilot`. El registro debe usar esa imagen del runner. Las construcciones seleccionan el mismo socket local `MASF_DOCKER_SOCKET` (por defecto `/var/run/docker.sock`), también al usar un wrapper propio. Construir no recrea el controlador.

Para actualizar, usa el checkout de operación en `main`, sin cambios locales ni commits propios pendientes de integrar. Espera a que la cola esté en reposo antes de comenzar; `update` recrea el controlador y no implementa un drenaje de trabajos. Conserva las mismas variables, credenciales y wrapper que usas al arrancar.

```bash
make status
make update MASF_PROVIDERS='codex cursor'
# Si el observador usa un wrapper en otra ubicación:
make update MASF_OBSERVER_CONTROL=/ruta/privada/observe
make logs
```

`update` obtiene la rama `main` de `origin`, comprueba que el HEAD local sea su antecesor y aplica únicamente un avance rápido. Rechaza ramas de desarrollo, HEAD separado, cambios locales —también archivos sin seguimiento— y commits locales que no estén en la rama remota. No cambia de rama, descarta archivos ni crea commits de merge. `MASF_REMOTE` y `MASF_MAIN_BRANCH` permiten seleccionar otro remoto o el nombre de la rama principal.

Después vuelve a cargar el script de la revisión descargada, identifica el observador activo, construye controlador y runner y valida el registro con `doctor --offline`. Recrea `controller` y después el observador activo con sus manifiestos y overrides existentes, sin arrancar dependencias del observador. Comprueba en el Engine que ambos contenedores están en marcha y ejecutan exactamente la imagen construida; muestra el SHA instalado para cada servicio. Así la web incorpora los cambios del checkout junto al motor. Si no encuentra un observador activo en los wrappers seleccionados, lo indica explícitamente. Finalmente muestra el controlador y los trabajos.

Si falla el fetch, la construcción o la validación, devuelve un error y no llega a recrear los servicios. Tras un fallo de construcción o validación el checkout ya puede estar actualizado y pueden haberse construido imágenes; corrige la causa y repite `make update`. Si falla la recreación o la comprobación de imagen del observador, devuelve un error aunque el controlador ya esté actualizado. Consulta `make ps`, `make logs` y los logs del wrapper del observador. Los bind mounts conservan el registro, el estado y las copias de trabajo durante la actualización. La receta conserva también los permisos de montaje y el modo de autenticación; los cambios de configuración que requieran otros overrides se preparan siguiendo la [guía de Docker](docker.md#montar-el-registro-para-administración-web).

## Comprobar los cambios

```bash
make check
make test
make smoke
make test-engine
```

`PYTHON=/ruta/al/venv/bin/python` selecciona el intérprete de `test` y `test-engine`; instala antes el paquete con sus dependencias en ese entorno. `test` usa GitHub y proveedores simulados, con las pruebas optativas de Engine desactivadas salvo que se activen en el entorno. `smoke` ejecuta la prueba independiente de aislamiento de PostgreSQL. `test-engine` activa las pruebas de checks y recuperación de procesos con Docker real y requiere las imágenes descritas en la [aceptación de I2](implementacion.md#i2--entregar-el-primer-pr-con-codex). Ambas recetas de Docker respetan las variables de subred de esa guía.

**Criterio de aceptación.** `python3 -m unittest tests.test_makefile -v` usa remotos Git temporales y ejecutables simulados, sin modificar el servicio real. Comprueba la ayuda sin instalación, la reutilización de los wrappers, las rutas de Compose, las operaciones de servicio, el avance al SHA remoto y la conservación del registro y estado. Cubre el observador en proyecto separado o compartido, el wrapper explícito y la conservación de un observador detenido. Verifica el rechazo de imágenes antiguas en ambos servicios, los errores de recreación del observador, los wrappers inválidos, los cambios locales, las ramas equivocadas, HEAD separado, commits locales y divergencias, y que un fallo de descarga, construcción o validación impida recrear el controlador. `make smoke` acredita por separado el aislamiento con un Engine local.

## Cambios en el registro privado

El TOML se conserva como fuente de configuración. Cada guardado web valida el registro completo con las reglas del motor y del observador. El observador guarda una copia anterior privada en `.<nombre del TOML>.previous`, normaliza el formato TOML al escribir y conserva las tablas, valores ajenos y excepciones locales. La copia anterior conserva también los comentarios y el formato originales. El directorio privado `.<nombre del TOML>.configuration` conserva los recibos y registros de los guardados. SQLite conserva el reconocimiento de las revisiones por el controlador junto al historial de trabajos y PR.

Coordina las ediciones externas que coincidan con un guardado. Los escritores pueden tomar un bloqueo exclusivo `flock` sobre `.<nombre del TOML>.lock` en el mismo directorio y sustituir el TOML de forma atómica mientras conservan el bloqueo. Mantén el archivo de bloqueo. Los cambios externos completados antes de un guardado invalidan la huella de la pestaña. Una modificación sin el bloqueo que coincida exactamente con la sustitución queda fuera de esta coordinación. Para restaurar la copia anterior, usa el mismo bloqueo y los permisos privados del registro.

| Ajustes | Momento de aplicación |
| --- | --- |
| Concurrencia y sondeo | Siguiente sondeo del controlador. Aumentar el límite permite ocupar las plazas nuevas. Reducirlo espera a que termine el trabajo ya iniciado y haya plaza. |
| Habilitación | Siguientes admisiones, despachos y sondeos ordinarios. Las integraciones ya iniciadas conservan su reconciliación. |
| Etiqueta, rama, roles locales o globales, imagen, protección, preparación, checks y perfil | Admisiones nuevas. El trabajo admitido conserva las entradas de su instantánea y las publica con su procedencia. |
| Pool Docker | Verificaciones de nuevos despachos. Los workers iniciados conservan su configuración y el ciclo de limpieza de sus reservas. Cambiar o retirar el pool no borra redes ni reservas vigentes; el asignador contrasta también las reservas de otros rangos. |
| Ejecutable, habilitación y modelo del proveedor, plazo, rondas y reintentos | Siguiente despacho o intento compatible según la etapa. Los intentos iniciados mantienen su configuración y las excepciones registradas. Un candidato que necesite otra revisión se comprueba bajo la configuración compatible. |
| Política y evidencia de integración | Siguiente evaluación del candidato. El motor vuelve a comprobar la política, proveedor, checks, base, head y protecciones vigentes antes de integrar. Se conserva la evidencia anterior. |
| Opciones y credenciales del observador | Reinicio del observador. |

La web permite editar `observer.actions`, `runner.image` y `docker.network_pool` con el mismo permiso `configure`, revisión esperada, copia anterior y recibo que el resto del registro. Para cambiar el modo del observador, revisa el modo guardado y los pasos del resumen. Preparar autenticación requiere una credencial externa con permiso `configure`; tras guardarla, reinicia con `--actions-token-file`. Si se pasa a modo local o deshabilitado, retira esa opción. En Docker, añade o retira `observer-authentication.yaml` al recrear el servicio. El proceso actual conserva su modo y sus permisos hasta ese reinicio. La imagen global solo cambia las nuevas admisiones que no tengan excepción local. Prepara el rango de red con el preflight del host antes de guardarlo; la validación web no consulta el Engine ni las rutas del host.

El valor por defecto de recuperación es 2 intentos y 30 segundos de espera. El de CI técnico es 2 reintentos y 60 segundos de espera. Una ronda funcional construye o corrige el candidato. Un reintento técnico repite una operación de CI. Cero intentos de recuperación o reintentos técnicos deriva el fallo a intervención según las reglas del motor. La espera técnica de CI admite cero segundos.

[Operación desde el dashboard](dashboard.md#administrar-la-configuración).
