# MASF como software factory: diagnóstico y evolución del flujo

Fecha: 3 de diciembre de 2026. Revisión analizada: `6232faa69d00d38ca786e094971b0cdeaf17275e`, rama `masf/issue-51`.

El mismo árbol de código quedó integrado en `main` mediante `4360cb4ad134538dbfe15f5d6b0a25a6b5ff329e`. Al preparar este documento para revisión se comprobó que ambas revisiones no tienen diferencias de contenido.

## Diagnóstico

MASF tiene una base sólida para convertir una issue autorizada en un cambio revisado y comprobado sobre un SHA concreto. Conserva decisiones en código, separa al agente del publicador, recupera ejecuciones interrumpidas y trata con cuidado los cambios de alcance y de referencias. Estas propiedades tienen más valor duradero que una combinación concreta de modelos.

La siguiente evolución debería convertir esa ejecución en una **entrega cuyo comportamiento, coste y resultado se puedan demostrar**. Hoy la fábrica dispone de más información sobre sus etapas que sobre el cumplimiento del encargo, el trabajo humano que consume y el resultado después de integrar. La prioridad es cerrar esas brechas y medirlas.

La convergencia que observo en la industria es hacia plataformas que mantienen el ciclo completo: intención y escenarios, entornos ejecutables, implementación, evaluación independiente, mantenimiento del PR, integración según política y observación de la entrega. Es una interpretación de las fuentes consultadas, no un estándar universal ni una afirmación de que todas las organizaciones hayan alcanzado ese estado.

## Alcance y evidencia

Se revisaron el README, la especificación, el plan, los contratos de Docker y operación, la configuración, los workflows de CI y los módulos de admisión, cola, proveedores, checks, trabajo, intervención, observación e integración. Los hallazgos distinguen comportamiento presente, limitaciones del contrato y propuestas.

