# Especificación de la fábrica

## Qué debe conseguir el piloto

Una persona etiqueta una issue en un repositorio registrado. MASF la descubre aunque el editor esté cerrado, trabaja sobre una copia independiente y abre un PR en ese mismo repositorio. La persona puede explicar qué se construyó, qué agente intervino en cada etapa y qué comprobaciones pasaron en el commit propuesto. Un segundo repositorio se incorpora a la misma instalación mediante otra entrada de configuración.

El repositorio `yuloma/masf` será la fuente de las versiones del motor, los adaptadores, las instrucciones de cada rol y la instalación. La lista real de proyectos, las credenciales y el historial de trabajos pertenecen a la instalación del operador.

## Cómo se ejecuta

| Componente | Responsabilidad |
| --- | --- |
| Servicio central | Un proceso Python 3.11+ en un contenedor Docker o en Linux nativo sondea GitHub, reclama trabajos y publica resultados con Git y `gh`. En la instalación Docker, esas dependencias están en la imagen del controlador. |
| Registro de repositorios | El operador configura `owner/repo`, etiqueta, rama base opcional, entorno, preparación, checks y rutas protegidas. Toda selección se limita a repositorios habilitados. |
| Entorno de tarea | Un clon dedicado por issue conserva el código entre etapas. Los agentes corren en contenedores desechables. Para los checks se usa una copia limpia del SHA en una imagen o un proyecto Compose con los servicios que necesite ese repositorio. |
| Adaptadores | Inician una CLI por etapa, aplican sus permisos y traducen la respuesta al contrato común. El modelo y el ejecutable pueden variar por proveedor. |
| Publicación | Solo el servicio tiene la credencial de escritura en GitHub. Tras los checks y la revisión, sube la rama y abre un PR en borrador con un enlace a la issue. Cada repositorio puede activar la revisión independiente de integración. El controlador aplica la política del operador y exige una operación condicionada a las referencias evaluadas para integrar automáticamente. |

Para el primer host, SQLite sirve a la vez de cola y registro de estado. Una instalación persistente puede dar servicio a varios repositorios con un único trabajo activo. El intervalo de sondeo y la concurrencia son configurables. Los webhooks, los workers en varias máquinas y el panel web pueden evaluarse cuando el uso lo justifique.

La configuración toma como base los roles globales y aplica después las excepciones de `repositories.routing`. Cada repositorio puede indicar `runner_image` para usar una imagen distinta de `runner.image`. Un campo `model` opcional en cada proveedor fija el modelo solicitado. Si se omite, se registra el modelo efectivo cuando lo comunique la CLI. Una ruta a un proveedor desconocido o desactivado en un destino habilitado es un error de configuración. Se puede operar aunque falte una CLI sin roles asignados. [Ejemplo TOML](../examples/factory.toml).

El controlador en Docker es el despliegue recomendado para el piloto. SQLite y los directorios de trabajo persisten al recrear su contenedor. El bloque opcional `repositories.compose` selecciona los manifiestos aprobados y el servicio que ejecuta `setup` y `checks`. La imagen de los agentes sigue determinada por `runner_image` o `runner.image`. El controlador nativo admite los mismos dos entornos de comprobación. [Montajes, permisos y ciclo de verificación](docker.md).

## Ciclo de una issue

La unidad de trabajo es `(id numérico del repositorio de GitHub, número de issue)`. La admisión exige una issue abierta con la etiqueta elegida, por ejemplo `masf:ready`. Se puede reutilizar una etiqueta que ya exista. El sondeo recorre todas las páginas y descarta las entradas que sean PR. En la admisión se guarda el título y el cuerpo como datos, su huella, la configuración efectiva, la rama base y su SHA. Los permisos del agente y los comandos ejecutables proceden de la configuración del operador.

| Estado | Trabajo y condición de salida |
| --- | --- |
| `queued` → `planning` | Se reclama el trabajo. El rol `plan` concreta el alcance autorizado y los criterios observables. Si hace falta recortar el encargo o decidir algo que cambia el resultado, guarda la pregunta y pasa a `needs_input`. Con un plan suficiente se inicia `building`. |
| `building` | El rol `build` recibe plan, criterios y, a partir de la segunda ronda, los fallos y hallazgos anteriores. Entrega cambios en el clon. El servicio registra el commit candidato. |
| `checking` | El servicio comprueba rutas protegidas y ejecuta los checks sobre ese commit. Un fallo funcional devuelve el trabajo a `building` si queda una ronda. Un cambio en una ruta protegida lleva a `blocked`. El operador puede autorizar archivos exactos para ese trabajo mediante `resume --allow-protected-path RUTA`. El permiso queda registrado y vinculado a la huella vigente de la issue. |
| `reviewing` | El rol `review` lee el diff, los criterios y la evidencia de checks del mismo SHA. Devuelve `pass` o `changes_requested` con hallazgos concretos. Se permite otra ronda dentro del límite. |
| `publishing` → `pr_open` | Con checks y revisión favorables para el SHA vigente, el servicio publica una rama `masf/issue-<n>` y abre o recupera su PR. La descripción incluye criterios, resultado de checks y `Closes #<n>`. |
| `pr_open` → `building` | Un conflicto de integración observado en un PR vinculado reserva el trabajo para contrastar sus referencias con Git y recuperar el árbol combinado. |
| `pr_open` → `merge_review` | Con política activa, CI correcto y referencias compatibles, se ejecutan los checks locales del head y se abre una sesión de revisión independiente. |
| `merge_review` → `pr_open` / `needs_input` / `merged` | Un CI nuevo o un conflicto devuelve el PR al sondeo. Si faltan evidencias, permisos o garantías de integración, se solicita intervención. `merged` exige observar el cierre por merge en GitHub. |
| `retry_wait` | Un timeout, una salida incompleta o un fallo temporal reconocido conserva la etapa, SHA y evidencia. El servicio espera hasta la fecha persistida y vuelve a reclamar el trabajo. El plazo de GitHub tiene prioridad sobre la espera exponencial. |
| `needs_input` / `blocked` | El operador ve el motivo mediante `status`. Se requiere intervención para preguntas, acceso denegado, rutas protegidas, errores no recuperables o presupuesto agotado. `resume` reevalúa la elegibilidad y permite continuar tras atender la causa. |
| `merged` / `closed` / `cancelled` | El servicio refleja un PR fusionado o cerrado. Si la issue se cierra o pierde la etiqueta antes de publicar, cancela el trabajo pendiente. |

