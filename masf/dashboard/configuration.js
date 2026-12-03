const url = "/v1/configuration";
const serviceFields = [
  ["max_parallel_jobs", "Trabajos simultáneos", 1, "Plazas de ejecución compartidas por todos los repositorios."],
  ["poll_seconds", "Intervalo de sondeo (segundos)", 1, "Tiempo entre sondeos del controlador."],
  ["step_timeout_seconds", "Plazo por etapa (segundos)", 1, "Incluye el tiempo de preparación y comprobación de la etapa."],
  ["max_build_rounds", "Rondas máximas de construcción", 1, "Una ronda funcional construye o corrige el candidato."],
  ["max_recovery_attempts", "Intentos de recuperación", 0, "Predeterminado: 2."],
  ["recovery_backoff_seconds", "Espera de recuperación (segundos)", 1, "Predeterminado: 30."],
  ["max_ci_technical_retries", "Reintentos técnicos de CI", 0, "Repiten una operación técnica de CI. Predeterminado: 2."],
  ["ci_retry_seconds", "Espera de CI (segundos)", 0, "Predeterminado: 60."],
];
const roles = { plan: "Planificación", build: "Construcción", review: "Revisión", merge_review: "Revisión de integración" };
const providers = { codex: "Codex", cursor: "Cursor", claude: "Claude" };
const origins = { local: "Excepción local", global: "Global", default: "Sin asignación" };
const modes = { disabled: "Solo observación", local: "Local sin autenticación", authenticated: "Autenticado" };
const registrationHelp = "Deshabilitar suspende admisiones, nuevos despachos y sondeos ordinarios de PR. Los workers iniciados siguen bajo sus controles y las operaciones de integración iniciadas se reconcilian. Rehabilitar permite continuar con el mismo historial.";
const policyHelp = "El merge es manual por defecto. El despliegue automático describe el efecto de integrar en este repositorio. Guardar la política no autoriza un merge ni inicia un despliegue.";
const applicationHelp = "Los límites se leen en el siguiente sondeo o despacho. La admisión nueva toma etiqueta, rama e imagen vigentes y conserva las excepciones locales. El pool se usa en verificaciones de nuevos despachos; los workers iniciados conservan su configuración, reservas y redes hasta su limpieza habitual. La integración vuelve a evaluar su evidencia si cambia el contrato. Las acciones y la autenticación del observador requieren reinicio.";
const installationLabels = {
  "runner.image": "Imagen global del runner", "docker.network_pool": "Pool Docker",
  "observer.actions.enabled": "Acciones del observador", "observer.actions.require_authentication": "Exigir autenticación",
};

