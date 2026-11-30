# Pool configurable y reservas recuperables para Compose

Las verificaciones de MASF usan proyectos Compose efímeros. El arranque dependía de los pools automáticos de Docker cuando el perfil carecía de IPAM explícito, y las aceptaciones en un Engine saturado requerían escoger subredes a mano.

El operador puede configurar `[docker.network_pool]` con un CIDR IPv4 canónico y un `prefix_length` entero entre el prefijo del rango y 30. El preflight compara los CIDR con las redes del Engine y las rutas del host o el inventario LAN/VPN del operador. El controlador contenedorizado puede arrancar con un override explícito mediante `MASF_CONTROL_SUBNET` fuera del pool. Con el pool activo, se conserva el IPAM aprobado que declara un único bloque compatible y libre. Las instalaciones existentes pueden conservar la asignación automática y los perfiles aprobados. Para el smoke y las suites optativas, `MASF_TEST_NETWORK_CONFIG` sustituye las variables manuales anteriores.

La reserva atómica guarda el Engine, la instalación, el trabajo, el intento, las redes, los bloques y las huellas de los manifiestos congelados. El controlador contrasta etiquetas, vigencia y referencias durante la recuperación y confirma la desaparición de las redes antes de reutilizar los bloques. Una colisión concede un máximo de dos nuevos intentos, con un proyecto distinto. Si falla la limpieza, la reserva y los errores permanecen disponibles para reintentar. Los diagnósticos técnicos de red conservan el candidato y el presupuesto de implementación.

## Evidencia local

| Comando | Resultado |
| --- | --- |
| `python3 -m unittest discover -v` | 193 pruebas, 178 correctas y 15 omitidas por depender del entorno. Incluye Docker simulado y pruebas de recuperación de procesos. |
| `MASF_TEST_ENGINE=1 python3 -m unittest -v tests.test_engine tests.test_process_recovery.ComposeProcessRecovery` con `MASF_TEST_NETWORK_CONFIG` | 2 correctas. Las otras 10 quedaron bloqueadas por la ausencia del ejecutable Docker, incluidas las dos invocaciones del smoke lanzadas por una de esas pruebas. |
| `bash examples/docker/smoke-profile.sh` con `MASF_TEST_NETWORK_CONFIG` | Código 1 al invocar Docker. La sintaxis Bash y la ayuda finalizaron con código 0. |
| `docker compose config --quiet` con los manifiestos central, central con Engine, central con Engine y subred explícita, y observador | Código 127 en los cuatro casos por ausencia de Docker. PyYAML leyó los manifiestos. |
| `doctor --offline` con el TOML de ejemplo | Código 0. Las pruebas también validaron el contrato del pool y los diagnósticos por campo sin acceso al Engine. |
| `tomllib` para `examples/factory.toml` y `pyproject.toml` | Ambos TOML se leyeron correctamente. |
| `git diff --check` | Correcto sobre una copia Git temporal inicializada con el contenido recibido, incluidos los archivos nuevos. El workspace carece de metadatos Git para comprobar su SHA. |

La revisión de redes y despliegue debe aplicar la política vigente de riesgo e integración. Queda pendiente el preflight sobre el host de ensayo, la validación con Compose real y la prueba de base, candidato, concurrencia y recuperación con los pools automáticos agotados en un Engine expresamente preparado. La validación local se realizó sin publicar cambios ni modificar el daemon.