Cada intento de construcción cuenta en `rounds`. `max_build_rounds` limita las rondas funcionales y `max_recovery_attempts` autoriza intentos adicionales de recuperación. Los intentos adicionales figuran también en `recovery_builds`. El presupuesto de recuperación es compartido por trabajo, persiste tras reinicios y comprende reintentos, actualizaciones de base y resolución de conflictos. Su valor predeterminado es dos y cero lo desactiva. La espera exponencial parte de `recovery_backoff_seconds`, treinta segundos por defecto. Un reinicio durante una construcción de recuperación también consume presupuesto al continuarla.

El agente implementador dispone de escritura sobre los archivos de la tarea. Planificación y ambas revisiones reciben el código de solo lectura. El servicio guarda los resultados fuera del clon. Un cambio del SHA invalida los checks y la revisión. Si avanza la rama base antes de publicar, se actualiza la base y se repiten las verificaciones sobre el nuevo candidato. Un conflicto vuelve al implementador con el árbol combinado y las rutas afectadas. El commit resuelto incluye la base y el candidato anterior como padres, no puede conservar marcadores de conflicto y pasa de nuevo por rutas protegidas, checks y revisión. Si el servicio agota su presupuesto o no puede continuar dentro del alcance y permisos vigentes, deja el trabajo en `blocked`.

Antes de publicar se releen el estado, la etiqueta y la huella del encargo. Si el autor cambió el contenido, el trabajo pasa a `needs_input` para confirmar el alcance actualizado. Las reglas o instrucciones de proyecto aplicables, incluido un `AGENTS.md` existente, se ponen a disposición de los tres adaptadores. Las convenciones del proyecto orientan la implementación dentro de los permisos fijados por el operador.

## Observación de PR y CI

`serve` admite issues y recorre las páginas de PR abiertos de cada repositorio habilitado mientras los workers ejecutan agentes y checks locales. El intervalo sigue `service.poll_seconds` y se amplía si GitHub comunica una espera de cuota. Un fallo aislado permite seguir consultando otros PR o repositorios mientras haya cuota. Si un PR registrado desaparece de un listado completo, el controlador consulta su detalle. El trabajo publicado pasa a `closed` o `merged` cuando el detalle confirma el resultado.

El vínculo con un trabajo se resuelve por la referencia ya registrada o por la marca de publicación contrastada con el repositorio, las ramas y el SHA. Los PR sin vínculo aparecen con `job: null`. El operador puede asociarlos a una issue ya registrada del mismo repositorio con `masf link-pr OWNER/REPO#PR OWNER/REPO#ISSUE`. Esta asociación es local y se puede repetir para la misma pareja. La referencia publicada del trabajo tiene prioridad.

El controlador consulta check runs con todas sus ejecuciones y commit statuses por el SHA de `head`. Consulta también los workflows de Actions del mismo SHA y los jobs de cada intento disponible. Correlaciona jobs y checks por su ID y conserva la vinculación al workflow cuando coincide el ID de la suite. La protección de la rama base y las reglas aplicables aportan los nombres obligatorios y su aplicación de GitHub, cuando el acceso permite leerlos. Una ejecución pendiente, en cola o activa solo modifica la observación del CI. El SHA del candidato y las rondas del trabajo conservan la evidencia de construcción local.

Un check con error puede aportar anotaciones, salida del check y un extracto del log del job. Antes de guardar los fragmentos se eliminan los escapes de terminal y se filtran los patrones de credenciales y los valores marcados con `::add-mask::` que aparezcan en el log. La referencia al log completo apunta al endpoint estable de GitHub, que exige el acceso correspondiente. Las denegaciones de acceso se registran por recurso y los diagnósticos pendientes vuelven a intentarse en sondeos posteriores de ese head mientras el PR siga abierto. Para integraciones externas se conserva el enlace comunicado por el check o commit status.

### Formato de observación v1

`status --pr OWNER/REPO#N` devuelve objetos JSON, uno por línea. `status` conserva las filas de trabajos y añade las observaciones en ese mismo formato. `logs --pr OWNER/REPO#N` consulta el historial y `--sha SHA` lo limita a una revisión. La versión de este formato es `version: 1` en la observación del PR. La trazabilidad de los trabajos y las interfaces de #15 y #16 pueden consultar las siguientes entidades locales.

| Entidad | Clave y contenido |
| --- | --- |
| `pull_request` | `(repo_id, number)` identifica el PR de forma estable. `id` y `url` proceden de GitHub. `state` es `open`, `closed` o `merged`. `base` y `head` incluyen `repo_id`, `repo`, `ref` y `sha`. Incluye `draft`, `observed_at`, `job`, `provenance`, `errors` y el `ci` del head. |
| `job` | Incluye `number` de issue, `candidate`, `rounds` y `method` con valor `registered`, `publication` u `operator`. `provenance` distingue `candidate`, `unknown`, `different_head` y `merge_from_base`. En el último caso se verifica la ascendencia con los padres del commit y se registran la rama base, el commit integrado y la fuente. |
| `pull_evidence` | `(repo_id, number, sha)` identifica un snapshot `ci` con `checks`, `runs`, `required`, `base_ref` y `errors`. Los snapshots de SHA anteriores permanecen disponibles. |
| `checks` | Mapa por origen e ID con prefijo `check:`, `status:` o `job:`. Cada valor tiene `status` de GitHub, `phase` normalizada, la conclusión, `current`, enlaces e identificadores de correlación. Si GitHub reutiliza un ID de check para otro intento conocido, se archiva el anterior con su job e intento en la clave. Los commit statuses anteriores del mismo contexto conservan `current: false`. |
| `runs` | Mapa por `run_id:attempt`, con `unknown` en la clave si falta el intento. Guarda el ID y enlace del workflow, la ejecución, su intento y su lista de jobs. `historical: true` identifica intentos anteriores de la misma ejecución. Si falla la lectura del detalle de un intento anterior, se conserva su último estado válido y se reintenta la consulta. Una nueva ejecución del mismo workflow recibe su propia clave. |
| `required` | `known` indica lectura completa de los requisitos de protección y reglas. `checks` contiene los pares `name` y `app_id` observados, incluso si una consulta posterior falla. `missing` enumera los requisitos sin resultado y `unverified` los que tienen un nombre coincidente con aplicación sin confirmar. Si falla la lectura de checks o statuses, se conserva el cálculo anterior del mismo SHA si existe. |
| `pull_event` | Evento con ID local, fecha, PR, SHA, tipo y detalle. Registra descubrimiento, cambios de PR, transiciones de fase, conclusiones, intervención, diagnóstico y cambios en errores de consulta. Si un check se correlaciona con un job ya observado, `detail.previous_key` permite seguir sus eventos previos. El snapshot y sus eventos se escriben en la misma transacción. |
| `pull_source` y `pull_source_event` | Error actual e historial de un listado o consulta de identidad o detalle de PR. Sus claves incluyen `slug` y el recurso consultado. Los errores llevan código HTTP si está disponible y un mensaje filtrado. La recuperación deja un evento con `error: null`. |

