# Dashboard de la instalación central

Mantén el controlador habitual (`masf --config /ruta/privada/config.toml serve`). El dashboard comparte su registro, estado y evidencia. Ejecuta el servidor HTTP en otra terminal del mismo host y abre `http://127.0.0.1:8765/dashboard/`.

```bash
masf --config /ruta/privada/config.toml observe-api --read-only
```

Usa el directorio de estado de la instalación (`$XDG_STATE_HOME/masf`, por defecto `~/.local/state/masf`). El observador con montajes de solo lectura también sirve esta vista. `--port` cambia el puerto del HTTP. [API de observación y despliegue](observacion.md).

## Consultar el tablero

**Trabajos** abre el tablero. Cada par de identificador de repositorio y número de issue ocupa una sola columna. La agrupación describe lo observado en el controlador.

| Columna | Estados de MASF |
| --- | --- |
| En curso | `planning`, `building`, `retry_wait` |
| Requiere atención | `needs_input`, `blocked` |
| Verificación | `checking`, `reviewing` |
| Integración | `publishing`, `pr_open`, `merge_review` |
| En cola | `queued` |
| Terminados | `merged`, `closed`, `cancelled` |

Si aparece un estado que el panel aún desconoce, se muestra en **Otros estados**. Un reintento programado muestra **Reintento automático**, su fecha prevista y la etapa a la que volverá cuando se hayan registrado. Una intervención muestra la causa y la reanudación prevista si consta. La hora de cada tarjeta es el inicio del intento activo comunicado por MASF. El proveedor corresponde a ese mismo intento. Las fechas se muestran en la zona horaria del navegador. La tarjeta identifica una comprobación local correcta solo si su SHA coincide con el candidato vigente o, en ausencia de candidato, con el SHA publicado.

El tablero aprovecha el ancho de la pantalla, con un margen lateral de 16 px en escritorio y 12 px en móvil. En escritorio conserva cuatro columnas: **En curso**, **Requiere atención**, **Verificación** e **Integración**, aunque solo una tenga trabajos. Las columnas vacías muestran su nombre y contador en una cabecera compacta. En pantallas de hasta 1056 px se usan dos columnas, y hasta 608 px una; en ambos casos las ocupadas aparecen antes que las vacías. **En cola** tiene una sección propia. **Terminados** conserva el contador completo y el historial recogido inicialmente. Pulsa **Ver historial** para desplegar sus tarjetas en una cuadrícula. La búsqueda y los filtros por estados terminados abren el historial automáticamente para mostrar las coincidencias; **Actualizar** conserva si lo has abierto o cerrado. El resumen distingue trabajos activos, en cola y terminados. Por ejemplo, con un PR abierto y 20 trabajos fusionados se muestran `21 trabajos · 1 activo · 20 terminados`, con el PR en su columna de Integración antes del historial.

Las tarjetas muestran el repositorio y el estado sobre el título, seguidos de la comprobación y los enlaces. La etapa, el proveedor y el inicio se muestran cuando constan y corresponden a un trabajo sin terminar. Una etapa en ejecución sin fecha indica **Sin inicio de intento registrado**. Los trabajos en espera y terminados omiten las líneas de actividad que no les corresponden; el detalle conserva la consulta de datos ausentes e históricos.

En **Buscar trabajos**, escribe parte de un título o repositorio, o un número de issue exacto con o sin `#`. Combina la búsqueda con **Repositorio** y **Estado** y pulsa **Filtrar**. **Listado** muestra el mismo conjunto de trabajos. Por ejemplo, `http://127.0.0.1:8765/dashboard/?state=building&layout=list` abre el listado de trabajos en construcción. La URL guarda los filtros aplicados y la presentación. El título de la tarjeta abre el detalle y **Volver al tablero** o **Volver al listado** restaura ese contexto. **Ver evidencia** lleva a la cronología. **Revisar intervención** abre el panel correspondiente cuando el servicio admite intervenciones.

Los enlaces externos a GitHub y su API abren en una pestaña nueva, con `noopener noreferrer` y la indicación **Se abre en una pestaña nueva** al pasar el puntero. Los enlaces a trabajos, PR observados, cronología y artefactos del propio panel conservan la pestaña actual.

El panel recorre todas las páginas de la selección antes de mostrar trabajos y contadores. Consolida las identidades repetidas si la cola cambia durante la lectura. Si falla una página, indica que faltan datos y conserva la última lectura completa cuando existe. **Actualizar** vuelve a recorrer la selección. Los formularios de intervención requieren una lectura actualizada en el panel y el servidor vuelve a validar el contexto al recibir y aplicar la decisión.

