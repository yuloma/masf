# MASF en Docker y proyectos que usan Compose

El controlador se puede instalar en un contenedor o en un entorno virtual de Linux. En ambas instalaciones cada repositorio podrá ejecutar sus comprobaciones en una imagen individual o en un conjunto de servicios Compose. Un solo controlador podrá mantener repositorios de ambos tipos y repartir los roles entre Codex, Cursor y Claude Code.

| Pieza | Dónde se ejecuta | Qué conserva |
| --- | --- | --- |
| Controlador | Contenedor central o proceso nativo. Lee issues, lanza trabajos y publica PR. | Configuración privada, SQLite, resultados de etapas y referencias de recuperación. |
| Agente de un rol | Contenedor desechable con la CLI asignada y acceso al checkout según el rol. | El controlador recoge el plan, los cambios o la revisión antes de retirar el contenedor. |
| Comprobaciones del proyecto | Contenedor individual o servicios hermanos creados en el mismo Docker Engine local. El controlador ejecuta `setup` y `checks` en el servicio configurado. | Los logs filtrados y códigos de salida por SHA. Los volúmenes de prueba se descartan al finalizar esa ejecución. |

## Desplegar el controlador

El [manifiesto central](../examples/docker/compose.yaml) describe el despliegue. La imagen local `masf-controller:pilot` instala el ejecutable `masf`. También puedes probar el [perfil de proyecto](#probar-el-perfil-sin-instalar-masf) independientemente del controlador.

Para consultar el estado por HTTP desde el mismo host, usa el [despliegue del observador](observacion.md#despliegue-en-docker), que monta la configuración y el estado para lectura.

En el host del piloto se necesita Linux con Docker Engine local y el plugin Docker Compose con soporte de `up --wait`. La imagen de I1 incluye MASF, sus dependencias, Git y `gh`. Desde I2 incluye también el cliente Docker y el plugin Compose. Las CLIs de IA van en las imágenes de los agentes. El host puede ejecutar el piloto contenedorizado con Docker y las utilidades habituales de Linux, aunque carezca de Python, PHP, PostgreSQL o un editor abierto.

Desde la raíz de un checkout de MASF, prepara tres directorios privados del operador. Usa rutas absolutas, distintas y sin enlaces simbólicos. Mantén esta configuración en el host que ejecuta el daemon.

```bash
masf_root="$HOME/.local/share/masf-pilot"
export MASF_CONFIG_DIR="$masf_root/config"
export MASF_STATE_DIR="$masf_root/state"
export MASF_JOBS_DIR="$masf_root/jobs"
export MASF_UID="$(id -u)" MASF_GID="$(id -g)"
install -d -m 700 "$masf_root" "$MASF_CONFIG_DIR" "$MASF_CONFIG_DIR/profiles" "$MASF_STATE_DIR" "$MASF_JOBS_DIR"
test -e "$MASF_CONFIG_DIR/pilot.toml" || install -m 600 examples/factory.toml "$MASF_CONFIG_DIR/pilot.toml"
test -e "$MASF_CONFIG_DIR/profiles/postgres.yaml" || install -m 600 examples/profiles/postgres.yaml "$MASF_CONFIG_DIR/profiles/postgres.yaml"
control=(docker compose --env-file /dev/null -p masf-control -f examples/docker/compose.yaml)
"${control[@]}" config --quiet
```

### Preparar rangos de red

El Engine puede quedarse sin subredes automáticas aunque tenga redes sin endpoints. Si ocurre, configura un pool en el TOML privado y, para una instalación contenedorizada, una subred aparte para el proyecto del controlador. El operador elige ambos rangos para el Engine, el host, su LAN y sus VPN. Estos CIDR ilustran el formato.

```toml
[docker.network_pool]
cidr = "10.250.0.0/16"
prefix_length = 24
```

Ese ejemplo divide el CIDR IPv4 canónico en hasta 256 bloques /24 antes de exclusiones. El prefijo de cada bloque debe ser un entero entre el prefijo del CIDR y 30. Dimensiona cada bloque para los endpoints simultáneos de una red y el número de bloques para todas las redes de los checks concurrentes. Sin esta tabla, los perfiles conservan su IPAM aprobado y Docker asigna las redes que no lo declaran.

Ejecuta la comprobación antes de crear el controlador o de habilitar por primera vez el pool, con Python 3.11 y las dependencias del paquete disponibles en el host. En una instalación nativa puedes omitir `MASF_CONTROL_SUBNET` y el override. Para un proyecto con otro nombre, pasa el mismo valor a `-p` y al argumento `--project`.

La sección **Instalación** del dashboard también permite crear, cambiar o retirar este pool. Antes de guardar un rango nuevo, ejecuta el preflight en el host con una copia privada del TOML que contenga el rango propuesto. La validación web es estructural y el observador sigue sin socket Docker. Cambiar el pool no modifica las reservas ni los manifiestos congelados de workers ya iniciados; las verificaciones de nuevos despachos usan el pool vigente y el asignador contrasta el inventario del Engine y todas las reservas, incluidas las de rangos anteriores. Retirar el pool tampoco retira sus redes: la limpieza de cada intento conserva su contrato original.

```bash
export MASF_CONTROL_SUBNET=10.249.0.0/24  # Sustituye por la subred aprobada
python3 -m masf.cli --config "$MASF_CONFIG_DIR/pilot.toml" network-preflight
control+=(-f examples/docker/controller-network.yaml)
"${control[@]}" config --quiet
```

El preflight consulta el Engine seleccionado mediante `DOCKER_HOST` y usa `ip -j -4 route show table all` desde el host. Detecta solapamientos entre los dos rangos, las redes existentes y las rutas IPv4 específicas. Si el controlador ya tiene una red, usa su CIDR vigente al habilitar el override. El preflight comprueba el CIDR y las etiquetas antes del arranque. Desde un contenedor, el inventario de rutas describe su espacio de red. Ejecuta el preflight en el host o sustituye la lectura de rutas con el inventario explícito del operador, repitiendo `--host-network CIDR` para cada rango relevante del host, la LAN y las VPN. Repite la comprobación si cambian esas rutas. El asignador verifica en cada reserva las redes presentes en el Engine.

Otra opción administrativa consiste en ampliar `default-address-pools` en la configuración de `dockerd`. Por ejemplo, una entrada con `base` igual a un CIDR libre y `size` igual a 24 ofrece bloques /24 a las redes automáticas del Engine. El administrador debe dimensionar los pools, comprobar solapamientos y planificar la aplicación de ese cambio al servicio compartido. MASF conserva la configuración y las redes del daemon. [Configuración de dockerd](https://docs.docker.com/reference/cli/dockerd/#daemon-configuration-file).

El controlador monta la configuración en `/etc/masf` para lectura y el directorio completo de estado en `/var/lib/masf` para que SQLite, sus ficheros auxiliares y la evidencia sobrevivan a la recreación del contenedor. `MASF_JOBS_DIR` se monta en **la misma ruta absoluta dentro y fuera del controlador**. Docker resuelve un bind mount en la máquina del daemon. Así el servicio `app` recibe el checkout de esa tarea incluso cuando el comando Compose parte del controlador. El operador concede a los UID del agente y de los servicios acceso solo a los archivos que precisan dentro de cada checkout. [Bind mounts de Docker](https://docs.docker.com/engine/storage/bind-mounts/).

Una vez construida la imagen del incremento, se podrán ejecutar los comandos siguientes en la misma sesión. Para consultar GitHub, el controlador recibe `GH_TOKEN` desde el entorno del operador. `doctor --offline` se podrá ejecutar sin token ni socket en el controlador. La [extensión de acceso al motor](../examples/docker/engine.yaml) se añade a partir de I2.

```bash
"${control[@]}" run --rm controller doctor --offline          # I1
"${control[@]}" run --rm controller scan --dry-run           # I1, con acceso a GitHub
export MASF_DOCKER_SOCKET="${MASF_DOCKER_SOCKET:-/var/run/docker.sock}"
export MASF_DOCKER_GID="$(stat -c %g "$MASF_DOCKER_SOCKET")"
control+=(-f examples/docker/engine.yaml)
"${control[@]}" config --quiet
"${control[@]}" run --rm controller run --once              # I2
"${control[@]}" up -d controller                            # I4
"${control[@]}" exec -T controller masf --config /etc/masf/pilot.toml status
```

El socket da al controlador de confianza capacidad para administrar ese Engine. El controlador lanza los contenedores de agentes y los servicios del proyecto como hermanos. Ninguno de ellos recibe el socket, el estado de MASF ni la credencial de GitHub. Cada adaptador recibe únicamente su autenticación y los checks usan credenciales desechables del proyecto. La instalación inicial cubre un Engine local con rutas y permisos comprobados. Un daemon remoto o con reasignación de UID necesita validar por separado el almacenamiento y los permisos. [Seguridad del daemon](https://docs.docker.com/engine/security/).

En la instalación nativa, `MASF_JOBS_DIR` permite elegir la misma ruta de trabajo. Su valor predeterminado será `${XDG_DATA_HOME:-$HOME/.local/share}/masf/jobs`. El controlador leerá la autenticación de cada proveedor desde la configuración privada del operador y entregará al contenedor del rol solo el dato que requiera su adaptador. Los archivos del TOML y el directorio completo de configuración quedan fuera de los contenedores de tarea.

## Registrar un proyecto que se ejecuta en contenedores

En `[[repositories]]`, el bloque opcional `[repositories.compose]` escoge el entorno de `setup` y `checks`. `files` es una lista ordenada de manifiestos y overrides del operador, relativa al directorio del TOML. `service` identifica el servicio de ejecución en el modelo combinado. Si se omite el bloque, las comprobaciones usan `runner_image` del repositorio o `runner.image` global. La asignación de proveedores es independiente del entorno de pruebas. [Dos registros completos](../examples/factory.toml).

Para incorporar un proyecto existente, se puede tomar su Compose de una revisión aprobada y adaptar una copia en la configuración central. Allí se revisan las actualizaciones. Por ejemplo, en Laravel se seleccionaría el servicio `app` de un perfil con su base de datos de pruebas y se registraría `checks = [["php", "artisan", "test"]]`. La fábrica utiliza una copia de trabajo del SHA y su propia base de datos. El stack que el desarrollador tenga levantado puede seguir funcionando.

Antes de crear recursos, el controlador aplicará las siguientes comprobaciones al perfil y al checkout.

- Resolver los archivos del perfil dentro del directorio privado de configuración, comprobar permisos y enlaces, registrar el contenido aprobado (incluidos overrides) y su huella por intento. Ejecutar Compose desde ese directorio de confianza con `-f` explícitos en orden, `--project-directory` explícito, `--env-file /dev/null` y un entorno de variables permitido. El controlador calcula `MASF_WORKSPACE` a partir de la copia del SHA. Ni un fichero `.env`, ni un manifiesto, ni una variable aportados por la rama o la issue pueden alterar cómo se lanza Compose.
- Validar el modelo efectivo antes de `up`. Cada proyecto usa red y volúmenes propios, puertos internos por nombre de servicio y, si hacen falta puertos en el host, asignación dinámica. Un `container_name` fijo, un puerto fijo del host, un recurso externo o con nombre global, un socket, accesos al host fuera del checkout o privilegios de host bloquean el perfil con un diagnóstico. En el piloto se usan ficheros autocontenidos, sin `include`, `extends`, `env_file` ni secretos del host. Se comprueban las rutas antes de dejar que Compose resuelva referencias externas. [Modelo de confianza de Compose](https://docs.docker.com/compose/trust-model/).
- El perfil puede montar el checkout en una imagen de pruebas conocida o construir la imagen del proyecto con un contexto limitado a esa copia. Una imagen construida para una verificación usa un nombre propio de la ejecución. La receta del proyecto se ejecuta con los permisos del constructor aislado y sin credenciales de publicación, sockets ni directorios de otros trabajos. Si el proyecto necesita dependencias o servicios externos, el operador los declara en su perfil de pruebas.

### Ciclo de una verificación

1. Preparar una copia limpia del SHA y un nombre Compose único. Guardar nombre, SHA, perfil efectivo y ruta antes de crear recursos. Con un pool configurado, el controlador inventaría el Engine y persiste una reserva atómica en `network-pool/` dentro del estado privado. Reserva un bloque por cada red efectiva, incluida `default` cuando es implícita. Congela un override con el IPAM generado y las etiquetas de propiedad fuera del checkout y guarda sus huellas junto a las de los perfiles aprobados. Conserva las propiedades de las redes, como `internal`. Con pool, cada IPAM aprobado debe declarar un único bloque IPv4 del tamaño configurado, dentro del pool y libre. Los perfiles con otras combinaciones reciben un diagnóstico antes de arrancar. Base y candidato usan copias, proyectos y volúmenes independientes incluso en el mismo trabajo.
2. Levantar el perfil con `docker compose … up -d --build --wait --wait-timeout N`. Los servicios de los que depende una prueba de disponibilidad declaran `healthcheck`. Aplicar también el plazo de etapa a la construcción, los comandos y las operaciones del cliente. Ejecutar cada lista de argumentos en orden con `docker compose … exec -T SERVICIO <argv>`, desde el `working_dir` del servicio. Conservar código de salida, comando, SHA y logs filtrados. Una dependencia que no arranca se registra como fallo de infraestructura. Un check fallido del candidato sigue las rondas previstas. [Inicio y espera](https://docs.docker.com/reference/cli/docker/compose/up/) · [Ejecución sin TTY](https://docs.docker.com/reference/cli/docker/compose/exec/).
3. En éxito, fallo, cancelación o recuperación tras caída, detener únicamente ese proyecto con `docker compose … down --volumes --remove-orphans`. Si el perfil construye una imagen, añadir `--rmi local` para retirar la imagen con nombre generado por Compose. Las imágenes del perfil con nombre explícito se conservan. Con pool, verificar el Engine, el manifiesto congelado, la vigencia del trabajo y las etiquetas de propiedad antes de retirar recursos. El registro de estado conserva la reserva hasta que una consulta al Engine confirma la retirada de las redes. Si falla `down` o esa consulta, quedan la reserva, los perfiles y los dos errores cuando también falló la comprobación. Tras reiniciar, el controlador reintenta las limpiezas de su trabajo y reconcilia las reservas inactivas antes de asignar otros bloques. Los registros de limpieza anteriores conservan su formato. [Nombres de proyecto](https://docs.docker.com/compose/how-tos/project-name/) · [Retirada de recursos](https://docs.docker.com/reference/cli/docker/compose/down/).

## Probar el perfil sin instalar MASF

Desde la raíz del repositorio, consulta la ayuda con `bash examples/docker/smoke-profile.sh --help` (o `-h`). La ayuda se muestra sin acceso a Docker.

Desde un host Linux con Docker y Compose, `bash examples/docker/smoke-profile.sh` prueba el [perfil de PostgreSQL](../examples/profiles/postgres.yaml) sin credenciales de GitHub ni de IA. Requiere Python 3.11 con PyYAML y la imagen local `postgres:17-alpine`. Ejecuta `psql` desde `app` contra `db`, crea una tabla en dos proyectos simultáneos y escribe una fila en la base. Comprueba que el candidato empieza vacío y que la base conserva su fila. Al salir retira los dos proyectos y sus volúmenes. Las credenciales de ejemplo solo abren la base efímera de este perfil, que usa una red interna sin puertos publicados.

El [workflow del piloto](../.github/workflows/docker-pilot.yml) valida con `docker compose config` el manifiesto central solo, con la extensión de acceso al motor y con el override de subred del controlador. Después ejecuta el mismo script en un runner Linux de GitHub al cambiar los manifiestos o la prueba.

## Autenticación y diagnóstico

El servicio arranca con la credencial de GitHub del controlador. Para cada proveedor asignado, exporta la ruta en el host del archivo de autenticación de su CLI antes de crear el controlador. El runner recibe ese archivo por separado y trabaja con una copia en memoria durante la etapa.

| Proveedor | Distribución Linux para la imagen | Archivo de autenticación en el host |
| --- | --- | --- |
| Codex | Binario independiente y sus auxiliares | `MASF_CODEX_AUTH=$HOME/.codex/auth.json` tras `codex login` |
| Cursor | Directorio de la versión instalada de Cursor Agent | `MASF_CURSOR_AUTH=$HOME/.config/cursor/auth.json` tras `agent login` con almacén de archivo |
| Claude Code | Instalación nativa de `claude` | `MASF_CLAUDE_AUTH=$HOME/.claude/.credentials.json` tras autenticar la CLI en Linux |

`doctor` comprueba la lectura en GitHub, Docker, Compose y la versión de cada ejecutable asignado. La disponibilidad efectiva de cada cuenta para generar una respuesta se registra al ejecutar el rol. Si los tokens caducan, renueva la sesión en el host.


`doctor --offline` valida el CIDR y el tamaño sin acceder al Engine. `doctor` muestra bloques disponibles, bloques reservados y proyectos pendientes de limpieza. También indica el último fallo de red conservado en la evidencia, cuando existe. El informe `checks.json` guarda esa capacidad al asignar, las subredes seleccionadas y la acción para cada fallo de red. El agotamiento automático del daemon indica que conviene configurar un pool o consultar al administrador. El agotamiento del pool MASF requiere revisar su capacidad o las limpiezas pendientes. Si liberar trabajos vigentes puede aportar capacidad, el asignador vuelve a consultar hasta dos veces con espera breve y luego usa el presupuesto de recuperación técnica del trabajo. Si otro cliente ocupa un bloque durante el arranque, MASF puede probar un proyecto nuevo hasta dos veces con bloques disponibles. Un solapamiento persistente o un permiso denegado requiere corregir la causa y reanudar el trabajo. Estos fallos quedan en la etapa de checks.

Las pruebas optativas y el smoke usan el mismo contrato. Apunta `MASF_TEST_NETWORK_CONFIG` a un TOML privado con `[docker.network_pool]`. Las invocaciones del smoke comparten, por defecto, el registro `masf-test/network-pool` bajo el directorio de estado XDG. Puedes elegir otro directorio de estado para pruebas con `MASF_TEST_NETWORK_STATE_DIR`. Usa imágenes preparadas de antemano y un rango con capacidad para las pruebas simultáneas.

```bash
export MASF_TEST_NETWORK_CONFIG=/ruta/privada/network-test.toml
export DOCKER_HOST="unix://${MASF_DOCKER_SOCKET:-/var/run/docker.sock}"
bash examples/docker/smoke-profile.sh
MASF_TEST_ENGINE=1 python3 -m unittest -v tests.test_engine tests.test_process_recovery.ComposeProcessRecovery
```

Sustituye `MASF_SMOKE_BASE_SUBNET` y `MASF_SMOKE_CANDIDATE_SUBNET` por el TOML. Las herramientas de aceptación detectan esas variables legadas y muestran el cambio requerido. Si omites la configuración de prueba, se usa el comportamiento previo de Docker. Para la prueba de agotamiento real usa un Engine de ensayo que ya tenga sus pools agotados o esté preparado para esa prueba, con imágenes locales y un pool MASF válido.

La alternativa nativa incluye un [servicio de usuario de systemd](../examples/systemd/masf.service). Instala el entorno virtual en la ruta de su `ExecStart`, configura las variables de autenticación en `~/.config/masf/service.env` con permisos 0600, copia la unidad a `~/.config/systemd/user/` y ejecuta `systemctl --user enable --now masf`. Para mantenerlo tras el cierre de sesión, habilita la persistencia del gestor de usuario con `loginctl enable-linger "$USER"`.

## Operación continua y reanudación

La imagen de runtime incluye PyYAML, requerido por el paquete y sus pruebas. Después de actualizar MASF, reconstruye también el runner para que los checks del nuevo código dispongan de sus dependencias. Comprueba la rama base con ese runner antes de admitir issues.

Un fallo temporal reconocido durante los checks conserva el candidato y programa un reintento. Un resultado funcional fallido permite otra ronda de construcción dentro del límite configurado. Un error permanente o el presupuesto agotado dejan el trabajo bloqueado. Tras corregir la causa, `resume OWNER/REPO#N` repite la etapa correspondiente. El plazo `step_timeout_seconds` comprende el arranque del entorno y la suma de los comandos de preparación y comprobación. La limpieza dispone de su propio plazo para retirar los recursos.

Durante una etapa activa se consulta la issue cada cinco segundos, sujeto al tiempo de respuesta de GitHub. Si se cierra, pierde la etiqueta o cambia su contenido, se interrumpe el proceso y se retiran los recursos de comprobación. El estado registrado distingue cancelación de una petición que requiere confirmar el nuevo alcance.

Al recuperar una publicación, se busca primero el PR creado por ese trabajo y se contrasta su SHA con la evidencia guardada. Una rama base que haya avanzado después de publicar conserva el PR recuperado. Cuando solo se alcanzó a subir la rama, su intención persistida permite actualizarla con una condición de SHA para repetir las verificaciones antes de abrir el PR.

El sondeo respeta `Retry-After` y el reinicio de la cuota comunicado por GitHub. Un fallo aislado al consultar un PR se registra y permite atender otros trabajos. La autenticación caducada del proveedor se muestra como bloqueo y requiere renovar su acceso en el host antes de reanudar.

## Autorizar una ruta protegida para un trabajo

Cuando un candidato modifica una ruta protegida, `status` muestra el archivo y el trabajo pasa a `blocked`. Revisa el diff y, con autorización del operador, utiliza una ruta exacta al reanudar.

```bash
"${control[@]}" run --rm controller resume OWNER/REPO#N --allow-protected-path .github/workflows/factory.yml
```

La opción se puede repetir para varios archivos. Cada autorización queda asociada al trabajo y a la huella vigente de la issue, con fecha y SHA del candidato autorizado. El servicio comprueba las demás rutas protegidas usando el perfil del trabajo. Un cambio del contenido de la issue requiere confirmar el alcance y volver a autorizar las rutas necesarias. La reanudación conserva el candidato y continúa desde la etapa bloqueada.

## Recuperar una construcción interrumpida

El controlador registra la copia de construcción antes de llamar al agente. Si la etapa termina por timeout, `resume OWNER/REPO#N` reutiliza esa copia cuando corresponde al SHA de entrada y a la huella vigente de la issue. El siguiente intento recibe el plan y el motivo de la interrupción y continúa sobre los archivos conservados. Cada intento cuenta dentro del límite de rondas configurado.

Para trabajos creados por versiones anteriores que carezcan de esa referencia, el operador puede seleccionar una copia conservada dentro del directorio del trabajo.

```bash
"${control[@]}" run --rm controller resume OWNER/REPO#N --reuse-workspace /ruta/jobs/ID-N/tmpXXXX
```

La ruta debe ser un directorio directo del trabajo. El controlador valida su pertenencia y conserva el aislamiento de los metadatos Git. Si la tarea necesita más tiempo, ajusta `service.step_timeout_seconds` en el TOML antes de reanudarla.

## Diagnosticar una etapa de agente

Cada etapa conserva un archivo `<rol>-<id>.activity.jsonl` en su directorio de evidencia. Registra versión de CLI, tiempos y metadatos de actividad, como inicio y final de herramientas o resultado, asociados al intento y SHA. Los logs del controlador muestran una síntesis periódica de esa actividad.

Cursor se ejecuta con salida `stream-json`. El adaptador exige un resultado terminal completo y valida su contrato. Los fallos conservan la referencia a la actividad y la versión conocida, de forma que un timeout permita contrastar la última señal recibida. El contenido de argumentos, salidas de herramientas y deltas internos queda limitado al transporte temporal del proceso; la actividad persistida contiene metadatos operativos.

Al actualizar una CLI en el host, reconstruye el runner con `bash examples/docker/build-runner.sh codex cursor` para que el servicio utilice esa distribución. El constructor selecciona el Engine local de `MASF_DOCKER_SOCKET` (por defecto `/var/run/docker.sock`). También puedes usar `make build-runner MASF_PROVIDERS='codex cursor'` y las demás [recetas de operación](operacion.md).

El modo no interactivo de Cursor permite ejecutar las herramientas necesarias durante la revisión; Docker monta el código para lectura en los roles plan y review. El encargo se presenta con metadatos legibles y el diff en líneas independientes para que las herramientas de lectura puedan inspeccionarlo sin truncar una única línea JSON extensa.

## Resolver un conflicto de actualización de base

Si la rama base avanza y Git detecta un conflicto, el servicio registra las rutas y devuelve el árbol combinado al implementador dentro del presupuesto de recuperación. El nuevo candidato incluye ambos padres y necesita checks y revisión propios. Cuando se agota el presupuesto o es necesaria una decisión humana, el operador puede resolver el merge en un clon independiente y traer el commit resultante al almacén Git del trabajo.

El commit de resolución debe incluir como antecesores la base actual y el candidato conservado antes de publicar, o el head vigente si el PR ya está abierto. Tras revisar la resolución e importar el commit al almacén del trabajo, se puede seleccionar con el comando siguiente.

```bash
"${control[@]}" run --rm controller resume OWNER/REPO#N --resolved-commit SHA_COMPLETO
```

Esta operación se aplica a una actualización de base bloqueada. Conserva el plan y las rondas, registra los SHAs anteriores y la resolución, e inicia la comprobación de la nueva base y del candidato resuelto. El nuevo SHA recibe checks y revisión antes de publicar. Si ya existe un PR, la publicación actualiza su rama y el sondeo de CI continúa sobre el nuevo head.

## Recuperación autónoma limitada

El servicio utiliza estos valores opcionales de `[service]`. Las instalaciones existentes reciben los mismos valores por defecto.

```toml
max_recovery_attempts = 2
recovery_backoff_seconds = 30
```

El presupuesto se comparte entre los reintentos de errores temporales, actualizaciones de base y resoluciones de conflictos del trabajo. Cada decisión se conserva en `recoveries` y en los eventos de SQLite. `max_recovery_attempts = 0` desactiva las recuperaciones automáticas. Los permisos, proveedor asignado y plazo máximo de etapa siguen siendo los del perfil del operador.

Los timeouts, salidas de proveedor inválidas o incompletas y errores reconocidos de red o disponibilidad pueden pasar a `retry_wait`. La espera crece exponencialmente y respeta `Retry-After` o el reinicio de cuota de GitHub. `status` muestra la fecha UTC del siguiente intento. El siguiente sondeo disponible reclama el trabajo al cumplirse esa fecha, incluso después de reiniciar el controlador. Otros trabajos pueden ocupar su plaza durante la espera.

Una construcción interrumpida reutiliza su copia del mismo SHA y alcance. Su continuación cuenta como intento adicional de recuperación y conserva la cuenta total de construcciones. Una revisión interrumpida conserva candidato y checks válidos y repite únicamente la revisión. La publicación conserva su protocolo de reconciliación para recuperar el PR único tras una respuesta perdida.

Una pregunta o cambio de alcance, una ruta protegida, acceso denegado o presupuesto agotado requieren al operador. La recuperación automática no concede permisos ni modifica las credenciales o el límite de tiempo. Los errores desconocidos se conservan con su causa para su diagnóstico.

## Entrega de instrucciones ub-mode

La imagen del controlador copia los recursos del paquete y los valida desde la
instalación del entorno virtual. El controlador los lee y los entrega por stdin
a Codex y Claude Code. Para Cursor escribe el encargo completo en un archivo de
solo lectura del directorio del trabajo, visible al daemon mediante la misma
ruta absoluta de `MASF_JOBS_DIR`. El checkout de plan y review es de solo lectura.
Las CLIs que reciben ub-mode arrancan desde `/tmp`. Claude Code recibe además
`--add-dir /workspace`: build conserva `acceptEdits` y plan y review conservan
`plan`, con los permisos de montaje correspondientes a cada rol.

Los checks se ejecutan en el runner o servicio Compose del proyecto usando sus
comandos aprobados de `setup` y `checks`. El proyecto prepara las herramientas y
dependencias que necesite. No hace falta una imagen adicional de ub-mode ni un
adaptador Python, y la skill no cambia los montajes, el directorio de trabajo,
la red o los requisitos de construcción del perfil. Se mantienen los checks
sobre base y candidato, el aislamiento, las reservas y la limpieza recuperable.
[Comportamiento y aceptación](implementacion.md#instrucciones-ub-mode-y-comprobaciones-de-cada-aplicación).

## Montar el registro para administración web

El controlador lee el directorio privado de la instalación en `/etc/masf`. El observador base usa el directorio indicado en `MASF_OBSERVER_CONFIG_DIR` y selecciona el archivo con `MASF_OBSERVER_CONFIG_NAME` (por defecto, `pilot.toml`). Sustituye la antigua variable de montaje de archivo `MASF_OBSERVER_CONFIG` por esas dos variables. Usar montajes de directorio permite que ambos procesos vean la sustitución atómica del TOML.

Para conceder escritura, usa `observer.yaml`, `observer-actions.yaml` y finalmente `observer-configuration.yaml`. Añade `observer-authentication.yaml` si la instalación requiere token. Valida la composición con `docker compose config --quiet` usando todos los archivos seleccionados antes de recrear el observador. Arranca el observador autorizado con el UID propietario del registro y conserva el directorio dedicado al TOML y sus perfiles aprobados. Los demás observadores y el controlador conservan montajes de solo lectura del registro. Provisiona el token de lectura de GitHub y las credenciales del operador por los mecanismos privados descritos para cada modo.

El observador conserva la raíz de solo lectura, la escucha en loopback y las restricciones de privilegios. El socket permanece en el controlador. Agentes y checks siguen recibiendo los montajes de trabajo y de evidencia que les corresponden. Los montajes de registro, estado, autenticación de la administración y socket quedan fuera de esos contenedores. Para el equivalente nativo, ejecuta el observador con el UID autorizado para sustituir el TOML y conserva el resto del aislamiento.

Con ese permiso de escritura, el formulario también guarda `runner.image` y `observer.actions`. La imagen global se aplica a nuevas admisiones que la hereden. Las acciones y la autenticación permanecen pendientes de reinicio del observador. Tras preparar una credencial privada con permiso `configure`, usa `observer-authentication.yaml` para arrancar en modo autenticado. Al cambiar al modo local o deshabilitado, retira ese override y recrea el observador; conservar `--actions-token-file` sería incompatible con el modo guardado. Guardar no recrea contenedores ni cambia la autenticación del proceso actual.

[Manifiestos y arranque del observador](observacion.md#despliegue-en-docker).