`phase` toma los valores `pending`, `queued`, `in_progress`, `completed` o `unknown`. Las conclusiones conservan el valor de GitHub, incluidas `failure`, `timed_out`, `cancelled`, `action_required`, `skipped` y `neutral`. Los errores de consulta aparecen en `errors` y los resultados válidos previos siguen visibles. `null` expresa un valor desconocido o aún no comunicado, por ejemplo un intento o el cálculo de checks ausentes sin una lectura válida. Un array vacío señala una lectura que no encontró elementos.

`masf observe-api` expone estas entidades, los trabajos, las intervenciones y la evidencia por intento mediante la [API local de observación v1](observacion.md). Los snapshots de esta API incluyen las fechas del sondeo y la última lectura correcta por origen.

## Dashboard e intervención humana

`masf observe-api` sirve `/dashboard/` en loopback. Las vistas consumen la API de observación v1 y distinguen cola, ejecución, bloqueo y terminación. El detalle enlaza intentos, ejecutores, modelos, decisiones y evidencia con el SHA correspondiente. Las lecturas de CI conservan el historial de heads e intentos. El panel muestra los fallos de sondeo junto con la última evidencia válida.

Con `--actions-token-file FILE`, el servidor habilita la API autenticada de acciones. La CLI y la API usan la misma operación de decisión. El operador revisa el contexto, confirma la acción y envía el motivo o feedback, la revisión opaca esperada y una clave de idempotencia. La operación valida que el trabajo admita la acción, que la issue conserve su elegibilidad y alcance y que ninguna ejecución tenga una reserva vigente. Repetir la misma solicitud devuelve el recibo original. Una clave reutilizada con otros datos o una revisión obsoleta produce un conflicto con código propio.

El envío HTTP persiste la aceptación y su recibo sin mover el trabajo. El controlador vuelve a validar las decisiones pendientes en el siguiente ciclo disponible de `masf serve`, también tras un reinicio. SQLite confirma la aplicación, la transición y el evento de resultado en una transacción. Una decisión que pierde vigencia deja un recibo rechazado y su evento de resultado. Ambos eventos se correlacionan por el ID del recibo. El dashboard sondea el recibo, los eventos y el avance del trabajo e indica la espera automática `retry_wait`.

La respuesta a una pregunta conserva el texto, el intento que la formuló cuando se conoce y la respuesta que recibe el siguiente agente. Confirmar el alcance exige la huella observada, actualiza la instantánea de la issue e invalida el plan, las autorizaciones, los checks y la revisión anteriores. Confirmar un bloqueo atendido devuelve el trabajo a la etapa registrada y conserva los checks y la revisión válidos para el mismo SHA. Las autorizaciones se aplican a archivos protegidos exactos del diff del candidato de ese trabajo y a la huella vigente. El operador puede reasignar un rol a un proveedor habilitado o ampliar un límite agotado de rondas, conservando las decisiones y los intentos contabilizados del alcance.

El plazo ampliado se aplica al rol de construcción. El panel muestra etapa, plazo agotado, rondas y copias compatibles. Las referencias actuales e históricas proceden de eventos del propio trabajo y se validan contra el intento fallido, el directorio, el SHA de entrada, la huella y la ronda autorizada. Las copias nuevas registran también la huella del plan. El controlador retoma el plan y los archivos de la ronda con el feedback registrado.

