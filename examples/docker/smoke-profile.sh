#!/usr/bin/env bash
set -euo pipefail

if (( $# > 0 )); then
  case "$1" in
    --help|-h)
      if (( $# == 1 )); then
        cat <<'HELP'
Uso: bash examples/docker/smoke-profile.sh [--help | -h]

Prueba el aislamiento del perfil de PostgreSQL. Comprueba que el candidato
empieza vacío y que la base conserva su fila de control.

MASF_DOCKER_SOCKET selecciona el socket de Docker si se define.
MASF_TEST_NETWORK_CONFIG apunta al TOML con [docker.network_pool].
MASF_TEST_NETWORK_STATE_DIR permite compartir el registro entre invocaciones.
Sustituye MASF_SMOKE_BASE_SUBNET y MASF_SMOKE_CANDIDATE_SUBNET por el TOML.
HELP
        exit 0
      fi
      shift
      ;;
  esac

  printf 'Argumento desconocido: %s\n' "$1" >&2
  exit 2
fi

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
cd -- "$repo"
exec python3 -m masf.network_smoke