export function configurationView({ node, fields, section, disclosure, when }) {
  const overview = node("div");
  const editor = node("div");
  const feedback = node("p", null, { role: "status", tabindex: "-1" });
  const element = node("div", [node("h1", "Configuración"), overview, feedback, editor]);
  const diagnostics = new Map();
  let view;
  let baseline;
  let token = "";
  let form;
  let previewBox;
  let preview;
  let sending = false;
  let retry;
  let controls = [];
  let removals = new Map();
  let removalControls = new Map();
  let newRepos = new Set();
  let overviewSnapshot = "";
  let blockedUntilEdit = false;
  let draftVersion = 0;
  let nextControl = 0;

  async function api(endpoint, payload, key) {
    const headers = token ? { Authorization: "Bearer " + token } : {};
    const options = { headers, cache: "no-store" };
    if (payload) {
      options.method = "POST";
      options.body = JSON.stringify(payload);
      headers["Content-Type"] = "application/json";
    }
    if (key) headers["Idempotency-Key"] = key;
    const response = await fetch(url + endpoint, options);
    const result = await response.json();
    if (!response.ok) {
      throw Object.assign(new Error(result.error?.message || "No se pudo completar la solicitud."), {
        code: result.error?.code, field: result.error?.field, status: response.status,
      });
    }
    return result.data;
  }

  function report(message, error = false) {
    feedback.textContent = message;
    feedback.classList.toggle("error", error);
  }

  function clearErrors() {
    controls.forEach(({ input, error }) => {
      input.removeAttribute("aria-invalid");
      error.textContent = "";
    });
  }

  function showError(error) {
    report(error.status || error.field ? error.message : "No se pudo completar la solicitud.", true);
    const owner = error.field && controls.filter(item =>
      error.field === item.field || error.field.startsWith(item.field + ".")
      || error.field.startsWith(item.field + "[")).at(-1);
    if (!owner || !owner.input.isConnected) {
      feedback.focus();
      return;
    }
    owner.input.setAttribute("aria-invalid", "true");
    owner.error.textContent = error.message;
    for (let ancestor = owner.input.parentElement; ancestor; ancestor = ancestor.parentElement) {
      if (ancestor.tagName === "DETAILS") ancestor.open = true;
    }
    owner.input.focus();
  }

  function update(data) {
    view = data;
    const snapshot = JSON.stringify([data, [...diagnostics]]);
    if (snapshot !== overviewSnapshot) {
      overviewSnapshot = snapshot;
      renderOverview(data);
    }
    if (!sending) {
      for (const repo of data.repositories) removalControls.get(repo.slug)?.(repo.activity);
    }
    if (!baseline && !editor.firstChild && data.access.writable) showAccess(data);
  }

  function renderOverview(data) {
    const { controller, access, service } = data;
    const application = {
      applied: "Aplicada por el controlador", pending: "Guardada, pendiente de aplicación",
      unconfirmed: "Guardada, aplicación sin confirmar", stale: "Guardada, último sondeo desactualizado",
    }[controller.status];
    const capacity = fields([
      ["Límite configurado", service.max_parallel_jobs], ["Último límite aplicado", controller.limit],
      ["Plazas ocupadas", controller.executing],
      ["Reservas sin clasificación", controller.unknown_leases],
      ["Último sondeo confirmado", controller.observed_at ? when(controller.observed_at) : null],
      ["Revisión guardada", node("code", data.revision)],
      ["Revisión reconocida", controller.revision ? node("code", controller.revision) : null],
    ]);
    const repositories = data.repositories.map(repo => {
      const explicit = diagnostics.get(repo.slug);
      const verified = explicit && explicit.requested === (repo.base_branch || "");
      const activity = repo.activity;
      const branch = repo.base_branch || (verified && explicit.base_branch) || "Predeterminada de GitHub"
        + (repo.last_observed_branch ? " · Última observada: " + repo.last_observed_branch : "");
      const result = verified ? "Acceso " + (explicit.access === "confirmed" ? "confirmado" : "sin confirmar")
        + " · rama " + ({ confirmed: "confirmada", unconfirmed: "sin confirmar", unchecked: "sin comprobar" }[explicit.branch])
        : repo.diagnostic === "poll_error" ? "Error de sondeo registrado" : "Acceso y rama sin comprobar";
      return node("article", [node("h3", repo.slug), fields([
        ["Habilitado", repo.enabled], ["Etiqueta", repo.label], ["Rama base", branch],
        ["Entorno", (repo.compose ? "Compose · " : "Runner · ") + (repo.runner_image || "imagen desconocida")],
        ["Origen de la imagen", origins[repo.runner_origin]], ["Diagnóstico", result],
        ["Trabajos registrados", activity.jobs], ["Trabajos pendientes", activity.pending_jobs],
        ["PR vinculados abiertos", activity.open_linked_pulls], ["Recursos por recuperar", activity.resources_pending],
        ...Object.entries(repo.roles).map(([role, route]) =>
          [roles[role], (route.provider || "—") + " · " + origins[route.origin]]),
      ])], { class: "card" });
    });
    const details = [
      ["Modo de acciones activo", modes[access.actions_mode]],
      ["Autenticación activa", access.requires_authentication],
      ["Modo de acciones guardado", modes[data.observer_actions.configured_mode]],
      ["Credencial provisionada en este observador", data.observer_actions.credential_available],
      ["Imagen global del runner", data.runner_image],
      ["Pool Docker", data.network_pool ? data.network_pool.cidr + " · /" + data.network_pool.prefix_length : "Sin configurar"],
      ["Bloques reservados", data.network_pool_diagnostic?.reserved],
      ["Disponibles en el último diagnóstico", data.network_pool_diagnostic?.available_at_last_diagnostic],
      ["Administración web", access.writable ? "Disponible con permiso de administración" : access.reason],
    ];
    overview.replaceChildren(
      section("Capacidad y aplicación", [
        node("p", application),
        data.pending_restart ? node("p", "Cambios del observador pendientes de reinicio.") : null,
        capacity,
        controller.limit != null && controller.executing > controller.limit
          ? node("p", "La ocupación supera el límite aplicado. Los workers continúan y los nuevos despachos esperan.") : null,
        node("p", "Un PR abierto, un bloqueo o una espera de reintento sin worker no ocupa una plaza."),
        disclosure("Otros ajustes de operación", fields(serviceFields.slice(1).map(([key, label]) =>
          [label, String(service[key] ?? "Desconocido") + (data.service_inherited.includes(key) ? " · Predeterminado" : "")]))),
      ]),
      section("Repositorios", [node("p", registrationHelp), ...repositories]),
      section("Proveedores", Object.entries(data.providers).map(([name, provider]) => node("article", [
        node("h3", providers[name]),
        fields([["Habilitado", provider.enabled], ["Modelo solicitado", provider.requested ?? "Predeterminado de la CLI"],
          ["Último modelo efectivo observado", provider.observed?.effective],
          ["Fecha de la observación", provider.observed?.at ? when(provider.observed.at) : null]]),
      ], { class: "card" }))),
      section("Instalación", [fields(details),
        data.pending_restart ? node("ul", data.observer_actions.restart_steps.map(step => node("li", step))) : null]),
    );
  }

  function showAccess(data) {
    const button = node("button", "Abrir edición", { type: "submit" });
    const input = node("input", null, { type: "password", autocomplete: "off", required: "" });
    const unlock = node("form", [
      data.access.requires_authentication ? node("label", ["Token del operador", input]) : null, button,
    ]);
    unlock.addEventListener("submit", async event => {
      event.preventDefault();
      button.disabled = true;
      token = data.access.requires_authentication ? input.value : "";
      try {
        loadEditor(await api("/edit"));
        report("");
        form.querySelector("h2").focus();
      } catch (error) {
        token = "";
        showError(error);
        button.disabled = false;
      }
    });
    editor.append(unlock);
  }

  function invalidate() {
    draftVersion += 1;
    preview = null;
    retry = null;
    blockedUntilEdit = false;
    previewBox.replaceChildren();
    clearErrors();
  }

  function control(path, text, initial, options = {}) {
    const { type = "text", hint, minimum, maximum, hidden, choices, required = false } = options;
    const field = path[0] === "repositories"
      ? "repositories[" + path[1] + "]." + path.slice(2).join(".") : path.join(".");
    if (hidden) return node("p", text + " · valor privado. Edítalo en el registro del operador.");
    const id = "cfg-" + nextControl++;
    const error = node("span", null, { id: id + "-error", class: "error", "aria-live": "polite" });
    const help = hint ? node("span", hint, { id: id + "-hint", class: "meta" }) : null;
    const attributes = {
      id, "aria-describedby": (hint ? id + "-hint " : "") + id + "-error",
      ...(required ? { required: "" } : {}),
    };
    let input;
    if (choices) {
      input = node("select", choices.map(([value, name]) => node("option", name, { value })), attributes);
      input.value = initial == null ? "" : String(initial);
    } else if (type === "json") {
      input = node("textarea", initial == null ? "" : JSON.stringify(initial), { ...attributes, rows: 2, spellcheck: "false" });
    } else {
      input = node("input", null, { ...attributes, type, ...(minimum == null ? {} : { min: minimum, step: 1 }),
        ...(maximum == null ? {} : { max: maximum }) });
      if (type === "checkbox") input.checked = Boolean(initial);
      else input.value = initial ?? "";
    }
    const original = type === "checkbox" ? input.checked : input.value;
    controls.push({ path, field, input, error, original, type });
    input.addEventListener("input", invalidate);
    if (type === "checkbox") {
      return node("label", [input, node("span", text), help, error], { class: "configuration-checkbox" });
    }
    return node("label", [node("span", text), input, help, error]);
  }

  function routeFields(path, values, inherited) {
    return Object.entries(roles).map(([role, label]) => control([...path, role], label, values?.[role], {
      choices: [["", inherited ? "Heredar · " + (baseline.routing[role] || "sin asignación") : "Sin asignación"],
        ...Object.entries(providers)],
    }));
  }

  function loadEditor(data) {
    baseline = data;
    controls = [];
    removals = new Map();
    removalControls = new Map();
    newRepos = new Set();
    const settings = serviceFields.map(([name, label, minimum, hint]) =>
      control(["service", name], label, data.service_inherited.includes(name) ? null : data.service[name], {
        type: "number", hint, minimum, required: serviceFields.slice(0, 4).some(field => field[0] === name),
      }));
    const providerFields = Object.entries(providers).map(([name, title]) => {
      const provider = data.providers[name];
      return disclosure(title, node("div", [
        ...[
          ["enabled", "Habilitación", { choices: [["", "Sin configurar"], ["true", "Habilitado"], ["false", "Deshabilitado"]] }],
          ["executable", "Ejecutable", {}], ["model", "Modelo solicitado", {}],
        ].map(([key, label, spec]) => control(["providers", name, key], label, provider.editable[key], {
          ...spec, hidden: provider.hidden.includes(key),
        })),
        node("p", "Último modelo efectivo observado: " + (provider.observed?.effective || "sin comprobar")
          + (provider.observed?.at ? " · " + when(provider.observed.at) : "") + ". El alias solicitado no acredita su disponibilidad."),
      ], { class: "configuration-fields" }));
    });
    const repoList = node("div", data.repositories.map(repo => repositoryForm(repo.slug, repo)));
    const newSlug = node("input", null, { type: "text", placeholder: "organización/repositorio", spellcheck: "false" });
    const add = node("button", "Añadir repositorio", { type: "button" });
    add.addEventListener("click", () => {
      const slug = newSlug.value.trim();
      if (!/^[\p{L}\p{N}_.-]+\/[\p{L}\p{N}_.-]+$/u.test(slug) || slug.split("/").some(part => [".", ".."].includes(part))) {
        report("Introduce un identificador propietario/repositorio.", true);
        newSlug.focus();
        return;
      }
      if ([...data.repositories.map(repo => repo.slug), ...newRepos].some(name => name.toLowerCase() === slug.toLowerCase())) {
        report("Ese repositorio ya figura en el borrador.", true);
        newSlug.focus();
        return;
      }
      invalidate();
      newRepos.add(slug);
      const card = repositoryForm(slug, { editable: { enabled: false, setup: [], checks: [] }, hidden: [] }, true);
      repoList.append(card);
      newSlug.value = "";
      card.querySelector("input").focus();
    });
    previewBox = node("div");
    const validate = node("button", "Validar y revisar cambios", { type: "submit" });
    form = node("form", [
      node("h2", "Editar configuración", { tabindex: "-1" }),
      node("fieldset", [node("legend", "Capacidad"), node("div", settings.slice(0, 4), { class: "configuration-fields" }),
        disclosure("Recuperación y reintentos técnicos", node("div", settings.slice(4), { class: "configuration-fields" }))]),
      node("fieldset", [node("legend", "Proveedores y roles globales"),
        node("div", routeFields(["routing"], data.routing, false), { class: "configuration-fields" }),
        ...providerFields]),
      node("fieldset", [node("legend", "Repositorios y políticas"), repoList,
        node("div", [node("label", ["Nuevo repositorio (propietario/repositorio)", newSlug]), add], { class: "configuration-fields" })]),
      installationFields(data),
      validate, previewBox,
    ], { class: "configuration-editor", novalidate: "" });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (sending || retry || blockedUntilEdit) return;
      clearErrors();
      const invalid = controls.find(({ input }) => !input.validity.valid);
      if (invalid) {
        showError({ field: invalid.field, message: invalid.input.validity.valueMissing
          ? "Completa este campo." : invalid.input.max
            ? "Introduce un entero entre " + invalid.input.min + " y " + invalid.input.max + "."
            : "Introduce un entero mayor o igual que " + invalid.input.min + "." });
        return;
      }
      try {
        const payload = { revision: baseline.revision, changes: collect() };
        const version = draftVersion;
        sending = true;
        validate.disabled = true;
        const result = await api("/validate", payload);
        if (version !== draftVersion) return;
        report("");
        preview = { payload, result };
        renderPreview();
      } catch (error) {
        if (error.code === "revision_conflict") offerLatest();
        showError(error);
      } finally {
        sending = false;
        validate.disabled = false;
      }
    });
    editor.replaceChildren(form);
  }

  function installationFields(data) {
    const boolean = [["true", "Sí"], ["false", "No"]];
    const enabled = control(["docker", "network_pool", "enabled"], "Usar pool Docker configurable",
      Boolean(data.network_pool), { type: "checkbox" });
    const cidr = control(["docker", "network_pool", "cidr"], "CIDR del pool Docker", data.network_pool?.cidr,
      { required: true, hint: "Rango IPv4 canónico libre en el host, la LAN, la VPN y el Engine. Ejemplo: 10.250.0.0/16." });
    const prefix = control(["docker", "network_pool", "prefix_length"], "Prefijo de cada bloque",
      data.network_pool?.prefix_length ?? 24, { type: "number", minimum: 0, maximum: 30, required: true });
    const toggle = enabled.querySelector("input");
    const updatePool = () => {
      [cidr, prefix].forEach(field => { field.querySelector("input").disabled = !toggle.checked; });
    };
    toggle.addEventListener("input", updatePool);
    updatePool();
    return node("fieldset", [node("legend", "Instalación"),
      control(["runner", "image"], "Imagen global del runner", data.runner.editable.image,
        { required: true, hidden: data.runner.hidden.includes("image"),
          hint: "Se usa en nuevas admisiones que hereden la imagen global. Las excepciones por repositorio se conservan." }),
      node("h3", "Acciones y autenticación"),
      node("div", [
        control(["observer", "actions", "enabled"], "Acciones del observador", data.observer_actions.enabled, { choices: boolean }),
        control(["observer", "actions", "require_authentication"], "Exigir autenticación",
          data.observer_actions.require_authentication, { choices: boolean }),
      ], { class: "configuration-fields" }),
      node("p", "Guardar conserva el acceso actual hasta reiniciar el observador. El modo autenticado requiere una credencial privada y --actions-token-file; para los demás modos retira esa opción al reiniciar. El token se provisiona fuera de la web."),
      node("h3", "Redes de los checks"), enabled,
      node("div", [cidr, prefix], { class: "configuration-fields" }),
      node("p", "Sin pool configurable, Docker asigna las redes sin IPAM explícito. Guardar valida el formato; la comprobación de rutas del host y del Engine se realiza con network-preflight desde el host. Las reservas existentes se conservan."),
    ]);
  }

  function repositoryForm(slug, repo, fresh = false) {
    const values = repo.editable;
    const path = ["repositories", slug];
    const item = (name, title, opts) => control([...path, name], title, values[name],
      { ...opts, hidden: repo.hidden.includes(name) });
    const advanced = [
      item("runner_image", "Imagen del runner", { hint: "Vacío hereda la imagen global." }),
      item("setup", "Preparación (listas JSON de argumentos)", { type: "json", hint: 'Ejemplo: [["make","setup"]]. Usa [] si no hay preparación.' }),
      item("checks", "Checks (listas JSON de argumentos)", { type: "json", hint: 'Ejemplo: [["make","test"]]. Los argumentos se pasan sin shell implícita.' }),
      item("protected_paths", "Rutas protegidas (lista JSON)", { type: "json" }),
    ];
    const profiles = baseline.compose_profiles;
    const profileIndex = profiles.findIndex(profile => profile.service === values.compose?.service
      && JSON.stringify(profile.files) === JSON.stringify(values.compose.files));
    advanced.push(control([...path, "compose"], "Perfil Compose aprobado", profileIndex < 0 ? "" : profileIndex,
      { choices: [["", "Sin perfil"], ...profiles.map((profile, index) =>
        [String(index), profile.files.join(" + ") + " · " + profile.service])], hidden: repo.hidden.includes("compose") }));
    const policy = values.merge_policy || {};
    const boolean = [["", "Predeterminado"], ["true", "Sí"], ["false", "No"]];
    const policyControl = (key, title, options) => control([...path, "merge_policy", key], title, policy[key], options);
    const policyFields = repo.hidden.includes("merge_policy") ? [node("p", "Política privada. Edítala en el registro del operador.")] : [
      policyControl("enabled", "Integración automática", { choices: boolean, hint: "Predeterminado: deshabilitada." }),
      policyControl("method", "Método de merge", { choices: [["", "Sin configurar"], ["merge", "Merge"], ["squash", "Squash"], ["rebase", "Rebase"]] }),
      policyControl("automatic_deploy", "El merge desencadena despliegue automático", { choices: boolean }),
      policyControl("allowed_risks", "Clases de riesgo permitidas", { type: "json", hint: 'Lista JSON: ["low","elevated"].' }),
      policyControl("critical_paths", "Rutas críticas (lista JSON)", { type: "json" }),
      policyControl("human_only_paths", "Rutas de decisión humana (lista JSON)", { type: "json" }),
      policyControl("required_ci", "CI requerido por riesgo", { type: "json", hint: 'Objeto JSON: {"low":["unit tests"]}.' }),
      policyControl("proof_checks", "Checks de evidencia", { type: "json", hint: "Objeto JSON con integration, migration, compatibility o recovery y listas de checks." }),
    ];
    const result = node("p", "Acceso y rama sin comprobar.", { role: "status" });
    const diagnose = node("button", "Comprobar acceso y rama", { type: "button" });
    diagnose.addEventListener("click", async () => {
      diagnose.disabled = true;
      const branch = controls.find(entry => entry.field === "repositories[" + slug + "].base_branch")?.input.value || "";
      try {
        const report = await api("/diagnose", { slug, base_branch: branch || null });
        diagnostics.set(slug, { ...report, requested: branch });
        update(view);
        result.textContent = report.access === "unconfirmed" ? "Acceso sin confirmar."
          : (report.branch === "confirmed" ? "Acceso y rama confirmados" : "Acceso confirmado, rama sin confirmar")
            + " · " + (report.base_branch || "rama desconocida");
      } catch (error) {
        result.textContent = error.message;
      } finally {
        diagnose.disabled = false;
      }
    });
    const remove = node("button", fresh ? "Descartar alta" : "Marcar para retirar", { type: "button" });
    const marker = node("p", null, { role: "status" });
    function updateRemoval(activity) {
      const blocked = activity && Object.entries(activity).some(([key, value]) => key !== "jobs" && value > 0);
      const marked = removals.get(slug);
      remove.disabled = Boolean(blocked && !marked);
      marker.textContent = marked ? "Retirada pendiente de guardar. Se conserva el historial."
        : blocked ? "Quedan trabajos, PR, operaciones o recursos pendientes. Puedes deshabilitar el repositorio." : "";
    }
    if (!fresh) removalControls.set(slug, updateRemoval);
    updateRemoval(repo.activity);
    const content = [
      node("div", [
        item("enabled", "Habilitado", { type: "checkbox" }), item("label", "Etiqueta de admisión", { required: true }),
        item("base_branch", "Rama base", { hint: "Vacío usa la rama predeterminada de GitHub." }),
      ], { class: "configuration-fields" }),
      node("div", [diagnose, result]),
      disclosure("Roles de este repositorio", node("div", repo.hidden.includes("routing")
        ? [node("p", "Asignaciones privadas. Edítalas en el registro del operador.")]
        : routeFields([...path, "routing"], values.routing, true), { class: "configuration-fields" })),
      disclosure("Entorno y comprobaciones", node("div", advanced, { class: "configuration-fields" })),
      disclosure("Integración y protección", [node("p", policyHelp), node("div", policyFields, { class: "configuration-fields" })]),
      remove, marker,
    ];
    const card = disclosure(slug, content);
    card.open = fresh;
    remove.addEventListener("click", () => {
      invalidate();
      if (fresh) {
        newRepos.delete(slug);
        controls = controls.filter(entry => entry.path[1] !== slug || entry.path[0] !== "repositories");
        card.remove();
        form.querySelector("input[placeholder]").focus();
      } else {
        const marked = !removals.get(slug);
        removals.set(slug, marked);
        card.querySelectorAll("input,textarea,select").forEach(element => { element.disabled = marked; });
        remove.textContent = marked ? "Cancelar retirada" : "Marcar para retirar";
        updateRemoval(view.repositories.find(repo => repo.slug === slug)?.activity);
      }
    });
    return card;
  }

  function collect() {
    const changes = {};
    const poolEnabled = controls.find(entry => entry.field === "docker.network_pool.enabled").input.checked;
    let poolChanged = false;
    for (const { path, input, original, type, field } of controls) {
      if (input.disabled) continue;
      const raw = type === "checkbox" ? input.checked : input.value;
      // The checkbox selects pool creation/removal; it is not part of the TOML schema.
      if (field === "docker.network_pool.enabled") {
        poolChanged = raw !== original;
        continue;
      }
      const newRequired = (path[0] === "repositories" && newRepos.has(path[1])
        && ["enabled", "label", "setup", "checks"].includes(path[2]))
        || (path[0] === "docker" && poolEnabled && !baseline.network_pool);
      if (raw === original && !newRequired) continue;
      let value = raw === "" ? null : raw;
      try {
        if (value !== null && type === "json") value = JSON.parse(raw);
        if (value !== null && type === "number") {
          value = Number(raw);
          if (!Number.isSafeInteger(value)) {
            throw Object.assign(new Error("Introduce un número entero válido."), { field });
          }
        }
        if (path[0] === "observer" || (path[0] === "providers" && path[2] === "enabled") || (path[2] === "merge_policy" &&
            ["enabled", "automatic_deploy"].includes(path[3]))) {
          value = value === null ? null : raw === "true";
        }
        if (path[0] === "repositories" && path[2] === "compose" && value !== null) {
          value = baseline.compose_profiles[Number(raw)];
        }
      } catch (error) {
        if (error.field) throw error;
        throw Object.assign(new Error("Revisa el formato JSON del campo."), { field });
      }
      let target = changes;
      for (const key of path.slice(0, -1)) {
        if (!Object.hasOwn(target, key)) Object.defineProperty(target, key, { value: {}, enumerable: true, writable: true });
        target = target[key];
      }
      target[path.at(-1)] = value;
    }
    if (poolChanged && !poolEnabled) {
      changes.docker ||= {};
      changes.docker.network_pool = null;
    }
    for (const [slug, remove] of removals) {
      if (!remove) continue;
      changes.repositories ||= {};
      changes.repositories[slug] = null;
    }
    return changes;
  }

  function renderPreview() {
    const summary = preview.result.summary;
    const save = node("button", retry ? "Reintentar el mismo envío" : "Guardar cambios", { type: "button" });
    save.addEventListener("click", saveChanges);
    const values = new Map(preview.result.values.map(change => [change.field, change]));
    const display = value => value == null ? "Heredado o sin configurar" : value === true ? "Sí" : value === false ? "No"
      : typeof value === "object" ? JSON.stringify(value) : String(value);
    previewBox.replaceChildren(node("h3", "Resumen antes de guardar"),
      summary.length ? node("ul", summary.map(item => {
        const change = values.get(item);
        const title = serviceFields.find(([key]) => item === "service." + key)?.[1] || installationLabels[item] || item;
        return node("li", change ? title + " · " + display(change.before) + " → " + display(change.after) : title);
      })) : node("p", "El borrador no cambia el registro."),
      node("p", applicationHelp),
      preview.result.pending_restart ? node("div", [
        node("p", "Modo del observador tras reiniciar: " + modes[preview.result.observer_actions.configured_mode]),
        node("ul", preview.result.observer_actions.restart_steps.map(step => node("li", step))),
      ]) : null,
      summary.length ? save : node("span"));
    if (summary.length) save.focus();
  }

  function offerLatest() {
    const button = node("button", "Cargar revisión actual y conservar el borrador", { type: "button" });
    blockedUntilEdit = true;
    previewBox.replaceChildren(button);
    button.addEventListener("click", async () => {
      try {
        const latest = await api("/edit");
        // Preserve the draft, including invalid input. Review against the new revision explicitly.
        baseline.revision = latest.revision;
        update(latest);
        blockedUntilEdit = false;
        previewBox.replaceChildren(node("p", "Revisión actual cargada. Vuelve a validar y revisa los campos que editarás."));
        form.querySelector('button[type="submit"]').focus();
      } catch (error) {
        showError(error);
      }
    });
  }

  async function saveChanges() {
    if (sending || !preview) return;
    sending = true;
    const attempt = retry || { payload: preview.payload, key: crypto.randomUUID() };
    const locked = [...form.elements].filter(element => !element.disabled);
    locked.forEach(element => { element.disabled = true; });
    try {
      const receipt = await api("/save", attempt.payload, attempt.key);
      retry = null;
      preview = null;
      blockedUntilEdit = false;
      report("Guardada · aplicación pendiente de confirmación por el controlador."
        + (receipt.pending_restart ? " Cambios del observador pendientes de reinicio." : ""));
      feedback.focus();
      // The write is confirmed even if the follow-up read has a transport failure.
      previewBox.replaceChildren();
      const reload = node("button", "Cargar configuración guardada", { type: "button" });
      reload.addEventListener("click", async () => {
        try {
          const latest = await api("/edit");
          update(latest);
          loadEditor(latest);
        } catch (error) {
          showError(error);
        }
      });
      editor.replaceChildren(reload);
      reload.click();
      return receipt;
    } catch (error) {
      locked.forEach(element => { element.disabled = false; });
      if (!error.status || error.status >= 500) {
        retry = attempt;
        renderPreview();
      } else if (error.code === "revision_conflict") {
        preview = null;
        retry = null;
        offerLatest();
      }
      showError(error);
    } finally {
      sending = false;
      locked.forEach(element => { element.disabled = false; });
    }
  }

  return { element, update };
}
