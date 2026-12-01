# Instalación y piloto

Este protocolo se ejecutará con una revisión que ya implemente el incremento correspondiente. Los comandos `masf` de este documento son la interfaz prevista. El primer resultado de campo será un PR en un proyecto desechable elegido por el operador.

Para la instalación completa desde el prompt del README, [INSTALL.md](../INSTALL.md) indica cuándo construir las piezas pendientes, cómo poner en marcha el servicio y qué evidencia entregar. Los ejercicios de este protocolo también se pueden ejecutar por separado durante el desarrollo.

## 1. Preparar la instalación central

Para el piloto recomendado usa un host Linux con Docker Engine y Compose. El controlador también se podrá instalar directamente en Linux con Python 3.11 o superior y Git. En ambas modalidades, I1 requiere acceso de lectura a GitHub para el sondeo. Desde I2 se necesita Docker, permiso para subir una rama y crear un PR en el proyecto, y acceso a cada proveedor que tenga un rol asignado.

Trabaja en un clon de `yuloma/masf`. Selecciona la versión a evaluar y guarda el resultado de `git rev-parse HEAD`. En Docker, construye la imagen documentada en el README de esa versión, prepara las rutas y la variable `control` de la [guía de despliegue](docker.md#desplegar-el-controlador) y usa el siguiente atajo con los comandos disponibles del incremento. Desde I2 incorpora la extensión del motor a `control` como indica la guía. La configuración que se edita en el host es `$MASF_CONFIG_DIR/pilot.toml`.

```bash
masf_pilot() { "${control[@]}" run --rm controller "$@"; }
masf_pilot doctor --offline
```

Para evaluar la alternativa nativa, prepara el paquete y el mismo perfil de proyecto en otra instalación.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
masf_config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/masf"
install -d -m 700 "$masf_config_dir" "$masf_config_dir/profiles"
masf_config="$masf_config_dir/pilot.toml"
test -e "$masf_config" || install -m 600 examples/factory.toml "$masf_config"
test -e "$masf_config_dir/profiles/postgres.yaml" || install -m 600 examples/profiles/postgres.yaml "$masf_config_dir/profiles/postgres.yaml"
masf_pilot() { masf --config "$masf_config" "$@"; }
masf_pilot doctor --offline
```

A partir de I2, construye la imagen del runner según el README de la versión instalada. Configura GitHub en el servicio y autentica las CLIs seleccionadas en el entorno en que se ejecutarán. El modo de acceso y las cuotas dependen de las cuentas del operador. `doctor` debe informar de binarios, versiones y dependencias comprobables sin iniciar una tarea de pago.

## 2. Dar de alta el destino

1. Elige un repo propio de pruebas con una rama predeterminada y anota el SHA inicial. Como caso mínimo, usa `saludo.py` con una función `saludo(nombre)` que devuelva `f"Hola, {nombre}"` y una prueba existente en `tests/test_saludo.py` para la entrada `"Ana"`.
2. Verifica sobre esa base que `python3 -m unittest discover -s tests` ejecuta al menos una prueba y pasa. Es el comando del perfil de ejemplo.
3. En `pilot.toml` sustituye `example-org/masf-pilot` por el destino real y activa `enabled` de esa entrada. Elige una etiqueta existente o crea `masf:ready` en GitHub. El alta solo requiere esa configuración y los permisos del repositorio.
4. En I2 asigna `plan`, `build` y `review` a `codex`. Desde I3 puedes usar Codex para planificar e implementar y Cursor para revisar, tal como indica el ejemplo. Para una ejecución con los tres, habilita Claude Code y asigna `plan = "claude"` a ese repositorio. Guarda las credenciales fuera del TOML.
5. Comprueba `masf_pilot doctor` cuando esté disponible. Anota qué proveedores se usarán. Un proveedor pendiente de credenciales puede quedar deshabilitado.
6. Comprueba que la identidad que publicará tiene acceso al destino elegido. Registra por separado la lectura de issues, la escritura de ramas y la creación de PR. En una instalación nueva, la primera publicación real confirma las dos últimas operaciones.

## 3. Ejecutar una tarea observable

Crea una issue en el repositorio de pruebas con el siguiente encargo.

> Ajusta `saludo(nombre)` para quitar espacios de los extremos. Con `"  Ana  "` debe devolver `"Hola, Ana"`, con `"   "` debe devolver `"Hola, mundo"` y con `"Eva"` debe seguir devolviendo `"Hola, Eva"`. Añade pruebas para esos comportamientos.

Ejecuta `scan --dry-run` antes y después de añadir la etiqueta. La issue debe aparecer únicamente después de etiquetarla. Con dos ejecuciones de `scan` debe figurar una sola vez en `status`. Desde I2, `run --once` ejecuta el primer trabajo manual.

```bash
masf_pilot scan --dry-run
masf_pilot scan
masf_pilot scan
masf_pilot status
masf_pilot run --once
masf_pilot status
```

Abre el PR en borrador. Comprueba los tres ejemplos en el SHA publicado, revisa el diff, verifica qué proveedor hizo cada etapa y contrasta el resultado de los checks con el del PR. La rama base debe conservar su SHA en este repo de prueba hasta que una persona decida fusionar. El diff debe contener únicamente los cambios propios de la tarea.

Para acreditar la combinación de proveedores de I3–I4 en una sola issue, sigue el [piloto mediante serve](#piloto-i3i4-de-una-sola-issue-mediante-serve). Para el ejercicio independiente de I4, arranca el controlador con `"${control[@]}" up -d controller` en Docker, o `masf_pilot serve` en la instalación nativa. Etiqueta una **segunda issue** independiente, por ejemplo añadir al README del proyecto un ejemplo de uso de `saludo("Eva")` con su salida. El servicio ha de recogerla sin una orden manual. En Docker, ejecuta `"${control[@]}" up -d --force-recreate controller` y verifica con `masf_pilot status` que se conservan los identificadores y el PR. Los casos de caída en el punto exacto de publicación se reproducen mediante la prueba controlada de I2.

### Segundo destino con aplicación y base de datos en Docker

El piloto de campo queda pendiente de que el operador autorice un segundo `OWNER/REPO` y confirme la rama base, la etiqueta, los manifiestos, el servicio Compose y los comandos de preparación y comprobación. Usa la instalación activa con el primer destino habilitado y conserva un trabajo suyo con PR abierto para la comparación final. El host debe tener acceso a Docker Engine y al plugin Compose, a las imágenes efectivas y a los proveedores por rol. En GitHub hacen falta lectura del repositorio y sus checks, gestión de la issue y su etiqueta, escritura de ramas y creación de PR en borrador. Usa los comandos de CI existentes cuando sean aplicables. [Contrato de Docker](docker.md#ciclo-de-una-verificación).

#### Alta y comprobación de la base (AC1–AC2)

Con la cola en reposo, define `sql_repo` con el segundo slug autorizado, `first_target` con el `OWNER/REPO#N` del primer trabajo y `sql_config` con la ruta absoluta al TOML externo efectivo. Define `sql_evidence` como un directorio privado en el host y usa el array `control` de la instalación activa, con la extensión del motor. Conserva de forma privada una copia del TOML anterior. Además del primer trabajo, conserva el historial de los demás trabajos existentes del primer destino enumerados por `status --json`.

```bash
umask 077
mkdir -p "$sql_evidence"
sql_masf() { "${control[@]}" exec -T controller masf --config /etc/masf/pilot.toml "$@"; }
sql_masf status --json > "$sql_evidence/before-registration.status.jsonl"
sql_masf history "$first_target" > "$sql_evidence/before-registration.first.history.jsonl"
```

Añade al TOML una entrada `[[repositories]]` como la siguiente y adapta el slug, la etiqueta, la rama opcional y los comandos al destino autorizado. Guarda los manifiestos aprobados junto al TOML según el contrato. Registra su orden y SHA-256, la asignación efectiva de proveedores y el servicio de ejecución. Para el ejemplo PostgreSQL, `schema.sql` contiene `CREATE TABLE probe (id integer PRIMARY KEY);` y `tests/smoke.sql` comprueba que `probe` está vacía. El [smoke del perfil](../examples/docker/smoke-profile.sh) incluye ambos archivos de ejemplo.

```toml
[[repositories]]
slug = "OWNER/REPO"
enabled = true
label = "masf:ready"
# base_branch = "main"
setup = [["psql", "-X", "-v", "ON_ERROR_STOP=1", "-f", "schema.sql"]]
checks = [["psql", "-X", "-v", "ON_ERROR_STOP=1", "-f", "tests/smoke.sql"]]

[repositories.compose]
files = ["profiles/postgres.yaml", "profiles/postgres-pilot.yaml"]
service = "app"
```

Para este ejemplo, el segundo manifiesto da al volumen de datos declarado por la imagen de `app` un nombre propio del proyecto, de modo que Docker lo identifica junto al volumen de `db`. Usa el [perfil PostgreSQL](../examples/profiles/postgres.yaml) como primer manifiesto.

```yaml
services:
  app:
    volumes:
      - app-data:/var/lib/postgresql/data
volumes:
  app-data: {}
```

Valida el registro con `sql_masf doctor --offline`. Con la issue SQL sin etiqueta, aplica el TOML mediante `"${control[@]}" up -d --force-recreate controller` con el mismo proyecto y los mismos montajes de configuración, estado y trabajos. Guarda `doctor`, `status --json` e `history "$first_target"` después del alta. Compara las entradas de configuración del primer destino y las claves y referencias de sus trabajos con la captura inicial. Los eventos y artefactos anteriores deben seguir disponibles. Registra cualquier evento añadido por los sondeos de la instalación.

Define `sql_base_ref` como la rama configurada o la predeterminada de GitHub y `sql_checkout` como la ruta absoluta de un clon desechable del segundo destino, recién creado con permisos de lectura para el usuario del servicio Compose. Inicia la [captura de recursos](#evidencia-por-intento-y-numeración-coincidente-ac4ac5) antes de la comprobación. Desde el checkout de MASF, guarda `git rev-parse HEAD` y compara las huellas de `masf.evidence.revisions()` con las que devuelve el Python del controlador. Con Python y las dependencias de MASF disponibles en el host, ejecuta la misma función de verificación que usa el controlador. Usa el mismo Engine y las imágenes aprobadas. Si la instalación usa un socket Unix distinto del habitual, define `DOCKER_HOST` con su ruta en el host para el preflight y la captura. El preflight debe finalizar con código cero y cada entrada de `base-preflight/checks.json` debe mostrar código cero.

```bash
sql_preflight() (
  sql_base=$(gh api --method GET "repos/$sql_repo/commits" -f "sha=$sql_base_ref" \
    -F per_page=1 --jq '.[0].sha') || exit
  test -n "$sql_base" && test "$sql_base" != null || exit 1
  git -C "$sql_checkout" fetch --no-tags origin "$sql_base" || exit
  git -C "$sql_checkout" switch --detach "$sql_base" || exit
  sql_actual=$(git -C "$sql_checkout" rev-parse HEAD) || exit
  test "$sql_actual" = "$sql_base" || exit 1
  sql_dirty=$(git -C "$sql_checkout" status --porcelain --untracked-files=all) || exit
  test -z "$sql_dirty" || exit 1
  python3 - "$sql_config" "$sql_repo" "$sql_checkout" "$sql_base" "$sql_evidence" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

from masf.checks import verify
from masf.config import load

config, slug, checkout, sha, evidence = sys.argv[1:]
config = Path(config).resolve()
settings = load(config)
repo = next(repo for repo in settings["repositories"] if repo["slug"] == slug)
profile = repo["compose"]
print(json.dumps({
    "sha": sha, "service": profile["service"],
    "manifests": [{"path": name, "sha256": hashlib.sha256(
        (config.parent / name).read_bytes()).hexdigest()} for name in profile["files"]],
    "setup": repo["setup"], "checks": repo["checks"],
}), flush=True)
report = verify(repo, config, Path(checkout).resolve(), sha,
                Path(evidence).resolve() / "base-preflight", "sql-pilot",
                settings["service"]["step_timeout_seconds"])
sys.exit(0 if report["passed"] else 1)
PY
)
if sql_preflight > "$sql_evidence/base-preflight.log" 2>&1; then
  sql_base_rc=0
else
  sql_base_rc=$?
fi
printf '%s\n' "$sql_base_rc" > "$sql_evidence/base-preflight.exit"
```

Si falla la comprobación previa, conserva la salida y resuelve el fallo antes de etiquetar. Mantén estable la rama durante el ensayo. Si avanza antes de la admisión, archiva el directorio y los archivos `base-preflight*` y vuelve a comprobar el SHA vigente en otra copia limpia. Si existe CI para la base, registra también su SHA, ejecución, intento y conclusión.

#### Admisión y PR SQL mediante `serve` (AC3)

1. Crea la issue acordada sin etiqueta. Para el ejemplo, pide añadir a `probe` una columna `label` de texto `NOT NULL DEFAULT 'nuevo'` y verificar en `tests/smoke.sql` que un `INSERT INTO probe (id) VALUES (1)` sin `label` deja `label = 'nuevo'`. La prueba debe fallar si la fila o el valor esperado faltan. Mantén la comprobación de que la base empieza vacía antes del `INSERT` y ejecútala desde `app` contra `db`.
2. Define `sql_issue` con su número, `sql_target="$sql_repo#$sql_issue"` y `sql_label` con la etiqueta del TOML. Guarda `sql_masf status --json` y `sql_masf scan --dry-run` con la issue sin etiqueta. Comprueba que `sql_target` está ausente de ambos resultados. Tras aprobar la base, aplica la etiqueta con `gh issue edit "$sql_issue" -R "$sql_repo" --add-label "$sql_label"` y registra actor y hora UTC. Repite `sql_masf scan --dry-run` y comprueba que aparece como elegible. `serve` puede admitirla entre las dos consultas, así que conserva el log `OWNER/REPO#N queued` y el cierre de sondeo sin errores.
3. Sigue `sql_masf status --json` hasta `pr_open` y conserva `sql_masf history "$sql_target"`. Para el `pr_number` registrado, usa `gh pr view "$sql_pr" -R "$sql_repo" --json number,url,state,isDraft,body,baseRefName,baseRefOid,headRefName,headRefOid`. Comprueba `isDraft: true`, la rama base aprobada, la rama `masf/issue-N`, `Closes #N` y el diff de esquema y prueba SQL. Deja el borrador abierto.

#### Evidencia por intento y numeración coincidente (AC4–AC5)

En otra terminal del mismo host y con el mismo Engine, abre esta captura antes del preflight y mantenla activa hasta que concluya el último intento. Detén el observador con `Ctrl-C` al terminar. Correlaciona los eventos por la etiqueta de proyecto Compose. Incluye el proyecto de control en la comparación si se ejecuta en el mismo Engine.

```bash
umask 077
docker events --filter label=com.docker.compose.project \
  --format '{{.TimeNano}} {{.Type}} {{.Action}} {{.Actor.ID}} {{index .Actor.Attributes "com.docker.compose.project"}} {{index .Actor.Attributes "name"}}' \
  > "$sql_evidence/docker-events.log"
```

Por intento, conserva los eventos de `history "$sql_target"`, la fila de `status --json` y el `checks.json` referenciado por `stage_attempts`. Registra propósito, ID de intento, SHA, `service`, `commands` con salida y códigos, `profile_sha256` y `name` de proyecto. La huella del modelo efectivo puede variar con el nombre del proyecto y la ruta del checkout. Usa las huellas de los manifiestos aprobados para identificar sus contenidos. Cruza el proyecto con la captura de Docker para anotar IDs de contenedores y redes, nombres de volúmenes y su retirada. Base, candidato y cada reintento deben usar proyectos, redes y volúmenes distintos. Si el piloto real termina al primer intento, conserva la evidencia de reintentos de la prueba controlada y marca su procedencia.

Contrasta el SHA comprobado antes del etiquetado con `base`, `base_checked` y el SHA del intento con `purpose: base`. El `candidate` debe coincidir con el SHA del intento de checks aprobado, el `input_sha` de la revisión con `pass`, `published_head` y `headRefOid` de GitHub. Guarda el intento de publicación y cualquier CI del PR con su SHA, que puede corresponder a un commit de merge. [Campos por etapa](#admisión-borrador-y-trazabilidad).

Si ambos destinos tienen una issue autorizada con el mismo número, compara sus filas tras los sondeos. Debe haber una sola fila por `(repo_id, number)`, con el mismo `number` y dos `repo_id` distintos. Si los números de campo difieren, reproduce el caso con GitHub simulado y conserva el resultado del comando.

```bash
python3 -m unittest -v tests.test_factory.Discovery.test_two_pages_two_repositories_concurrent_scans
```

#### Stack de control y recuperación (AC6)

Con Docker Engine local, ejecuta los comandos siguientes desde la raíz de MASF. Ten disponibles las imágenes `postgres:17-alpine` y `masf-runner:pilot`. Guarda las salidas y códigos de retorno de cada comando.

```bash
bash examples/docker/smoke-profile.sh
MASF_TEST_ENGINE=1 python3 -m unittest -v tests.test_engine
MASF_TEST_ENGINE=1 python3 -m unittest -v tests.test_process_recovery.ComposeProcessRecovery
```

El smoke conserva una fila en el proyecto base mientras el candidato empieza vacío. `tests.test_engine.PrivateComposeChecks` levanta un proyecto de control independiente con servicios `app` y `db`, red, volumen y fila testigo `42`. Sus capturas `control_project` muestran la identidad de esos recursos y el dato después de cada resultado. Conserva también las capturas de cada `attempt` y comprueba el inventario de retirada tras éxito, salida provocada `7`, cancelación con el check activo e interrupción de la limpieza seguida de recuperación. El inventario del control debe mantenerse y el del intento debe quedar vacío. `ComposeProcessRecovery` añade la caída real del controlador durante el check, el uso del manifiesto congelado, un intento nuevo, un único PR simulado y la conservación del proyecto de control. Anota los recursos huérfanos si aparecen. [Pruebas con Engine y opciones de subred](implementacion.md#recuperación-tras-terminar-el-controlador).

#### Persistencia de ambos destinos e informe (AC7–AC8)

Con los dos trabajos en `pr_open`, toma tres capturas según el protocolo de [dos sondeos y recreación](#dos-sondeos-y-recreación-del-controlador). En cada captura incluye `sql_masf status --json`, `history` de ambos trabajos, `gh pr view` de ambos borradores y los listados de PR de las dos ramas en todos los estados. Para cada combinación de repositorio y número de issue ejecuta el siguiente comando con `capture_repo` y `capture_issue` correspondientes.

```bash
gh api --paginate --method GET "repos/$capture_repo/pulls" \
  -f state=all -f "head=${capture_repo%%/*}:masf/issue-$capture_issue" -F per_page=100 \
  --jq '.[] | {number, url: .html_url, draft, head: .head.sha}'
```

Toma la primera captura al abrirse el segundo PR, la segunda tras dos sondeos completos con `errores=0` y la tercera tras el primer sondeo sin errores posterior a `"${control[@]}" up -d --force-recreate controller`. Guarda antes los logs y los IDs de contenedor con `"${control[@]}" ps -q controller` antes y después. En cada captura debe aparecer un trabajo por clave y un PR por rama, con los mismos `repo_id`, `number`, `pr_number`, URL y head. Comprueba que el historial de ambos conserva sus intentos originales. Revisa también los vínculos de ambas issues por si apuntan a otro PR del piloto.

Completa la [plantilla privada del operador](#plantilla-de-evidencia-del-operador) con los dos destinos autorizados, la revisión probada e instalada, las huellas del motor, la política y los manifiestos, los IDs efectivos de imágenes del controlador, runner y servicios, y los proveedores y versiones por rol. Añade los comandos, horas UTC, resultados y rutas de las capturas de registro, base, intentos Compose, stack de control y tres comparaciones de persistencia. Marca cada resultado según se observó en campo con el operador, en una simulación local o quedó pendiente. Guarda el informe y las capturas en la instalación del operador.

## Piloto I3–I4 de una sola issue mediante serve

Ejecuta este ensayo en la instalación activa del operador con acceso autorizado a GitHub, Codex y Cursor. Usa el destino desechable de la sección 2 y la issue de [saludo](#3-ejecutar-una-tarea-observable). Los comandos de Compose usan el array `control` con la extensión del motor. En nativo usa la CLI y el TOML efectivos del servicio y consulta los logs a través de su supervisor. Guarda las capturas en un directorio privado de la instalación. [Guía de Docker](docker.md#desplegar-el-controlador).

### Revisión instalada, proveedores y checks de base

En el checkout de MASF, registra `git rev-parse HEAD` y comprueba que `git status --porcelain` esté vacío. Para este encargo la revisión prevista es `bc6a6e47280d72ceb9cea0d078f1b8a4dfa218df`. Registra el ID de la imagen usada por el controlador y su etiqueta `org.opencontainers.image.revision` si se construyó con `--build-arg MASF_REVISION=SHA`. Contrasta el código del checkout probado con el paquete del servicio comparando las huellas. En nativo ejecuta la segunda consulta con el Python del entorno virtual del servicio desde fuera del checkout.

```bash
python3 -c 'from masf.evidence import revisions; print(revisions())'
"${control[@]}" exec -T controller /opt/venv/bin/python -I -c \
  'from masf.evidence import revisions; print(revisions())'
```

En el TOML externo, habilita `[providers.codex]` y `[providers.cursor]` con `enabled = true` y sus ejecutables `codex` y `agent`, respectivamente. Ajusta la entrada del destino en el registro existente.

```toml
[[repositories]]
slug = "OWNER/REPO"
enabled = true
label = "masf:ready"
setup = []
checks = [["python3", "-m", "unittest", "discover", "-s", "tests"]]

[repositories.routing]
plan = "codex"
build = "codex"
review = "cursor"
```

Con la issue sin etiqueta y la cola en reposo, aplica al servicio la configuración mediante una recreación si la cambiaste. Usa los mismos montajes y las rutas de autenticación de la instalación. Guarda las versiones que devuelve `doctor` para los ejecutables del runner del destino. Confirma `repo.routing` en `status --json` y el proveedor y `cli_version` de cada intento registrado durante la tarea.

```bash
pilot_masf() { "${control[@]}" exec -T controller masf --config /etc/masf/pilot.toml "$@"; }
pilot_masf doctor --offline
pilot_masf doctor
```

Define `pilot_repo` con el slug, `pilot_base_ref` con la rama efectiva (`base_branch` o la predeterminada), `pilot_checkout` con la ruta absoluta de un clon desechable y limpio del destino y `pilot_image` con la imagen efectiva (`runner_image` o `runner.image`). Para el caso de saludo sin perfil Compose, usa el mismo runner para verificar base y candidato. Registra `docker image inspect --format '{{.Id}}' "$pilot_image"` y conserva los comandos, su salida y sus códigos de salida. Continúa tras comprobar el éxito de cada comando.

```bash
pilot_base=$(gh api "repos/$pilot_repo/commits/$pilot_base_ref" --jq .sha)
git -C "$pilot_checkout" fetch --no-tags origin "$pilot_base"
git -C "$pilot_checkout" switch --detach "$pilot_base"
git -C "$pilot_checkout" rev-parse HEAD
pilot_checks() {
  docker run --rm --pull=never --network none --user "$(id -u):$(id -g)" \
    --cap-drop ALL --security-opt no-new-privileges -e HOME=/tmp \
    --mount "type=bind,source=$pilot_checkout,target=/workspace" -w /workspace \
    "$pilot_image" python3 -m unittest discover -s tests -v
}
pilot_checks
```

Antes de etiquetar, comprueba que pasa al menos la prueba de base de `saludo("Ana")`. Mantén estable la base durante el ensayo y contrasta su SHA con `base` y `base_checked` del trabajo.

### Admisión, borrador y trazabilidad

1. Crea la issue de saludo sin la etiqueta. Define `pilot_issue` como su número y `pilot_target="$pilot_repo#$pilot_issue"`. Guarda `pilot_masf status --json` y `pilot_masf scan --dry-run`. Comprueba que la issue carece de trabajo y de resultado elegible. Guarda también un sondeo sin errores de `"${control[@]}" logs --timestamps controller` mientras la issue sigue sin etiqueta.
2. Aplica la etiqueta efectiva del TOML y registra la hora UTC y el actor del evento de GitHub. Repite `pilot_masf scan --dry-run` para confirmar elegibilidad. Deja la admisión y la ejecución a cargo de `serve`. Guarda el log con la línea `OWNER/REPO#N queued` y el cierre del sondeo correspondiente, `MASF sondeo completado, errores=0`.
3. Sigue `pilot_masf status --json` hasta `pr_open` y guarda `pilot_masf history "$pilot_target"`. Define `pilot_pr` con el `pr_number` del trabajo. Consulta el PR, verifica `isDraft: true`, la base aprobada, la rama `masf/issue-N` y el vínculo `Closes #N` en el cuerpo.

   ```bash
   gh pr view "$pilot_pr" -R "$pilot_repo" \
     --json number,url,state,isDraft,body,baseRefName,baseRefOid,headRefName,headRefOid
   pilot_head=$(gh pr view "$pilot_pr" -R "$pilot_repo" --json headRefOid --jq .headRefOid)
   git -C "$pilot_checkout" fetch --no-tags origin "$pilot_head"
   git -C "$pilot_checkout" switch --detach "$pilot_head"
   git -C "$pilot_checkout" rev-parse HEAD
   git -C "$pilot_checkout" diff "$pilot_base" "$pilot_head"
   pilot_checks
   ```

   Revisa que el diff se limite al saludo y sus pruebas. Identifica en el diff y en la salida de checks las pruebas para `"  Ana  "` → `"Hola, Ana"`, `"   "` → `"Hola, mundo"` y `"Eva"` → `"Hola, Eva"`. Si hay CI, registra enlace, intento, SHA ejecutado y conclusión, distinguiendo un posible SHA de merge del head del PR.

4. En la fila del trabajo de `status --json` y sus eventos de `history`, sigue los IDs de `stage_attempts` y conserva los artefactos señalados por `evidence_file` y `explanation.evidence`. Los originales quedan en `evidence/<repo_id>-<número>/` bajo el directorio de estado.

   | Etapa | Campos que deben concordar |
   | --- | --- |
   | Plan | `plan_attempt` identifica el intento de Codex. Anota su `input_sha`, que debe ser la base aprobada, su `cli_version` y el plan devuelto. |
   | Build | `build.stage_attempt` identifica el intento de Codex. Su evidencia referencia `plan_attempt`. Registra su `input_sha`, versión y `candidate_sha`, y contrasta este último con el evento que guardó el candidato. |
   | Checks | Los intentos de base y de candidato se distinguen por `purpose`. El intento de `checks.stage_attempt` registra `result.passed = true`, códigos de salida cero y el SHA del candidato. |
   | Review | `review.stage_attempt` identifica a Cursor y su versión. Su `input_sha` debe ser el candidato y su `result.verdict` debe ser `pass`. Contrasta sus referencias al plan y a los checks. |
   | Publicación | El intento `publish` debe confirmar el PR. Su SHA, `candidate`, `published_head` y el head consultado en GitHub deben coincidir con los SHA de checks y revisión. |

Si el trabajo se bloquea o cambia el head, conserva el historial y registra la incidencia. Acredita los criterios cuando el candidato publicado tenga su cadena completa en el mismo trabajo.

### Dos sondeos y recreación del controlador

Tras abrirse el borrador, toma una captura inicial de estado, historial y PR. Guarda dos líneas distintas de `MASF sondeo completado, errores=0` posteriores a esa captura, con sus marcas de tiempo. Toma una segunda captura y, con la cola en reposo, ejecuta `"${control[@]}" up -d --force-recreate controller` con el mismo proyecto Compose, configuración y montajes de estado y trabajos. Registra los IDs de contenedor anterior y nuevo con `"${control[@]}" ps -q controller` y guarda los logs anteriores antes de recrearlo. En nativo, reinicia la misma unidad conservando su directorio de estado y consulta su journal. Toma la tercera captura después del primer sondeo sin errores del controlador recreado.

En cada captura, cuenta las filas del mismo `slug` y número de issue en `status --json`. Debe existir una sola, con el mismo identificador (`repo_id`, `number`) y los mismos `pr_number`, `pr` y `published_head`. Comprueba que el historial conserva los intentos originales. El siguiente filtro recibe por stdin cada captura de `status --json` y devuelve la identidad que se compara entre las tres.

```bash
pilot_identity() {
  python3 -c '
import json
import sys

slug, issue = sys.argv[1:]
jobs = [json.loads(line) for line in sys.stdin if line.strip()]
matches = [job for job in jobs if job["slug"] == slug and job["number"] == int(issue)]
if len(matches) != 1 or matches[0]["state"] != "pr_open":
    sys.exit("Se esperaba un único trabajo con PR abierto")
fields = ("repo_id", "number", "pr_number", "pr", "published_head")
print(json.dumps({field: matches[0][field] for field in fields}))
' "$pilot_repo" "$pilot_issue"
}
```

Lista los PR de la rama del trabajo en todos los estados con el comando siguiente y revisa los vínculos de la issue por si apuntan a otro PR del piloto.

```bash
gh api --paginate --method GET "repos/$pilot_repo/pulls" \
  -f state=all -f "head=${pilot_repo%%/*}:masf/issue-$pilot_issue" -F per_page=100 \
  --jq '.[] | {number, url: .html_url, draft, head: .head.sha}'
```

Debe aparecer un único PR con el mismo número, URL y head en cada captura. Deja el borrador abierto y el servicio activo para la decisión del operador.

### Plantilla de evidencia del operador

| Dato | Valor o ruta privada de la captura |
| --- | --- |
| Operador, host, fecha y ventana UTC | |
| Revisión probada e instalada, huellas del motor y la política, IDs de imágenes | |
| Registro efectivo, destino, rama y etiqueta, asignación por rol y versiones de CLI | |
| Issue y PR (número y URL), clave del trabajo y SHA de base, candidato y head | |
| Checks de base y del head (comandos, pruebas ejecutadas, salida y códigos) | |
| Estado sin etiqueta, actor y hora de etiquetado, elegibilidad y sondeo de admisión | |
| IDs, proveedores, SHA, resultados y artefactos de plan, build, checks, review y publish | |
| CI de base y de PR si aplica (enlaces, intento, SHA y conclusión) | |
| Dos sondeos posteriores, recreación y primer sondeo nuevo (horas, comandos y resultados) | |
| Comparación de las tres capturas (conteos, clave del trabajo, PR y head) | |
| Intervenciones (hora, actor, motivo, comando y resultado) y criterios pendientes | |
| Segundo destino SQL, si aplica (TOML e historial antes y después, manifiestos ordenados y huellas, servicio y comprobación previa de base) | |
| Recursos Compose por intento SQL y stack de control, si aplica (proyecto, servicios, redes, volúmenes, fila testigo y retirada) | |
| Procedencia y resultado por criterio del segundo destino, si aplica (campo, simulación local o pendiente) | |

Guarda las credenciales y los registros originales en la instalación del operador. En la evidencia compartida, usa referencias a capturas depuradas.

### Cobertura registrada

| Combinación | Roles y tramo observado | Evidencia |
| --- | --- | --- |
| Codex real | Plan, build y review del PR completo previo con Codex. | Resultado previo comunicado en el encargo. La referencia del PR y su SHA quedan por incorporar desde el registro del operador. |
| Cursor real | Plan en una captura independiente con Cursor Agent `2026.11.11-b912975`. | [Catálogo de muestras](../tests/fixtures/README.md). |
| Cursor real | Review de un candidato publicado como borrador en el PR #30. También se registró una revisión sobre `51f338905ecbc645789b3805c7885ff14db981fd` con veredicto `pass`. | [Recuperación del 24 de noviembre](#evidencia-de-recuperación-autónoma-del-24-de-noviembre-de-2026). |
| Codex y Cursor reales | Build de Codex y review de Cursor en la intervención del PR #23. La revisión pidió cambios y el trabajo quedó en `needs_input`. | [Intervención del 25 de noviembre](#intervención-operativa-del-25-de-noviembre-de-2026). |
| Claude, Codex y Cursor con dobles | Plan de Claude, build de Codex y review de Cursor intercambian plan y diff verificado hasta un PR simulado. Las pruebas de contrato ejercitan los tres roles por adaptador y las de recuperación comprueban la unicidad tras fallos simulados. | [Flujo con remoto temporal](../tests/test_factory.py), [contratos](../tests/test_operation.py) y [recuperación de procesos](../tests/test_process_recovery.py). |
| Codex, Codex y Cursor reales mediante `serve` | Plan, build y review de una sola issue, desde el sondeo de admisión hasta el borrador y su persistencia. | Pendiente de ejecutar en el host del operador y completar la plantilla. |

## 4. Decidir si ampliar el uso

| Evidencia | Criterio para el piloto |
| --- | --- |
| Descubrimiento y recuperación | Dos sondeos y un reinicio dejan el mismo id de trabajo y un único PR por issue. |
| Alcance del cambio | Los tres comportamientos se verifican en el SHA del PR. El repo destino conserva su estructura y la decisión de merge. |
| Intercambio de proveedores | El plan y el diff pasan entre al menos dos CLIs reales. El registro identifica por separado cualquier adaptador que solo se ejercitó con un doble de prueba. |
| Fallos | Un check fallido impide la publicación y deja evidencia. El número de rondas se mantiene dentro del límite. Un fallo de autenticación indica qué proveedor necesita atención. |
| Alta de un segundo proyecto | Una segunda entrada en el TOML basta para descubrir su issue. Un número de issue coincidente en ambos repos produce trabajos distintos. |
| Proyecto Docker | Los checks corren en el servicio configurado y se conserva su código de salida. Los datos de la base, del candidato y del stack de desarrollo siguen siendo independientes. |
| Persistencia y limpieza | Recrear el controlador conserva SQLite, evidencia e identificadores. Terminar o cancelar una prueba retira sus contenedores, redes y volúmenes propios. |
| Coste del proceso | Quedan anotados tiempo por etapa, rondas, intervenciones y uso disponible. Si no hay datos de coste, el informe lo indica. |

Conserva en la instalación del operador la revisión de MASF, versiones de las CLIs ejecutadas, id del trabajo, SHA, URL del PR y el resultado de cada criterio. En una instalación operativa, deja `serve` activo con los repositorios autorizados. Si el operador solicitó únicamente un ensayo desechable, detén su instancia y deshabilita sus entradas de prueba al terminar.

## Capturas optativas de proveedores

Las pruebas locales de I3 usan respuestas simuladas. El operador puede ampliar las muestras con una cuenta autorizada y un repositorio desechable, usando un encargo público y reproducible para cada rol. Para cada captura, registra la salida de `--version`, el rol, el comando con sus opciones de formato, la revisión del repositorio de prueba y la procedencia de la ejecución. Guarda la salida original en la instalación del operador.

Antes de versionar una captura, elimina credenciales, identificadores personales y contenido ajeno al caso de prueba. Anota las sustituciones en el catálogo y comprueba que la muestra depurada conserva la envoltura, los eventos y la respuesta necesarios para reproducir el resultado del adaptador. La validación completa entre cuentas se acredita mediante el flujo de este piloto. [Catálogo de muestras](../tests/fixtures/README.md).

## Evidencia de recuperación autónoma del 24 de noviembre de 2026

En `yuloma/masf`, el candidato resuelto de #24 pasó checks y revisión real de Cursor antes de que la fábrica publicara el borrador [PR #30](https://github.com/yuloma/masf/pull/30). La recuperación autónoma posterior se entrega en el [PR #29](https://github.com/yuloma/masf/pull/29), que depende de #27.

La revisión `9ea085d0b3cb97cc7ea5942469cb70e1e7d2cc71` pasó 78 pruebas en el host y en la imagen del controlador con Python 3.11, con nueve casos optativos de Engine omitidos en esas suites. Los diez casos de `tests.test_engine` se comprobaron por separado, además del smoke de PostgreSQL. Ocho pasaron directamente con las subredes del smoke. Los dos perfiles privados se repitieron con subredes explícitas en sus archivos temporales porque el host había agotado sus pools automáticos. Pasaron conservando la fila del stack de control y retirando los recursos de cada intento.

Los timeouts, pérdida de respuesta, reinicios y conflictos de Git se provocaron con remotos temporales, proveedores simulados y respuestas de GitHub simuladas. Cubren reanudación con un Worker nuevo, presupuesto persistente, espera sin ocupar capacidad, conservación de archivos, repetición de revisión sobre el mismo SHA, cancelación y publicación de un PR único.

Cursor Agent `2026.11.22-e9042b2` revisó realmente la implementación `51f338905ecbc645789b3805c7885ff14db981fd` con el código montado para lectura y devolvió `pass` sin hallazgos en 143,84 segundos. El registro de instalación del operador conserva por separado los logs de aceptación y las revisiones posteriores con su SHA y versión de CLI.

## Aceptación de CI del PR 23

El ensayo real está pendiente de una ejecución autorizada en la instalación del operador. Las referencias de preparación son el PR #23 abierto, el head `d8cda48a51ee46eb285ac866e8b58d4ad89415db` y la ejecución de CI `45406357312`, con el fallo `test_check_interrupted`. El trabajo #10 conservaba el candidato `bb747e16b42c2aaf05ac9275c9625cde90a49aec` y dos rondas consumidas. Estos datos son el punto de partida del ensayo.

1. Antes de ejecutar la fábrica, registra el estado efectivo del PR #23, su head, el ID e intento de la ejecución, el nombre del check y el fallo observado. Recoge el candidato, los contadores y límites del trabajo #10 mediante `status --json` e `history 'yuloma/masf#10'`.
2. Ejecuta un sondeo y registra la discrepancia de head si persiste. Si el operador confirma que el head efectivo corresponde al trabajo, ejecuta `resume 'yuloma/masf#10' --accept-head SHA --evidence 'Evidencia revisada del PR y del diff'`. Si el límite vigente sigue agotado, añade `--add-rounds 1` a esa decisión o autoriza la ronda tras registrar el agotamiento. Conserva el operador, la huella y los SHAs de la decisión.
3. Deja que `serve` o `run --once` diagnostique el fallo observado. Comprueba la construcción con el plan vigente y el diagnóstico de `test_check_interrupted`, y conserva proveedor, modelo cuando se conozca, ronda y SHA del candidato reparado.
4. Registra el resultado de checks y revisión del mismo SHA, el head esperado del push y el nuevo head del PR #23. Comprueba que el número del PR se conserva y registra el ID, intento, SHA y conclusión de su nuevo CI. Conserva el PR abierto para la decisión de integración.

La suite local simula GitHub y el proveedor y usa un remoto Git temporal. El historial de esa prueba y el de campo se guardan en las instalaciones donde se ejecuten.

## Intervención operativa del 25 de noviembre de 2026

El trabajo #10 aceptó el head `d8cda48a51ee46eb285ac866e8b58d4ad89415db` del PR #23 y una ronda adicional. Codex `0.167.1` produjo el candidato `e1507b2efd73307e6cba93c96508314931d6bc5b`, que distingue el journal nuevo del conservado tras SIGKILL. Cursor `2026.11.22-e9042b2` pidió cambios porque la evidencia local omitía Engine y la documentación dejaba esa ejecución pendiente. El trabajo agotó sus tres rondas y quedó en `needs_input`.

La intervención posterior integró la base vigente y actualizó el harness al contrato actual de actividad, observación y reservas. La suite de 115 pruebas pasó con diez omisiones optativas de Engine. La recuperación con Compose se ejecutó por separado con Engine local y subredes explícitas y pasó, comprobando la conservación del proyecto de control y la limpieza de los recursos del trabajo. La [aceptación](implementacion.md) registra el comando y el resultado observado. Esta evidencia adicional procede de remotos temporales, GitHub simulado y un proveedor de prueba; el historial de la instalación conserva por separado las invocaciones reales de Codex y Cursor.

## Aceptación real de la revisión de integración

Pendiente de una ejecución autorizada del piloto. Registra la política externa, el proveedor y modelo comunicados, los SHA de base y head, el CI citado, la decisión de integración y cualquier despliegue observado. Con la operación de merge de GitHub disponible, la expectativa es una intervención por falta de una precondición sobre la base. Las pruebas locales del ciclo automático usan un adaptador simulado con condición sobre ambas referencias.

## Validación de ub-mode durante el desarrollo

**Registro histórico.** Las pruebas de controles centralizados descritas en esta
sección pertenecen a la integración anterior, retirada al limitar ub-mode a
instrucciones de desarrollo. Sus informes se conservan. La versión vigente usa
únicamente los checks y el CI de cada aplicación y no requiere las imágenes,
adaptadores ni comandos de `tools/ub-mode` citados en estas observaciones.
[Contrato y aceptación actuales](implementacion.md#instrucciones-ub-mode-y-comprobaciones-de-cada-aplicación).

Las pruebas de adaptadores usan simulaciones de Codex, Cursor y Claude Code con
una skill fixture. Las pruebas del controlador usan repositorios Git temporales,
un proveedor de prueba y respuestas simuladas de GitHub y de las herramientas.
La simulación cubre el transporte de Cursor por archivo, el de Codex y Claude
Code por stdin, el rechazo de recursos manipulados, los umbrales de los informes
y los estados de error. En esta intervención se ejecutaron las pruebas de
comportamiento de las cuatro variantes del fixture Python en copias exportadas
sin `.git`. Pasaron las cuatro. La ejecución real de los tres controles en
runner y Compose requiere una imagen local con el adaptador y las dependencias
fijadas. Las ejecuciones reales de Codex, Cursor y Claude Code con la skill
original también quedan pendientes. En el piloto registra por separado el
intento, el SHA, la identidad del recurso, las versiones de las herramientas
y las referencias a los informes.

Resultado local del intento del 26-11-2026:

- `python3 -m unittest discover -v` contó 195 pruebas. Pasaron 180 y se
  omitieron 15 por sus requisitos de entorno. El diagnóstico con y sin red
  se probó mediante fixtures y sustitutos locales. Una prueba preparó el
  paquete desde objetos Git locales de prueba y rechazó una revisión ausente.
- `MASF_TEST_ENGINE=1 python3 -m unittest tests.test_engine tests.test_process_recovery.ComposeProcessRecovery -v`
  ejecutó 11 pruebas. Pasaron dos y nueve dieron error porque no existe el
  binario `docker`. La prueba optativa `tests.test_ub_engine` se detuvo en
  `docker image inspect` por el mismo motivo, antes de iniciar los controles.
  También quedaron bloqueados `bash examples/docker/smoke-profile.sh` y
  `docker compose config`. El entorno carece de socket local de Docker.
- El `doctor --offline` del paquete de trabajo falla con el diagnóstico
  esperado de `manifest.json` ausente. Los objetos Git de la revisión upstream
  fijada no estaban disponibles localmente. El wheel no pudo construirse e
  instalarse porque faltan `pip`, `setuptools` y `wheel`.
- Los TOML pasan `tomllib` y se pudo leer la estructura de los YAML locales.
  `git diff --check` requiere los metadatos Git ausentes en este workspace.
  La comprobación de espacios con `git diff --no-index --check` sobre los
  archivos editados no informó problemas.

### Recuperación del trabajo #46 (30-11-2026)

Se recuperó el candidato `3a2b7af` del almacén del trabajo y se hizo rebase
sobre `c86c6f3` de `main`. La resolución conserva el pool de redes Docker y los
controles de ub-mode. La limpieza del checkout espera a que terminen los
reintentos de asignación de red; una regresión simulada cubre esa combinación.

Se empaquetaron `SKILL.md`, `README.md`, `LICENSE` y el manifiesto desde los
objetos Git originales de `unclebob/ub-mode@3da62bf3fcfd2034de41f30d920d2739e566171f`.
El `doctor --offline` del checkout y de un wheel instalado validó ese paquete.
El contenido no se descargará durante los trabajos.

Para el siguiente intento se preparó la imagen local exclusiva
`masf-runner:issue46-bootstrap`, que conserva las CLIs del runner y añade las
fuentes de las tres herramientas en `/opt/masf-tools/upstream`, sus revisiones
fijadas en `masf/ub_mode.py`, las dependencias Python fijadas y el parser Python
precargado. Se comprobó el parser con usuario sin privilegios, HOME vacío,
sistema de archivos de solo lectura y red desactivada. Esta imagen permite
completar el adaptador; todavía no acredita la ejecución integrada de los tres
controles en runner y Compose. La receta, las fuentes y los logs se conservan
como evidencia privada de la intervención. El candidato no se ha instalado
como controlador operativo.

### Verificación local del adaptador del trabajo #46

Se añadieron el adaptador y su receta bajo `tools/ub-mode`. En el entorno local
del intento se verificaron las huellas de los tres paquetes de la imagen
bootstrap y el parser con un caché de solo lectura y HOME vacío.
`MASF_UB_MODE_TEST_ADAPTER` habilitó el fixture sobre copias exportadas de Git
sin `.git`. Se observaron el caso aprobado y los bloqueos independientes por
CRAP igual a 10, similitud igual a 0,8 con un archivo fuera del diff, un
mutante superviviente y un sitio sin cubrir. Las pruebas locales también
verificaron concurrencia, baseline fallido, cobertura ausente, timeout,
comando ausente, presupuesto de sitios y discrepancia entre un archivo y el
blob del SHA candidato. La instrumentación usó el paquete fijado aunque el
checkout incluyera módulos llamados `coverage.py` y `sitecustomize.py`.

Se construyó el wheel sin red y se instaló en un entorno virtual aparte.
`doctor --offline` pasó desde el checkout y desde el wheel instalado con
`SKILL.md`, `README.md`, `LICENSE`, `adaptation.md` y `manifest.json`. Los TOML
pasaron `tomllib`. La lectura local de YAML y la comprobación de espacios con
`git diff --no-index --check` sobre los archivos editados pasaron.
`python3 -m unittest discover -v` contó 228 pruebas, con 197 aprobadas y 31
omitidas. Con el adaptador local habilitado pasaron 200 y se omitieron 28.
Las simulaciones de los tres proveedores comprobaron el transporte del
`SKILL.md` original verificado.

El workspace carece de `.git`, así que aquí quedan pendientes el rebase y
`git diff --check` respecto a la rama. El entorno también carece del ejecutable
`docker` y de socket local. Las pruebas con `MASF_TEST_ENGINE=1`,
`bash examples/docker/smoke-profile.sh`, la construcción de la imagen del
adaptador y `docker compose config` quedaron bloqueadas con un diagnóstico de
binario ausente. El fixture real de runner y Compose se detuvo en
`docker image inspect`, antes de ejecutar los controles. La reconstrucción
desde clones y wheels locales queda pendiente porque aquí solo se dispuso del
entorno bootstrap instalado, las fuentes exportadas y el caché del parser.
El smoke de la recuperación anterior corresponde a la versión previa al
adaptador. La aceptación del adaptador en runner y Compose y las ejecuciones
reales de Codex, Cursor y Claude Code quedan pendientes en el host del piloto.

### Correcciones de la revisión del PR #49 (30-11-2026)

El adaptador de Claude Code añade `--add-dir /workspace` al arrancar desde
`/tmp`, conservando los modos `acceptEdits` y `plan` y los montajes por rol.
Las pruebas de transporte simuladas comprueban ese directorio para build,
plan y review. Las ejecuciones reales de proveedores siguen pendientes.

Los hunks de eliminación conservan un rango válido sobre la línea anterior
superviviente, o sobre la línea 1 si la eliminación está al principio. Las
regresiones con Git temporal cubren eliminaciones al principio, en medio y al
final del archivo. Ambas regresiones reprodujeron los fallos antes del arreglo.

En el host de revisión, con Docker Engine local, se observaron estos resultados:

- `python3 -m unittest discover -v`: 230 pruebas, 210 aprobadas y 20 omitidas
  por sus requisitos de entorno.
- Con `MASF_TEST_ENGINE=1`, `MASF_UB_MODE_TEST_IMAGE=masf-ub-mode:review49` y el
  pool de redes de prueba configurado mediante `MASF_TEST_NETWORK_CONFIG`,
  `python3 -m unittest tests.test_ub_engine.UbModeEngine.test_deletion_only_checks_on_runner_and_compose -v`
  pasó en runner individual y Compose. El caso elimina una rama de código,
  exporta el candidato sin `.git`, verifica el rango `[2, 2]` y completa los
  controles reales sin excepciones de política.
- La imagen local de controles, construida sin red desde el bootstrap,
  tiene ID `sha256:95ac3d1ae2019f971e96f4764add499e4b81dd7e958e3a2aca096bfe3294fca3`.
- `bash examples/docker/smoke-profile.sh` pasó con el mismo pool: el candidato
  empezó vacío y la base conservó su fila de control.
- `git diff --check` pasó sobre las correcciones.

Los logs locales de esta verificación se guardaron en
`/tmp/masf-pr49-fixes-tests.log`, `/tmp/masf-pr49-fixes-engine.log` y
`/tmp/masf-pr49-fixes-smoke.log`.