En **PR y CI**, el head, la fecha de observación y los errores de sondeo acompañan el resumen de checks. **CI correcto** requiere evidencia del head actual, lecturas correctas de las fuentes de CI y reglas de rama en el mismo sondeo, requisitos conocidos y checks observados que hayan finalizado con una conclusión compatible. El panel considera desactualizada una observación que supera dos intervalos de `service.poll_seconds` según el reloj del navegador, queda por detrás de la observación del PR o depende de una fuente de CI cuyo sondeo falló. Las ejecuciones históricas conservan su propio SHA. La revisión de integración, la política registrada y los bloqueos se muestran por separado. La autoridad sobre la integración sigue en el controlador.

## Elegir el modo de intervención

La tabla `[observer.actions]` separa la habilitación de las acciones de la autenticación. Colócala al nivel superior del TOML, por ejemplo al final del archivo.

| Modo | Configuración y arranque |
| --- | --- |
| Solo observación | `enabled = false` y arranque sin `--actions-token-file`. El valor de `require_authentication` es independiente. |
| Acciones locales | `enabled = true`, `require_authentication = false` y arranque sin `--actions-token-file`. |
| Acciones autenticadas | `enabled = true`, `require_authentication = true` y arranque con `--actions-token-file`. |

`require_authentication` vale `true` por defecto. Si se omite `enabled`, la única habilitación implícita es el arranque existente con `--actions-token-file`. El archivo es obligatorio cuando se habilitan acciones autenticadas. El arranque rechaza un archivo de token si se deshabilitan explícitamente las acciones o la autenticación. Ambas opciones son booleanas y la tabla solo admite esas dos claves. `--read-only` mantiene la observación incluso con acciones habilitadas en el TOML y es incompatible con `--actions-token-file`. Reinicia el observador para aplicar cambios.

Para una instalación personal de confianza, configura el modo local.

```toml
[observer.actions]
enabled = true
require_authentication = false
```

```bash
masf --config /ruta/privada/config.toml observe-api --port 8765
```

El modo local confía en quienes puedan alcanzar el loopback del servicio. Esto incluye procesos y usuarios del host y a quienes tengan acceso a través de un túnel o un reenvío. En este modo, el recibo y la cronología muestran la etiqueta `Operador local` y el origen **Local sin autenticación**. La etiqueta identifica el modo de operación y carece de verificación personal.

### Exigir autenticación