Se contrastó el estado de GitHub: [#52](https://github.com/yuloma/masf/pull/52), [#53](https://github.com/yuloma/masf/pull/53) y [#54](https://github.com/yuloma/masf/pull/54) están integrados. El análisis original se realizó sobre el head de #54 antes de su integración y se conserva vinculado a esa revisión. No debe interpretarse como una auditoría de la versión desplegada.

Validación de referencia: `python3 -m unittest discover`, con proveedores y GitHub simulados, descubrió 243 pruebas: 213 aprobadas y 30 omitidas, en 30,642 s. La primera ejecución dentro del sandbox produjo 36 errores al intentar crear sockets; la repetición con acceso a los servidores HTTP temporales de loopback terminó correctamente. Las omisiones corresponden a las suites optativas de navegador y Engine. No se ejecutaron esas aceptaciones, proveedores reales ni pruebas de producción en este análisis. Aparecieron avisos `ResourceWarning` sobre conexiones SQLite sin cerrar que conviene depurar por separado.

## Qué conviene conservar

| Capacidad actual | Valor para una fábrica |
| --- | --- |
| Identidad por repositorio e issue, leases y latido | Evita ejecuciones duplicadas y permite recuperar trabajo tras una caída. |
| Checks sobre copias del SHA y revisión vinculada al candidato | Permite explicar exactamente qué versión se comprobó. |
| Credencial de publicación reservada al controlador | El resultado del modelo no concede por sí mismo autoridad para publicar. |
| Huella de alcance, rutas protegidas y decisiones idempotentes | Hace auditables las excepciones y rechaza decisiones obsoletas. |
| Recuperación limitada, checkpoints y reparación de CI/conflictos | Reduce trabajo repetitivo del operador sin conceder permisos nuevos. |
| API, dashboard e historial con procedencia y datos desconocidos explícitos | Facilita inspeccionar fallos sin inventar costes, modelos o resultados. |
| Checks definidos por cada aplicación y su CI | Respeta las herramientas del proyecto y permite incorporar distintos lenguajes. |
| Revisión de integración que exige garantías sobre base y head | Conserva la seguridad cuando la operación remota disponible es insuficiente. |

Fuentes internas: [cola](../masf/queue.py), [trabajo](../masf/worker.py), [decisiones](../masf/actions.py), [checks](../masf/checks.py), [integración](../masf/integration.py) y [procedencia](../masf/evidence.py).

## Hacia dónde converge la industria

### 1. Diseñar el entorno de trabajo del agente

El caso de [OpenAI sobre harness engineering, 11-02-2026](https://openai.com/index/harness-engineering/) describe repositorios legibles para agentes, aplicaciones arrancables por tarea y acceso a interfaz, logs y métricas. El trabajo de ingeniería se desplaza hacia especificar intención, preparar herramientas y construir ciclos de feedback. Es un caso interno, no una comparación experimental de productividad.

**Aplicación a MASF:** invertir en un entorno donde se pueda demostrar el encargo y diagnosticar el fallo. Mejorar el prompt ayuda, pero no sustituye un navegador disponible, datos de prueba o una aplicación arrancable.

### 2. Especificaciones y escenarios como contrato de éxito

[StrongDM, 06-02-2026](https://factory.strongdm.ai/), presenta una fábrica dirigida por especificaciones y escenarios de uso, con parte de la evaluación fuera del código editable por el implementador. Es una experiencia de frontera autodeclarada; su propuesta de prescindir de revisión humana no constituye un consenso de seguridad.

**Aplicación a MASF:** separar la evidencia de comportamiento de la declaración del agente. Mantener tests del proyecto y añadir escenarios independientes donde aporten valor. El evaluador también necesita validación: un segundo modelo puede compartir los errores del primero.

### 3. Orquestación ajustada a la tarea y al modelo

[Anthropic, 24-03-2026](https://www.anthropic.com/research/harness-design-long-running-apps), estudia planificación, generación y evaluación separadas, traspasos estructurados de contexto y simplificación de la orquestación cuando mejora el modelo. Su conclusión práctica es que determinadas etapas aportan valor según la dificultad; también tienen coste y latencia.

**Aplicación a MASF:** medir cuándo ayudan los roles y las rondas adicionales. Mantener sesiones independientes para evaluar, con una política explícita sobre qué pasos exige cada clase de trabajo.

### 4. Agentes permanentes activados por eventos

[Cursor Automations, 05-03-2026](https://cursor.com/changelog/03-05-26), y la [documentación actual de GitHub Agentic Workflows](https://github.github.com/gh-aw/) describen ejecuciones por eventos o programación, con límites y permisos configurados. La unidad operativa se amplía de una conversación a un trabajo persistente que puede volver a activarse.

**Aplicación a MASF:** conservar la reconciliación por sondeo y añadir eventos cuando la latencia o el consumo de API lo justifiquen. La idempotencia existente es una ventaja para recibir eventos repetidos o fuera de orden.

### 5. El producto debe poder usarse y enseñarse

[Cursor, 24-02-2026](https://cursor.com/blog/agent-computer-use), describe entornos completos donde los agentes utilizan la aplicación y entregan capturas, vídeos y logs.

**Aplicación a MASF:** una mejora de interfaz debería llegar con recorridos de usuario y evidencia visual del SHA candidato. La disponibilidad de esas capacidades tiene que conocerse antes de consumir una construcción.

### 6. El PR se mantiene hasta resolver revisiones e integración

[Claude Ship, 23-11-2026](https://claude.com/resources/articles/introducing-claude-ship), combina revisión, mantenimiento del PR y decisiones de aprobación según políticas del equipo. PR Steward y Claude Approvals se anuncian en beta. El mantenimiento incluye CI, conflictos y feedback de revisores; la aprobación conserva reglas propias.

**Aplicación a MASF:** completar su recuperación de CI y conflictos con feedback de revisión, y resolver la integración mediante un contrato compatible con las garantías de GitHub. Este anuncio reciente muestra que el cuello de botella posterior a generar código está recibiendo inversión específica.

### 7. Control central con continuidad entre superficies

[GitHub Agents, 26-01-2026](https://github.blog/changelog/2026-01-26-introducing-the-agents-tab-in-your-repository/), reúne sesiones, PR y logs y permite continuar desde la CLI. [Agent HQ](https://github.blog/news-insights/company-news/welcome-home-agents/) propone gestionar distintos agentes en un mismo flujo.

**Aplicación a MASF:** el dashboard debe facilitar decisiones con contexto completo y permitir retomar trabajo conservando alcance, evidencia y permisos. La diferenciación de MASF puede estar en su control local, varios proveedores y reutilización del entorno de cada aplicación.

### 8. Autonomía con economía y aislamiento explícitos

La [documentación de GitHub Agentic Workflows](https://github.github.com/gh-aw/) incorpora aislamiento de credenciales, control de salida de red, escrituras separadas y presupuestos de ejecución. [DORA 2025](https://dora.dev/research/2025/dora-report/) presenta la IA como amplificador de las fortalezas y debilidades de una organización; su [marco de ROI, actualizado el 22-04-2026](https://dora.dev/ai/roi/report/), propone evaluar el retorno de la adopción.

**Aplicación a MASF:** medir costes, esperas, retrabajo y atención humana por resultado aceptado. El estudio de [METR, 24-02-2026](https://metr.org/blog/2026-02-24-uplift-update/), explica dificultades de selección y medición en sus nuevos experimentos; impide extrapolar una cifra única de aceleración a MASF.

Estas fuentes combinan documentación de producto, experiencias de proveedores e investigación. Demuestran direcciones de inversión y prácticas disponibles, con distinta fuerza de evidencia; no demuestran el retorno que obtendría esta instalación. Tampoco justifican asumir que más agentes o más tokens mejoran el resultado.

## Deficiencias y mejoras propuestas

Prioridades: **P0**, corregir antes de aumentar la confianza en la aceptación automática; **P1**, siguiente evolución operativa; **P2**, mejora posterior guiada por medidas. No equivalen a vulnerabilidades confirmadas ni a incidentes observados en producción.

### D01 · P0 · La aceptación no tiene un resultado verificable por criterio

**Observado.** `providers.SHAPES` define criterios y cambios como listas de texto y una revisión con veredicto global. `Worker.test()` registra la aprobación de comandos; `checks.run_verification()` la deriva de sus códigos de salida. No hay un contrato que vincule cada criterio con una prueba ejecutada, un artefacto y su estado de aceptación.

Un caso concreto es [#54](https://github.com/yuloma/masf/pull/54): su descripción conserva la falta de aceptación Playwright y capturas en la entrega original. Además, `tests/test_dashboard_browser.py` exige una variable optativa y los workflows actuales no la activan. El CI general puede aprobar con esa suite omitida. Publicar un borrador con limitaciones es válido; falta representar mecánicamente su grado de aceptación y separarlo de «listo para integrar».

**Mejora.** Añadir un manifiesto de aceptación por proyecto y SHA: criterio, verificador aprobado, obligatoriedad, estado (`passed`, `failed`, `not_run`, `waived`) y evidencia. Una excepción debe tener autor, motivo y alcance. Los comandos y herramientas siguen perteneciendo a cada aplicación; ub-mode conserva su función de instrucciones.

**Aceptación de la mejora.** Una prueba requerida omitida deja la aceptación incompleta aunque el proceso termine con código cero. El borrador puede mostrarla; avanzar a integración requiere resolverla o registrar una excepción autorizada. Un cambio de SHA invalida los resultados afectados.

### D02 · P1 · La admisión no representa preparación, dependencias y resultado esperado

**Observado.** `queue.eligible()` admite una issue abierta con etiqueta. Se guarda su huella y se permite que el plan solicite aclaraciones, pero no hay una evaluación estructurada de preparación: escenarios, dependencias entre issues, entorno necesario o definición de entrega.

**Consecuencia.** Se puede gastar una ronda en descubrir una dependencia pendiente o una aceptación imposible en el entorno disponible. La protección frente a cambios de alcance existe; falta elevar la calidad del encargo antes de construir.

**Mejora.** Incorporar un preflight que produzca un contrato breve: objetivo, criterios observables, límites, dependencias, verificadores y capacidades necesarias. Distinguir dependencias declaradas por una persona de hipótesis del plan. Usar una revisión humana cuando haya una decisión material de producto o de permisos.

**Aceptación.** Una issue dependiente no empieza a construir hasta cumplirse su condición; un encargo ambiguo conserva una pregunta concreta y no se amplía automáticamente.

### D03 · P1 · Falta cerrar el ciclo con el feedback de revisión de GitHub

**Observado.** MASF devuelve hallazgos de su revisor interno al implementador y repara fallos de CI y conflictos del PR. En los módulos de observación y reparación revisados no aparece una ingestión equivalente de reviews y threads de GitHub como unidades de feedback pendientes. `operator_feedback` permite intervención explícita, pero obliga a trasladar el contexto.

**Mejora.** Registrar hallazgos externos por ID, autor, revisión, SHA, ruta y estado. Aplicar una política sobre qué revisores pueden solicitar cambios y cómo se resuelven instrucciones incompatibles. Deduplicar eventos y mantener las observaciones históricas cuando un comentario quede obsoleto. Corregir y volver a verificar sin atribuirse la resolución de un thread si no está demostrada.

**Aceptación.** Un hallazgo autorizado activa una reparación única en el mismo PR; un evento repetido no duplica trabajo; un comentario de un tercero no concede permisos ni cambia el alcance. Una solicitud material nueva pasa por la decisión existente del operador.

### D04 · P1 · El presupuesto limita intentos, pero no el gasto total ni la salud del proveedor

**Observado.** Hay plazos, rondas, reintentos, backoff y uso/coste cuando la CLI los comunica. La configuración no define presupuestos acumulados de tiempo, tokens o gasto por trabajo/proyecto ni un estado compartido de disponibilidad del proveedor. El límite de peticiones de GitHub sí tiene tratamiento específico.

**Consecuencia.** Varias tareas pueden consumir intentos contra la misma cuenta agotada. Los límites de una etapa no expresan cuánto merece la pena gastar en todo el resultado.

**Mejora.** Admitir presupuestos acumulados, concurrencia por proveedor y suspensión temporal ante fallos repetidos de cuota/disponibilidad. Distinguir coste desconocido, estimado, confirmado y cuota de suscripción. Un cambio de proveedor requiere una ruta autorizada y deja rastro; un acceso denegado no se trata como permiso para buscar otra credencial.

**Aceptación.** El agotamiento común aplaza los trabajos afectados sin consumir sus rondas funcionales. Se conserva el checkpoint al alcanzar el presupuesto. Cuando el proveedor no permita limitar gasto en curso, se informa de que el control solo puede aplicarse entre llamadas o etapas.

### D05 · P1 · La revisión de integración no dispone de una vía productiva de merge automático

**Observado.** `integration.Review` admite un `conditional_update`, pero por defecto no lo tiene. `process()` solicita intervención incluso tras una evaluación favorable: la operación disponible condiciona el head y no garantiza atómicamente la base revisada. Es una limitación reconocida y correctamente protegida, no un fallo que se deba resolver retirando la comprobación.

**Mejora.** Diseñar una integración con cola de merge y validación del resultado combinado, o mantener formalmente la decisión y el merge manuales. Un prototipo debe verificar compatibilidad con reglas de rama, CI de `merge_group`, métodos de merge, plan de GitHub y permisos reales. No basta con volver a leer la base justo antes del merge: persiste la carrera.

**Aceptación.** Si cambia la base o el head, la evidencia anterior deja de habilitar la operación. Se valida el candidato que realmente se integra y se recupera una respuesta perdida sin integrar dos veces. Si el destino no ofrece esas garantías, el flujo sigue siendo manual y se explica de forma consistente en documentación y UI.

### D06 · P1 · La fábrica no observa el resultado completo de la entrega

**Observado.** `merged` confirma integración. `automatic_deploy` y las pruebas de recuperación son información de política de merge; no constituyen una etapa de despliegue, comprobación de salud ni seguimiento de una reversión del producto.

**Mejora.** Asociar el commit integrado con el pipeline de entrega existente, su artefacto, entorno, resultado y evidencia posterior. Empezar por observación de solo lectura y contratos por proyecto. Ejecutar despliegues o rollbacks exige su autorización y credenciales propias; no ampliar por defecto la autoridad del agente de construcción.

**Aceptación.** Un PR integrado con despliegue fallido aparece como integración correcta y entrega fallida. Un smoke posterior usa la versión desplegada. Un proyecto sin despliegue automático conserva una definición explícita de cuándo acaba su entrega.

### D07 · P1 · La planificación de capacidad solo expresa parte de las restricciones

**Observado.** `cli.pending_jobs()` ordena por inserción y `Workers` aplica una capacidad global. Hay concurrencia real y leases; faltan prioridades, equidad entre repositorios, dependencias de trabajo, límites por proveedor/repositorio y límite de PR abiertos pendientes de revisión.

**Mejora.** Mantener SQLite y el host único mientras sean suficientes. Añadir primero límites de trabajo en curso, prioridad con envejecimiento y capacidad por recurso. Separar construcción concurrente de integración serializada. Antes de aumentar `max_parallel_jobs`, observar colisiones sobre la base y acumulación de PR.

**Aceptación.** Un repositorio con muchas issues no monopoliza la fábrica; una cuenta sin capacidad no bloquea otra disponible; los PR pendientes respetan el límite configurado y las dependencias no se satisfacen solo porque haya un PR abierto.

### D08 · P1 · La capacidad de verificar se descubre demasiado tarde

**Observado.** `doctor` comprueba configuración, Engine, versiones de CLI y lectura de GitHub. La base se comprueba antes de construir, lo cual conviene conservar. Eso no demuestra que existan navegador, datos representativos, herramientas de aceptación específicas o artefactos requeridos por el nuevo encargo.

**Mejora.** Preparar perfiles de verificación declarados por aplicación y un preflight de capacidades reutilizable. Conservar su identidad y resultado junto al contrato de aceptación. Preparar una imagen con navegador para trabajos de UI cuando el proyecto lo necesite, sin imponer esa dependencia a todos los repositorios.

**Aceptación.** Un trabajo que exige Playwright detecta su ausencia antes de construir; el diagnóstico identifica la capacidad y el perfil aprobados que faltan. El preflight no necesita consumir una llamada de pago para comprobar binarios o servicios locales.

### D09 · P1 · El aislamiento todavía no incluye cuotas de recursos y control de salida del agente

**Observado.** Los agentes tienen contenedor, filesystem limitado, capacidades retiradas y no reciben el socket ni la credencial de publicación. `providers.invoke()` entrega la credencial de su proveedor dentro del contenedor y no configura límites de CPU, memoria, procesos ni una política de destinos de red. Los checks simples sí usan `--network none`; los perfiles Compose tienen otro contrato.

**Riesgo.** Un proceso descontrolado puede competir por recursos del host. El aislamiento del filesystem no impide que un proceso con acceso a una credencial y a red intente transmitirla. No se ha demostrado una explotación en este análisis.

**Mejora.** Añadir cuotas de recursos por perfil y una política de red compatible con cada proveedor. Evaluar proxy de credenciales donde la CLI lo permita, secretos de menor duración y separación de redes de agente y aplicación. Mantener todos los cambios propios del adaptador en su módulo y ampliar el contrato Docker.

**Aceptación.** Un proceso que excede la cuota no derriba otros trabajos; una prueba con datos sintéticos verifica destinos permitidos y bloqueados; los checks y artefactos siguen sin recibir secretos de publicación.

### D10 · P1 · Recuperación de trabajos no equivale a recuperación de la instalación

**Observado.** Hay recuperación de etapas, publicación y recursos Compose. En el código y las guías revisadas no se identifica un procedimiento completo, ensayado y versionado de backup/restauración de SQLite, evidencia, copias recuperables, configuración e identidad de la instalación, ni una política de retención conjunta.

**Mejora.** Definir el conjunto recuperable y sus referencias, copia consistente de SQLite, comprobación de integridad, objetivos de pérdida de datos y tiempo de restauración. Retener evidencia según estado y antigüedad y limpiar con propiedad verificada. Preparar migraciones de esquema con versión explícita y compatibilidad del lector antes de necesitarlas.

**Aceptación.** Restaurar en directorios temporales permite retomar un trabajo y consultar su evidencia y recibos sin duplicar la publicación. La limpieza nunca elimina una copia activa ni evidencia requerida por una intervención. La vuelta de versión se prueba con el formato de estado correspondiente.

### D11 · P1 · Falta evaluar la fábrica como sistema de producción de cambios

**Observado.** La suite cubre numerosas propiedades del motor con proveedores y GitHub simulados. Es una fortaleza. No se identifica una evaluación repetible de si una combinación de modelo, prompt, imagen y política entrega cambios correctos en una muestra estable de encargos. El piloto documenta evidencia real por ejecución, pero no reemplaza esa comparación.

**Mejora.** Crear un corpus pequeño de tareas representativas y escenarios independientes: bug, UI, cambio de API, migración, dependencia y conflicto. Comparar versiones con alcance, presupuesto y verificadores fijados. Separar regresiones deterministas del motor de evaluaciones optativas con proveedores reales y sus costes.

**Aceptación.** Una actualización de CLI, modelo o instrucciones se compara por aceptación, defectos escapados, coste y atención humana. Las tareas fallidas y sus causas se conservan; el implementador no puede modificar el conjunto independiente para mejorar su puntuación.

### D12 · P2 · Los roles y el contexto necesitan una política de complejidad

**Observado.** El flujo normal ejecuta plan, build y review. Hay checkpoints y sesiones nuevas, pero el plan es esencialmente un resumen con criterios, sin subobjetivos durables ni un registro estructurado de decisiones técnicas e hipótesis pendientes.

**Mejora.** Introducir perfiles simples de complejidad y riesgo y medir su utilidad antes de crear un editor genérico de workflows. Para tareas largas, persistir hitos verificables y traspasos breves con estado, referencias y próximos pasos. Un perfil sencillo puede reutilizar un plan ya suficiente; la política conserva las verificaciones y revisiones que exija el riesgo.

**Aceptación.** Un reinicio o cambio autorizado de proveedor retoma el hito correcto sin repetir decisiones ya tomadas. Una tarea pequeña reduce coste de orquestación sin empeorar la aceptación en el corpus. Las instrucciones persistentes se seleccionan por relevancia y procedencia.

### D13 · P2 · El historial todavía no se convierte en métricas del flujo y alertas útiles

**Observado.** Los intentos guardan tiempos, uso y explicaciones; el dashboard permite atender intervenciones. Falta una vista agregada de dónde se pierde tiempo, qué causas se repiten y cuánta atención humana exige cada entrega.

**Mejora.** Derivar métricas del historial existente, distinguir espera de ejecución y agrupar por repositorio, clase de tarea, versión y proveedor. Añadir alertas configurables sobre incidentes nuevos y trabajos sin progreso, con deduplicación y enlaces al contexto. Los canales externos deben ser elegidos y autorizados por el operador.

**Aceptación.** Se puede comparar el antes/después de una mejora sin contar solo PR creados. Un proveedor caído produce un incidente agrupado y no una notificación por tarea. Las métricas no convierten costes desconocidos en cero ni suman snapshots acumulados de tokens como consumos independientes.

### D14 · P2 · Versionar y certificar el entorno de ejecución

**Observado.** MASF registra versión de CLI y huellas del código/configuración. `build-runner.sh` empaqueta las CLIs que encuentra instaladas; las imágenes de ejemplo usan etiquetas mutables y paquetes de distribución. Esa procedencia ayuda a diagnosticar, pero no permite reconstruir necesariamente el mismo entorno.

**Mejora.** Emitir un manifiesto de compatibilidad por release: revisión MASF, digest de imágenes, versión/hash de CLIs, formatos de salida probados y perfiles certificados. Fijar artefactos donde sea viable y conservar el inventario real. Mantener pruebas de contrato por adaptador sin convertir cada diferencia de CLI en una regla del motor.

**Aceptación.** Se puede identificar y volver a usar el runner exacto de una ejecución; una CLI incompatible se detecta antes de admitir trabajo. Una actualización conserva una ruta de vuelta con estado compatible.

### D15 · P2 · Las transiciones y sus invariantes están dispersas

**Observado.** Las decisiones son código verificable y cuentan con regresiones. Sin embargo, `worker.py`, `actions.py`, `ci.py` e `integration.py` comparten estructuras de diccionarios; `queue.save()` persiste estados sin comprobar por sí mismo un catálogo de transiciones permitidas.

**Mejora.** Extraer gradualmente contratos de datos e invariantes de transición: qué evidencia requiere un estado, cuándo se invalida y qué campos deben limpiarse al cambiar de contexto. Mantener una única implementación de cada decisión y pruebas sobre los efectos observables. El tamaño de los módulos es una señal de coste de mantenimiento, no una prueba aislada de mal diseño.

**Aceptación.** Una transición ilegal o un contexto inconsistente se rechaza antes de persistir/publicar. Se mantienen los casos de caída, concurrencia, acciones pendientes y compatibilidad histórica; no hace falta reescribir todo el motor.

### D16 · P2 · Documentación y presentación de evidencia no siempre describen la revisión vigente

**Observado.** El README repite el prompt de instalación y aún presenta el motor como pendiente de implementación. La especificación deja el panel web como evaluación futura aunque existe. La descripción de #54 conserva checks del candidato original `012db59`, mientras el head analizado es `6232faa`; eso es evidencia histórica, no acreditación de la revisión analizada.

**Mejora.** Mantener una matriz de capacidades implementadas, verificadas y desplegadas; enlazar desde el PR un resumen de evidencia por head y conservar el historial separado. Actualizar instalación y operación para una release concreta, con pasos de diagnóstico y recuperación reproducibles.

**Aceptación.** Una persona nueva puede saber qué versión instala y qué comprobaciones faltan. Tras cambiar el head, el resumen vigente identifica su SHA y sus resultados; los antiguos siguen consultables como históricos. Este documento registra la deuda y no la da por corregida.

## Flujo propuesto

El controlador conserva la autoridad sobre estado, checks, reintentos y publicación. La aplicación conserva sus herramientas y criterios de aceptación. Los agentes proponen y construyen dentro de ese contrato.

```mermaid
flowchart TD
    A[Issue autorizada] --> B[Preflight: alcance, dependencias y capacidades]
    B --> C[Contrato de aceptación y presupuesto]
    C --> D[Plan proporcional y construcción aislada]
    D --> E[Checks y escenarios del SHA candidato]
    E --> F[Evaluación de criterios y revisión independiente]
    F --> G[PR con evidencia y aceptación explícitas]
    G --> H[CI, feedback de revisores y conflictos]
    H --> I[Política y validación de integración]
    I --> J[Integración autorizada]
    J --> K[Observación de entrega y salud]
    K --> L[Resultado y métricas de la fábrica]
    E -->|Fallo funcional con presupuesto| D
    H -->|Reparación autorizada| D
    B -->|Decisión de producto o permisos| M[Intervención humana con contexto]
    F -->|Evidencia insuficiente| M
    I -->|Riesgo o garantía insuficiente| M
```

Las esperas técnicas deberían liberar capacidad y conservar su próximo intento. Una intervención debe reunir motivo, evidencia, alternativas permitidas y efecto de la decisión en una sola vista. Aumentar permisos, aceptar un cambio de alcance o exceptuar una prueba sigue siendo una decisión explícita, vinculada al contexto vigente.

El borrador puede abrirse con aceptación incompleta para facilitar colaboración. Su estado visible debe distinguir «código propuesto», «aceptación completa», «integración autorizada» y «entrega observada». Estos son conceptos de producto propuestos, no estados nuevos ya implementados.

## Secuencia de mejora recomendada

| Orden | Entrega concreta | Hallazgos | Criterio de salida |
| --- | --- | --- | --- |
| 1 | Contrato de aceptación por criterio y preflight de verificadores | D01, D02, D08 | Una aceptación obligatoria omitida ya no se presenta como completa; se detecta antes de construir si falta su entorno. |
| 2 | Continuidad del PR y límites de trabajo/presupuesto | D03, D04, D07 | Feedback autorizado activa una reparación idempotente; cuota agotada y acumulación de PR no consumen construcciones inútiles. |
| 3 | Recuperación de instalación, recursos y versiones reproducibles | D09, D10, D14 | Restauración ensayada, límites de recursos y runner identificable por digest. Puede avanzar junto al paso 2. |
| 4 | Corpus y medidas del flujo | D11, D13 | Línea de base por clase de tarea, tiempos de espera y minutos humanos. Capturar los datos empieza en el paso 1. |
| 5 | Integración certificada para un repositorio piloto | D05 | Garantías de referencias y CI del resultado combinado demostradas, o decisión explícita de mantener merge manual. |
| 6 | Entrega observada y perfiles proporcionales | D06, D12 | Se distingue merge de despliegue/resultado y se comparan perfiles usando la línea de base. |
| Transversal | Contratos internos y documentación vigente | D15, D16 | Cada incremento conserva compatibilidad y deja una aceptación reproducible. |

Son unidades propuestas de trabajo, no issues creadas ni capacidades comprometidas. La estimación debe hacerse tras concretar el primer contrato y el repositorio piloto; asignar fechas ahora introduciría una precisión falsa.

## Cómo medir si mejora

La unidad principal debería ser el **cambio aceptado que cumple el encargo**, y cuando corresponda, la entrega saludable. Registrar también los trabajos cancelados o fallidos para no mejorar artificialmente la tasa excluyéndolos.

| Medida | Definición operativa |
| --- | --- |
| Tiempo total | Desde admisión hasta aceptación/integración y, por separado, hasta entrega saludable; p50 y p90 por clase de tarea. |
| Atención humana | Minutos dedicados por el operador y número de intervenciones por trabajo. Las acciones registradas no permiten inferir por sí solas esos minutos. |
| Aceptación al primer candidato | Trabajos que cumplen todos los criterios obligatorios en su primer SHA candidato / trabajos evaluados. |
| Autonomía efectiva | Trabajos aceptados sin intervención posterior a la admisión / trabajos admitidos de una misma cohorte. |
| Retrabajo | Rondas y tiempo por causa: requisito, código, revisión, infraestructura, cuota o conflicto. |
| Coste por resultado | Uso/coste conocido y gasto de ejecución por cambio aceptado, incluyendo el coste de intentos fallidos de su cohorte. Mostrar cobertura de medición. |
| Calidad posterior | Reversiones, defectos atribuibles y despliegues fallidos dentro de una ventana definida por el proyecto. |
| Flujo | Antigüedad de cola, tiempo bloqueado, PR pendientes y capacidad por proveedor/repositorio. |
| Integridad de aceptación | Criterios obligatorios aprobados, omitidos y exceptuados; referencias a la evidencia y SHA vigente. |

Empezar con una muestra comparable de trabajos pequeños y medianos. Mantener alcance y verificadores estables y comparar por clase, evitando atribuir al modelo mejoras que proceden de una imagen mejor preparada o de tareas más fáciles. No hay datos suficientes en este análisis para cuantificar el ahorro actual de MASF o prometer un porcentaje de mejora.

## Decisión estratégica sugerida

MASF puede especializarse como controlador local y auditable de una cartera de repositorios: utiliza proveedores intercambiables, respeta las verificaciones de cada aplicación y reduce la atención necesaria para llevar un encargo hasta un resultado demostrable.

Priorizaría aceptación verificable, continuidad del PR y control de capacidad. Después abordaría integración certificada y entrega observada. Añadir una plataforma distribuida, un editor general de workflows o más roles debería responder a una limitación medida del flujo. La instalación única, SQLite y los adaptadores actuales pueden sostener los primeros pasos.