El panel de recuperación muestra las acciones, motivos, presupuesto utilizado y autorizado, construcciones de recuperación y la hora del siguiente intento. El operador puede ampliar explícitamente un presupuesto agotado. La ampliación persiste por trabajo y conserva el historial y el consumo. Tanto el reintento automático como la intervención vuelven a aplicar la elegibilidad, las rutas protegidas y las comprobaciones por SHA antes de publicar. [Arranque y flujos del dashboard](dashboard.md). [Contrato HTTP](observacion.md#api-autenticada-de-acciones-v1).

## CI de un PR abierto

La etapa del trabajo y la observación de CI se registran por separado. `status` muestra ambas, el SHA observado, los límites y la intervención pendiente. `status --json` expone el estado y los intentos en un objeto por trabajo. `history OWNER/REPO#N` devuelve las transiciones y los límites de cada intento en JSON por línea, con su evidencia. Los checks locales y la revisión conservan el SHA al que corresponden aunque avance el PR.

| Observación del head vinculado | Decisión |
| --- | --- |
| `waiting` o `pending` | `pr_open` sigue observando. Un workflow en curso, un check pendiente o un rerun en ejecución aplaza la decisión. Las conclusiones del head anterior quedan en el historial. |
| `success` | Con la política de integración activa y las referencias compatibles, `pr_open` pasa a `merge_review` para comprobar el head y evaluarlo en una sesión independiente. Con la política desactivada, el PR queda abierto para integración manual y el servicio sigue observando su CI, incluidos los reruns. |
| Fallo funcional confirmado | `building` usa el plan vigente y el head fallido. Recibe el check, la ejecución y el intento de CI, junto con evidencia filtrada y acotada. La reserva y el historial identifican una sola reparación para la observación. |
| Fallo de infraestructura | `checking` repite la comprobación local del candidato tras la espera configurada, dentro del límite técnico. Si los checks locales pasan sobre el head fallido, `needs_input` pide relanzar el CI remoto. Un error transitorio del sondeo vuelve a intentar la lectura y respeta además la espera comunicada por GitHub. |
| Acceso, cuota o configuración del CI | `blocked` conserva el diagnóstico y pide resolver la causa y relanzar el CI. |
| Evidencia insuficiente o límite agotado | `needs_input` muestra el check y la acción solicitada. La falta de evidencia requiere consultar el check y relanzar CI con un resultado clasificable. Las rondas funcionales agotadas requieren aprobación explícita. |
| Reparación local aprobada | `publishing` registra el número del PR, el SHA remoto esperado y el SHA aprobado por checks y revisión. El push condicionado actualiza la rama existente. `pr_open` vuelve a observar CI para el nuevo SHA. |
| Head inesperado o alcance modificado | `needs_input` conserva el candidato y muestra la discrepancia. El operador verifica el head o confirma la huella actualizada de la issue. Si el PR se cierra o fusiona, o la issue deja de ser elegible, el trabajo refleja `closed`, `merged` o `cancelled`. |

Se consultan las ejecuciones de GitHub Actions del head y la rama del PR, los check runs de otras integraciones y el último estado por contexto. Los jobs de Actions se toman del intento vigente. La evidencia enlaza los recursos consultados y guarda extractos de anotaciones y logs pertinentes. Un fallo sin señales suficientes requiere intervención. La configuración admite `service.max_ci_technical_retries` (2 por defecto) y `service.ci_retry_seconds` (60 por defecto). Las rondas de reparación funcional cuentan en `max_build_rounds` y se registran también por separado. El checkpoint permite retomar una ronda tras una interrupción y reutilizar el resultado de construcción cuando ya quedó persistido.

Los códigos numéricos de cuota, acceso e infraestructura requieren contexto HTTP explícito, como `HTTP 429`, `status code: 403` o `response code: 503`. Los tiempos de construcción (`4.429`) y los nombres de pruebas aprobadas (`test_rate_limit`) no bastan para bloquear el trabajo. Con esos mensajes incidentales y un `AssertionError`, el diagnóstico sigue siendo funcional y permite reparar dentro del límite de rondas.

### Conflictos de integración en un PR abierto

El sondeo valida el vínculo, la procedencia y las ramas del PR. Contrasta los SHAs de base y head con sus referencias y registra la observación como `pending`, `compatible` o `conflicting`. Un resultado de mergeabilidad desconocido, una discrepancia en las referencias o un error temporal de GitHub deja pendiente la observación. Se vuelve a consultar sin gastar presupuesto de resolución. Los checks pendientes y las reglas de protección se observan por separado.

Si GitHub devuelve `dirty` y Git obtiene una integración limpia para esos SHAs, el trabajo vuelve a `pr_open` con la mergeabilidad pendiente y el resultado `disagreement`. Los siguientes sondeos consultan de nuevo la mergeabilidad y siguen observando el CI del head. Mientras persista el desacuerdo para la misma combinación de PR, base, head y alcance, el controlador evita encolar otra resolución.

Una reserva por trabajo evita que dos sondeos o workers tramiten a la vez la misma combinación de PR, base, head y huella de alcance. El controlador confirma el conflicto con `git merge-tree` y entrega al implementador la copia aislada del árbol combinado, las rutas en conflicto, la issue, el plan y sus criterios. La resolución debe preservar el comportamiento de la base y el cambio de la issue. El candidato conserva ambos ancestros y pasa por la validación de marcadores, rutas protegidas, checks de la base y del candidato y revisión del candidato. Los intentos comparten el presupuesto y la espera exponencial persistente de `base_conflict`.

Antes del push se revalidan el PR abierto, su procedencia, la elegibilidad y el alcance de la issue y las referencias de Git. Si avanza la base, se recalcula sobre las referencias vigentes. Si cambia el head, se pide revisar y autorizar ese SHA. El controlador guarda la intención con los SHAs y actualiza la rama del mismo PR con una condición sobre el head esperado. Tras un reinicio o una respuesta perdida, consulta el remoto y el PR para confirmar ese mismo intento. El candidato actualizado inicia su propia observación de CI y los checks, revisiones y observaciones anteriores siguen disponibles por SHA. Las referencias obsoletas invalidan la autorización de integración registrada.

Git aplica la condición al head en el servidor. La base se comprueba justo antes del push y el siguiente sondeo vuelve a observar el PR si hay otro avance.

### Revisión independiente de integración

Para migrar desde el merge humano conserva el registro actual. Activa `repositories.merge_policy.enabled` solo en los repositorios que deban pasar por la revisión independiente y agrega su asignación `merge_review`. Los trabajos históricos mantienen su estado y su evidencia. Un PR histórico abierto y vinculado puede entrar en la nueva etapa tras observar CI para el head vigente y verificar sus referencias. Requiere criterios vigentes, checks locales nuevos y una evaluación nueva. Los PR cerrados y fusionados quedan en el historial.

La política vive en el TOML externo. Declara el método de merge, `automatic_deploy`, las rutas críticas adicionales, las excepciones que siempre requieren una persona y las clases permitidas. El controlador reserva las rutas compartidas de despliegue, CI/CD, infraestructura, migración y secretos, además de las rutas protegidas y las declaradas en `human_only_paths`. La autorización de construcción para una ruta protegida conserva su alcance.

- `low` requiere checks locales correctos y los nombres de CI declarados en `required_ci.low`. Los checks requeridos deben haber concluido con éxito y figurar como evidencia citada.
- `elevated` requiere autorización explícita, `required_ci.elevated` y los checks de `proof_checks.integration`. Si el cambio afecta una migración, compatibilidad o recuperación, el revisor indica la prueba aplicable y la política debe asociar checks a `migration`, `compatibility` o `recovery`. Define escenarios de integración representativos, un ensayo de migración con datos representativos, una matriz de versiones o una restauración verificada, según el riesgo del destino.
- `critical` requiere siempre una persona. La revisión incluye efectos indirectos en despliegue, CI/CD, permisos y secretos, redes, almacenamiento, persistencia, migraciones destructivas y mecanismos de recuperación.

La sesión abre una copia limpia y de solo lectura. Recibe la issue, sus criterios, las instrucciones aplicables disponibles en el código, ambos SHA, el diff completo, las rutas, la política y referencias de CI y checks locales. El contenedor y el directorio personal se crean para el intento. El controlador entrega los criterios sin la conversación ni las conclusiones de otros agentes. El revisor puede pedir una nueva ejecución de los checks registrados mediante `additional_verification`. Una segunda solicitud sin resolver pasa a intervención.

El resultado v1 incluye `decision` con `auto_merge` o `human_required`, `base`, `head`, riesgo, motivos, componentes, hallazgos, referencias de evidencia y pruebas requeridas o ausentes. El controlador cruza esa evidencia con la política y el estado vigente. Una respuesta inválida, evidencia insuficiente o incompatible, y hallazgos bloqueantes requieren una intervención. Un resultado de CI pendiente sigue en observación y los fallos conservan el ciclo de reparación previsto.

Cada decisión se vincula al repositorio, PR, referencias, SHA, alcance y huella de la política. El protocolo de integración vuelve a leer esas condiciones, verifica el método permitido y registra una intención antes de marcar listo o mezclar. Tras marcar listo se comprueba otra vez CI, mergeabilidad y el estado de las revisiones y protecciones de GitHub. La mutación debe estar condicionada a las referencias evaluadas y respetar las reglas del destino. El controlador reconcilia el estado del PR antes de reintentar y conserva el veredicto, las intenciones y el resultado observado. **La operación de merge de GitHub limita la precondición al head. Con ese adaptador el controlador solicita intervención antes de marcar listo o mezclar.** La prueba local del ciclo de mutaciones usa un adaptador simulado con condición sobre ambas referencias.

`status` muestra la intervención, el PR, los SHA y las referencias de evidencia disponibles. Usa `resume --retry-merge-review` al corregir la causa y `resume --record-manual-merge --evidence 'MOTIVO'` para registrar la decisión de integrar en GitHub. Esta última registra el operador y exige que base, head, alcance y política sigan vigentes. La autorización guardada pierde vigencia cuando cambia su contexto. Las mismas decisiones están disponibles en la API de operaciones y el panel. `status --json`, `history` y la API de observación v1 exponen veredicto, proveedor y modelo conocido, evidencias, huellas e integración observada. El resultado resume motivos y evidencia.

`automatic_deploy = true` declara que el repositorio despliega al mezclar. Configura `false` si el despliegue requiere otro disparador. La revisión evalúa la seguridad del cambio para el despliegue. Un PR fusionado acredita integración, mientras que un despliegue efectivo requiere su propia evidencia.

## Operaciones del controlador

Ejecuta estos comandos con el TOML y el estado habituales de la instalación. La evidencia indica qué verificó el operador y qué autoriza. Las decisiones quedan asociadas a su identidad local, el trabajo, la huella de la issue y los SHAs correspondientes.

`link-pr PR ISSUE` conserva la asociación local de una observación sin activar una reparación. Para incorporar un PR al ciclo de reparación se usa `link-pr ISSUE --pr N --head SHA --evidence TEXTO`, que valida el alcance y el head antes de registrar el trabajo. `status --json` emite trabajos con sus límites, procedencia e intentos. `status --pr` y `logs --pr` conservan el formato de observación v1.

```bash
masf status --json
masf history 'OWNER/REPO#10'
job='OWNER/REPO#10'
masf resume "$job" --decision-context

# Copia la revisión y las referencias del contexto para la acción elegida.
revision='v1:REVISION'
masf resume "$job" --revision "$revision" --idempotency-key responder-pregunta-10-1 \
  --answer --evidence 'El saludo es para Ana'
masf resume "$job" --revision "$revision" --idempotency-key autorizar-factory-10-1 \
  --allow-protected-path .github/workflows/factory.yml --evidence 'Workflow revisado'
masf resume "$job" --revision "$revision" --idempotency-key tiempo-construccion-10-1 \
  --timeout-seconds 1200 --workspace-reference REFERENCIA --evidence 'Conservar el plan y los archivos'
masf resume "$job" --revision "$revision" --idempotency-key resolver-base-10-1 \
  --resolved-commit SHA --evidence 'Integración de la base revisada'
masf resume "$job" --revision "$revision" --idempotency-key ampliar-recuperaciones-10-1 \
  --add-recoveries 2 --evidence 'Autorizados dos intentos adicionales'
masf link-pr "$job" --pr 23 --head SHA --evidence 'Issue, PR y alcance verificados'
```

Cada línea de `resume` ejemplifica una decisión independiente. Usa la revisión vigente para cada operación y una clave nueva de 16 a 128 letras, dígitos, guiones o guiones bajos. En un reintento conserva la revisión, la clave y el resto de los argumentos. La CLI imprime el recibo en JSON y devuelve un código de conflicto en JSON si el contexto caducó. Los atajos locales sin revisión ni clave generan ambos valores para ese envío. Usa `--confirm-scope` para el alcance observado, `--assign-provider ROL PROVEEDOR` para reasignar un rol, `--add-rounds N` para ampliar rondas y `--workspace-reference REFERENCIA` para elegir una copia registrada. Una solicitud sin selector confirma que se atendió el bloqueo. `--accept-head SHA` contrasta el head observado con el PR y su referencia y puede combinarse con `--add-rounds N`. `link-pr` exige una issue elegible, un PR abierto del mismo repositorio y la rama `masf/issue-N` hacia la base configurada.

Para una resolución manual, `--decision-context` devuelve `resolution_ref_prefix` para el conflicto registrado. Conserva el commit en el almacén Git de ese trabajo, en `$MASF_JOBS_DIR/REPO_ID-ISSUE/git`. Con el objeto ya disponible en ese almacén, copia el prefijo completo (incluida la barra final) y registra la referencia local.

```bash
git --git-dir "$JOB_GIT" update-ref "${PREFIX}${SHA}" "$SHA"
```

El dashboard y `--resolved-commit SHA` seleccionan referencias de ese almacén y prefijo, ligados al alcance y la base. El commit debe contener el candidato anterior y la base vigente como ancestros. Un avance de la base devuelve un conflicto y deja visible el SHA observado. El controlador reevalúa el conflicto al reanudar con presupuesto disponible. La resolución aceptada inicia checks de base y candidato y revisión del nuevo SHA antes de publicar. `status --json` conserva las observaciones y los resultados de integración.

## Proveedores y contrato de etapa

| Id en MASF | Interfaz no interactiva de referencia | Tratamiento del resultado |
| --- | --- | --- |
| `codex` | `codex exec --json` | Leer los eventos JSONL y el resultado final. El adaptador puede solicitar un esquema de salida. |
| `cursor` | `agent -p --output-format json` | Comprobar la salida del proceso y extraer el contenido del campo `result` del JSON de Cursor. |
| `claude` | `claude -p --output-format json` | Comprobar el resultado de Claude Code. Si se solicita `--json-schema`, validar la presencia y la forma de `structured_output`. |

Cada trabajo puede usar uno, dos o tres proveedores sin mantener un IDE abierto. Se comprobará la autenticación con la instalación y el plan del operador. Las interfaces están documentadas por los proveedores a 23 de noviembre de 2026. [OpenAI](https://learn.chatgpt.com/docs/non-interactive-mode) · [Cursor](https://cursor.com/docs/cli/headless) · [Formato de Cursor](https://cursor.com/docs/cli/reference/output-format) · [Anthropic](https://code.claude.com/docs/en/headless).

El servicio entrega a cada adaptador el identificador de trabajo e intento, rol, revisión de código, directorio asignado, plazo, permisos y artefactos de entrada. Espera un resultado estructurado y versionado con estado, resumen y los datos propios del rol. Planificación devuelve criterios identificables o una pregunta. Implementación devuelve un resumen y relaciona cada criterio con los cambios. Revisión devuelve un veredicto y sus hallazgos. `merge_review` devuelve una evaluación de integración vinculada al PR y a los dos SHA. Los adaptadores convierten el formato del proveedor y validan los campos exigidos antes de avanzar.

Cada etapa recibe sus entradas por contenido o archivos. Un id de sesión del proveedor puede facilitar el diagnóstico, pero otra CLI debe poder continuar solo con el plan, el diff y las evidencias. Una respuesta truncada, un proceso interrumpido o un error de cuota se conservan como fallo. Cambiar de proveedor o ampliar el número de rondas requiere una decisión explícita del operador.

### Formato de evidencia de etapa v1

`status --json` incluye `provenance` al registrar el trabajo y `stage_attempts` con la procedencia vigente al inicio de cada intento. `engine` es la huella SHA-256 de los módulos instalados. `policy` identifica los módulos que determinan admisión, enrutamiento, checks, recuperación y publicación. `configuration` contiene el repositorio efectivo, su base y asignación de roles, los proveedores asignados y los parámetros del servicio. Las huellas funcionan también en una instalación empaquetada. Las instantáneas anteriores se conservan al reconfigurar un proveedor.

| Campo | Contenido |
| --- | --- |
| `id`, `repo_id`, `number`, `lease` | Identificador propio del intento, clave del trabajo y reserva del controlador. |
| `role`, `executor`, `provider`, `execution_id`, `cli_version` | Rol y ejecutor. Los adaptadores capturan el identificador de sesión, hilo o ejecución y su procedencia cuando la CLI los comunica. |
| `input_sha`, `candidate_sha`, `previous_attempt`, `retry_of` | SHA utilizado, candidato producido y vínculos a intentos anteriores. El candidato de una construcción se añade al guardar el commit y se refleja en la transición correspondiente de `history`. |
| `started_at`, `finished_at`, `duration_seconds`, `status`, `result`, `error` | Inicio y cierre UTC, duración monotónica, resultado o fallo. Un intento interrumpido conserva el inicio, lo observado hasta la interrupción y `detected_at`, fecha en que otro controlador detectó la interrupción. |
| `model` | `requested` conserva la selección configurada, incluido un alias. `effective` conserva la identidad comunicada por la CLI con `source`. `availability` toma `reported`, `unknown` o `not_applicable`. |
| `usage` | `availability` toma `reported` o `unknown`. Cada medición incluye nombre, valor, unidad y fuente. Cero cuenta como dato comunicado. Una medición de coste distingue `estimated` de `confirmed`. |
| `explanation` | Resumen breve, decisiones, criterios, referencias a evidencia y motivo de bloqueo o cambio de rumbo cuando el resultado lo indica. `source` indica si deriva del resultado de etapa, del controlador o del operador. `availability` toma `available` o `unknown`. |
| `commands`, `purpose`, `pr`, `ci_origin`, `ci_result` | Comandos de checks o publicación, propósito de los checks, PR asociado y vínculos desde y hacia el CI de una reparación. |

El controlador persiste el inicio en SQLite antes de ejecutar la etapa y actualiza los metadatos de proveedor al recibirlos. `history` emite `stage_event` con `started`, `finished` o `interrupted` y el registro de ese momento. Los checkpoints y transiciones enlazan por ID las decisiones posteriores de reintento, confirmación o bloqueo. Los archivos `evidence/<repo_id>-<number>/<role>-<id>.json` contienen el resultado de la etapa y los `*.activity.jsonl` la actividad disponible. Para checks, el intento referencia el informe `checks.json` del SHA. Para publicación, los eventos conservan la intención, el intento que la registró y el PR y SHA confirmados. Las autorizaciones humanas incluyen ejecutor local, decisión, fecha y SHA, con modelo `not_applicable`.

La explicación se construye a partir del resumen y los campos del resultado validado. Usa los criterios del plan en construcción y revisión, los hallazgos de revisión y la evidencia del intento. Un fallo de ejecución comunica la causa que observó el controlador. En los registros históricos se adaptan los resultados y errores conservados. `null` identifica los datos desconocidos y `legacy_model` conserva el campo antiguo cuando se desconoce si era una selección o un dato comunicado. SQLite amplía el esquema al abrirlo y permite reutilizar el plan, candidato y checks históricos vigentes.

Estos fragmentos muestran una revisión activa, su posible resultado y dos lecturas de fallos.

```json
{"id":"intento-22","role":"review","provider":"cursor","input_sha":"abc123","status":"active","cli_version":"2026.11.11","model":{"requested":"auto","effective":null,"source":null,"availability":"unknown"},"explanation":{"availability":"unknown"}}
{"id":"intento-22","role":"review","provider":"cursor","input_sha":"abc123","status":"completed","model":{"requested":"auto","effective":"modelo-2026-11","source":"cursor:cli:effective_model","availability":"reported"},"usage":{"availability":"reported","measurements":[{"name":"outputTokens","value":0,"unit":"tokens","source":"cursor:cli:usage.outputTokens"}]},"explanation":{"availability":"available","summary":"Revisión aprobada","decisions":["pass"],"criteria":["AC1 Conservar los checks del SHA"],"evidence":["review-intento-22.json","intento-checks-21"],"reason":null,"source":"stage_result"}}
{"id":"intento-23","role":"review","status":"failed","cli_version":null,"error":"Falló la consulta de versión","model":{"availability":"unknown"},"explanation":{"availability":"available","reason":"Falló la consulta de versión"}}
{"id":"intento-24","role":"review","status":"failed","cli_version":"2026.11.11","execution_id":"sesion-12","error":"Salida incompleta","model":{"requested":"auto","effective":"modelo-2026-11","source":"cursor:cli:effective_model","availability":"reported"}}
{"historical":true,"role":"review","input_sha":"abc123","legacy_model":"auto","model":{"effective":null,"availability":"unknown"},"provenance":{"engine":null,"policy":null,"configuration":null},"explanation":{"availability":"available","summary":"Revisión aprobada"}}
```

Un fallo de CI se identifica por PR, SHA y la clave de sus resultados fallidos. La decisión guarda clasificación, errores, evidencia y motivo. `ci_origin.id` identifica esa decisión y `ci_result` permite consultar el CI del candidato en el formato de observación por PR y SHA. `kind: "ci_observation"` distingue las actualizaciones de evidencia dentro del mismo estado del trabajo.

```json
{"id":"intento-25","role":"build","provider":"codex","input_sha":"abc123","candidate_sha":"def456","ci_origin":{"pr":23,"sha":"abc123","key":[[71,2,205,"failure"]],"id":"huella-del-fallo"},"ci_result":{"pr":23,"sha":"def456"}}
```

```bash
masf --config FILE status --json
masf --config FILE history OWNER/REPO#1
masf --config FILE logs --pr OWNER/REPO#23 --sha def456
```

SQLite, los archivos de evidencia y los resúmenes publicados filtran los campos y textos antes de serializar. El controlador usa la configuración privada para ejecutar los checks. Los perfiles Compose necesarios para limpiar una ejecución interrumpida se conservan en el directorio privado de trabajos y se retiran tras la limpieza.

## Persistencia, aislamiento y recuperación

- **Un trabajo y un PR por issue.** SQLite impone la clave única y asigna cada intento a un worker en una transacción. La reserva tiene vencimiento y renovación. El servicio acepta escrituras y autorizaciones de publicación solo del intento vigente. Tras una caída reconcilia primero los artefactos, la rama y el PR, incluso si GitHub ya creó el PR y aún falta guardar su número.
- **Publicación recuperable.** Se registra la intención antes del push o la creación del PR. Se busca por repositorio, rama, base y marca del trabajo en el PR. Si la rama ya existe y su procedencia o SHA son inesperados, se pide intervención. El servicio conserva los cambios de terceros.
- **Permisos por operación.** El diagnóstico distingue lectura de issues, escritura de ramas y creación de PR. Poder leer un repositorio público o figurar como administrador no demuestra los permisos efectivos de la integración. Cuando una operación carezca de evidencia, se muestra como pendiente de comprobar. Un 403 en publicación conserva el SHA y la evidencia. Una vez corregido el acceso, se reanuda desde `publishing` si la base y el candidato siguen vigentes.
- **Comprobaciones reproducibles.** Los comandos de preparación y checks se declaran como listas de argumentos en un perfil de confianza y se ejecutan dentro del entorno de tarea. Se valida el perfil sobre la base al dar de alta el proyecto. Si la base falla o el perfil carece de checks aplicables, el operador recibe la causa antes de consumir una ronda de agentes. El informe identifica el SHA, el comando, su código de salida y su duración.
- **Separación de accesos.** Cada rol recibe solo el clon y los artefactos que necesita. Las herramientas de un agente y los procesos que ejecutan código del proyecto quedan fuera de la base de estado, la credencial de GitHub, los proyectos vecinos y el socket Docker del host. La autenticación del proveedor se limita a su ejecución. Los checks se ejecutan sin las credenciales de agentes.
- **Aislamiento de servicios.** Con Compose se persisten el identificador de proyecto, el perfil aprobado y el SHA de cada verificación. Base, candidato y reintentos tienen redes, volúmenes y copias propios. El servicio recupera y retira exclusivamente los recursos que creó, incluso después de una cancelación o un reinicio. La prueba del proyecto nunca puede seleccionar por sí misma el contexto Docker del controlador.
- **Pool de checks opcional.** La configuración privada `[docker.network_pool]` define el CIDR IPv4 y el prefijo de sus bloques. El controlador reserva un bloque por red efectiva tras contrastar el Engine y las reservas de la instalación. Persiste la identidad del Engine, del trabajo y del intento, el proyecto, las redes, las subredes, el estado y las huellas del manifiesto congelado. El IPAM aprobado es compatible cuando declara un único bloque del pool con el prefijo configurado. La liberación requiere verificar la retirada en el mismo Engine. Un fallo técnico de red conserva el candidato y no abre una ronda de construcción. Sin pool se conserva el IPAM aprobado y la asignación automática de Docker. El [preflight de instalación](docker.md#preparar-rangos-de-red) comprueba las rutas del host y el CIDR independiente del controlador.
- **Evidencia local.** Por trabajo se conserva su repositorio, issue, plan, versión de la política, base y candidato, intentos, decisiones y referencia al PR. Por etapa se registran versión de CLI, proveedor, modelo si se conoce, duración, reintentos y causa de fallo. El uso comunicado por el proveedor conserva unidad y procedencia. Los valores ausentes son desconocidos. Una estimación de coste se guarda aparte de un cargo efectivamente facturado. Los logs se filtran antes de guardarse o resumirse en GitHub.

## Referencia de diseño

La fábrica v2 de ZazenCodes documenta un flujo de issues, agentes por rol, checks y PR. MASF adopta esas ideas con orquestación central, una implementación propia y proveedores sustituibles. Esta especificación se ha redactado para MASF. El proyecto de referencia declara GPLv3. Si se decide incorporar material de allí, se debe identificar el archivo, la revisión y su licencia antes de integrarlo. [Diseño original, revisión fijada](https://github.com/zazencodes/zazencodes-season-3/blob/de4598a8fab54425366952d886bbdb083f075af6/src/software-factory-claude-code-v2/DESIGN.md) · [Licencia del original](https://github.com/zazencodes/zazencodes-season-3/blob/de4598a8fab54425366952d886bbdb083f075af6/src/software-factory-claude-code-v2/LICENSE).

## Política de implementación ub-mode

El controlador entrega a plan, build y review el texto íntegro del recurso
verificado y su adaptación. Antes de editar, build activa la política y devuelve
el resultado JSON v1 con una declaración `ub_mode`. Las acciones incluyen el acto,
su motivo breve y referencias observables. TDD queda registrado como `observed`
con el fallo esperado y la prueba posterior, `limited` con el límite y la
verificación aprobada, o `not_applicable` con su motivo. El controlador conserva
los commits, la publicación y la limpieza. La entrega por transporte y la
declaración del agente se registran independientemente de los checks.

El trabajo fija la identidad del recurso y de la adaptación antes de implementar.
Un checkpoint anterior solo puede reutilizar su resultado si coinciden el SHA
de entrada, el contexto de trabajo, la identidad fijada y la evidencia de entrega
y una declaración válida según el contrato estructurado. Los registros
históricos conservan la evidencia existente.

ub-mode aporta exclusivamente instrucciones de desarrollo. MASF ejecuta las
comprobaciones aprobadas de cada aplicación mediante `setup`, `checks` y su CI,
con independencia del lenguaje. No instala ni exige Crapper, Dryer, Mutator,
adaptadores por lenguaje ni umbrales de calidad centrales. La adaptación v2
explica que las herramientas citadas por upstream solo se ejecutan si pertenecen
a las comprobaciones del proyecto. La entrega observada y la activación declarada
se registran por separado de los resultados de esas comprobaciones.

La tabla heredada `repositories.ub_mode` se descarta tras comprobar que es una
tabla. La identidad v1 conocida se puede migrar a v2 si coincide el upstream
verificado; se conserva el historial sin atribuir instrucciones nuevas a intentos
antiguos. El resto de identidades incompatibles y los recursos manipulados
siguen rechazándose. Si los checks guardados incluyen controles centrales de una
versión anterior, el controlador repite solo los checks de la aplicación sobre
el mismo candidato e invalida la revisión anterior. Un fallo propio del proyecto
sigue exigiendo reparación o intervención según su clasificación.

## Administración de configuración v1

La instalación usa un registro TOML privado con un único controlador y estado SQLite compartido. El observador autorizado valida y sustituye el TOML con revisión esperada, copia privada anterior y recibo idempotente. El controlador registra el reconocimiento de la revisión por separado. La edición y la validación son operaciones locales sobre el registro. La consulta de acceso y rama de un repositorio es una operación explícita de diagnóstico.

La edición incluye `runner.image`, `docker.network_pool` y las opciones `enabled` y `require_authentication` de `observer.actions`. La imagen global afecta a nuevas admisiones que la hereden y conserva las excepciones locales. El pool afecta a verificaciones de nuevos despachos; los workers iniciados conservan su configuración, reservas y limpieza. La vista distingue el modo activo del observador del modo guardado y comunica los pasos de reinicio. El permiso de administración del proceso actual se conserva hasta reiniciarlo. Las credenciales y los perfiles se provisionan fuera de la web, y la validación de instalación no concede al observador acceso al Engine ni ejecuta comandos.

La capacidad es un límite de ejecución global. La reserva por identidad de repositorio e issue garantiza exclusión para esa identidad. Las reservas de ejecución vigentes ocupan plaza. Las reservas de sondeo e intervención protegen la identidad durante esas operaciones. Al reducir el límite, los workers empezados continúan y las nuevas reservas de ejecución esperan. Las plazas disponibles y la configuración vigente se reconsideran en el siguiente despacho.

Un destino habilitado participa en descubrimiento, despacho y observación ordinaria de PR. Deshabilitarlo suspende esas actividades y conserva los trabajos, las evidencias y la reconciliación de integraciones iniciadas. Retirarlo requiere resolver los trabajos y PR vinculados pendientes, operaciones y recursos propios. La evidencia de un intento conserva su configuración y un cambio relevante obliga a revisar la compatibilidad antes de reutilizar evidencia. El merge manual sigue siendo el comportamiento predeterminado.

La capacidad de administración debe estar habilitada en la instalación, se restringe a loopback y usa el permiso `configure` en modo autenticado. La consulta de solo lectura publica una proyección filtrada. El navegador mantiene el borrador en memoria y el servidor conserva la decisión sobre validación y escritura. [Contrato HTTP](observacion.md#administración-del-registro).