Para exigir autenticación desde una instalación local, conserva `enabled = true`, cambia `require_authentication` a `true` y reinicia el observador con el archivo mostrado abajo. En Docker, añade también el override de autenticación y recrea el contenedor. [Despliegue de intervenciones](observacion.md#intervenciones-en-docker).

En el host central, crea un archivo privado con la identidad del operador y un token aleatorio. Este ejemplo crea el archivo solo si su nombre está libre.

```bash
umask 077
python3 - /ruta/privada/dashboard-operator.json <<'PY'
import json
import secrets
import sys

token = secrets.token_hex(32)
with open(sys.argv[1], "x", encoding="utf-8") as auth:
    json.dump({"operator": "Operadora local", "token": token, "permissions": ["intervene"]}, auth)
print(token)
PY
masf --config /ruta/privada/config.toml observe-api --port 8765 \
  --actions-token-file /ruta/privada/dashboard-operator.json
```

Ambos modos de intervención requieren escritura en el estado, lectura de las copias conservadas y acceso a GitHub para consultar la issue, el PR y sus referencias. Conserva los mismos valores de `XDG_STATE_HOME`, `XDG_DATA_HOME` y `MASF_JOBS_DIR` que el controlador. El puerto sirve únicamente en loopback. Conserva el archivo de credenciales y el directorio de estado fuera de los montajes de agentes y checks. Una lista `permissions` vacía concede solo el acceso de observación disponible en loopback. Reinicia el servicio HTTP después de cambiar el archivo de autenticación.

### Enviar una decisión

Para operar desde otro equipo, abre un túnel SSH autenticado y visita `http://127.0.0.1:8765/dashboard/` en tu navegador local.

```bash
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 operador@host-central
```

En **Intervenciones**, abre el trabajo. Desde **Trabajos**, también puedes usar **Revisar intervención** en la tarjeta. En modo local, el detalle carga directamente los formularios disponibles. En modo autenticado, escribe el token y pulsa **Consultar acciones**. La pestaña conserva el token en memoria mientras mantienes abierto el detalle. La bandeja distingue preguntas, cambios de alcance y bloqueos. El detalle muestra los SHAs y evidencia, el efecto previsto de cada acción y el recibo. Selecciona la acción ofrecida, escribe el motivo o la respuesta y marca la confirmación antes de enviar.

| Acción | Efecto y comprobación |
| --- | --- |
| Responder pregunta | La planificación recibe la pregunta y la respuesta registradas. |
| Confirmar alcance | El operador revisa la issue y los extractos filtrados disponibles. El servidor confirma la huella del alcance observado y vuelve a planificar. |
| Autorizar rutas | El servidor comprueba el candidato, el alcance y los archivos exactos. El formulario presenta las rutas y el resumen de líneas modificadas. El operador confirma la lista antes de volver a checks. |
| Confirmar causa resuelta | El controlador vuelve a la etapa anunciada. Si el CI requería corregir el entorno o relanzar la ejecución, vuelve a observar el PR. |
| Reasignar proveedor | El servidor ofrece proveedores habilitados para los roles del trabajo. La asignación se registra para ese trabajo. |
| Ampliar rondas | El formulario calcula el nuevo límite. El servidor admite de 1 a 25 rondas adicionales en una decisión sobre un límite agotado y las vincula al alcance vigente. |
| Ampliar plazo y recuperar copia | El operador selecciona una copia de construcción compatible, actual o histórica, y confirma un plazo mayor al agotado y de hasta 86 400 segundos. La construcción continúa con su plan y archivos en una ronda ya contabilizada. |
| Aceptar commit resuelto | Revisa la base, el candidato y las rutas en conflicto. Selecciona un commit conservado en el almacén Git del trabajo para ese alcance y esa base. Se verifican ambos ancestros y se repiten checks y revisión del nuevo SHA. |
| Ampliar presupuesto de recuperación | Autoriza de 1 a 25 recuperaciones adicionales cuando se agota el presupuesto. El historial conserva el consumo, las acciones, los motivos y las construcciones. |

El panel de recuperaciones muestra la etapa y la fecha de reintento cuando el estado es `retry_wait`. Los bloqueos que requieren una decisión aparecen en **Intervenciones**. [Registrar un commit en el almacén del trabajo](especificacion.md#operaciones-del-controlador).

El servidor devuelve el recibo en estado **Aceptada** cuando registra el envío. El controlador lo procesa en su siguiente sondeo, incluso si se reinició entre ambos pasos. El recibo cambia a **Aplicada** cuando el trabajo puede continuar o a **Rechazada** cuando la revalidación detecta cambios. El dashboard sondea cada 10 segundos mientras la pestaña está visible. **Actualizar** solicita una lectura inmediata. La cronología conserva las operaciones, la evidencia, los intentos y los resultados de CI para los SHAs anteriores. Tras un conflicto, revisa el nuevo contexto y vuelve a marcar la confirmación. Si el transporte falla, **Reintentar el mismo envío** recupera el recibo con la misma clave.

## Comprobar la instalación

El primer comando verifica las dos API mediante HTTP local, una cola temporal, repositorios Git temporales y fixtures de GitHub y proveedores. El segundo usa Playwright con Chromium ya instalado. Abre el dashboard servido por la misma API, envía decisiones desde el navegador y guarda capturas PNG.

```bash
python3 -m unittest tests.test_observation_api tests.test_dashboard -v
MASF_DASHBOARD_BROWSER=1 MASF_DASHBOARD_EVIDENCE=/tmp/masf-dashboard-evidence \
  python3 -m unittest tests.test_dashboard_browser -v
```

Si usas Chromium o Chrome del sistema, puedes seleccionar su ejecutable con `MASF_DASHBOARD_CHROMIUM=/usr/bin/google-chrome` en el segundo comando. Si se omite, Playwright utiliza su Chromium instalado.

Compara `17-tablero-1440.png` y `18-tablero-390.png` con la referencia visual aportada por el operador. Revisa la jerarquía, los rótulos, el foco, el contraste y la lectura de títulos, repositorios y SHAs largos. Las demás capturas cubren carga, error, cola vacía, observación de solo lectura y los flujos de intervención y CI. La aceptación sigue el recibo hasta su aplicación, comprueba el evento correspondiente y recorre una cola de más de 100 trabajos. [Aceptación de I5](implementacion.md#i5--dashboard-e-intervención).

La regresión con un PR abierto y 20 terminados genera `26-tablero-un-activo-1440.png`, `27-tablero-un-activo-390.png`, `28-tablero-historial-1440.png` y `29-tablero-ancho-completo-1920.png`. Comprueba que el historial recogido no alarga el tablero de escritorio más allá de 850 px, las cuatro columnas se mantienen alineadas y el contenido ocupa al menos 1880 px en una pantalla de 1920 px. También verifica dos columnas a 820 px, ausencia de desbordamiento horizontal y prioridad de las columnas ocupadas en móvil, apertura del historial con teclado, conservación tras actualizar, búsqueda de un terminado y regreso desde su detalle con el filtro aplicado.

La aceptación de enlaces intercepta GitHub con una respuesta de prueba y comprueba que un clic abre otra pestaña, sin `window.opener`, conservando la URL del panel. Recorre tablero, PR y CI, detalle del trabajo y detalle del PR para validar los atributos de los enlaces externos y la navegación interna en la misma pestaña.

## Instrucciones y comprobaciones del proyecto

La evidencia distingue la entrega de ub-mode y la declaración de activación del
agente de los checks locales de la aplicación. Estos checks muestran los
resultados de los comandos configurados por el proyecto. La skill no añade
controles ni umbrales por lenguaje. Los informes de controles centrales de
versiones anteriores se mantienen como evidencia histórica; no se atribuyen a
los checks actuales.
