#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
ENV_FILE="${ENV_FILE:-.env.prod}"
BACKUP_ROOT="${BACKUP_ROOT:-./backups}"
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
TARGET_DIR="${BACKUP_ROOT}/prod-${TIMESTAMP}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: ${ENV_FILE} not found. Copy .env.prod.example to .env.prod first." >&2
  exit 1
fi

mkdir -p "${TARGET_DIR}"

compose() {
  docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" "$@"
}

echo "[1/3] Dumping PostgreSQL databases (ragent, keycloak, odoo)..."
for db in ragent keycloak "${ODOO_DB:-odoo_prod}"; do
  if compose exec -T postgres psql -U ragent -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='${db}'" | grep -q 1; then
    compose exec -T postgres pg_dump -U ragent -Fc "${db}" > "${TARGET_DIR}/${db}.dump"
    echo "  - Saved ${TARGET_DIR}/${db}.dump"
  else
    echo "  - Skipped ${db} (database does not exist)"
  fi
done

echo "[2/3] Creating Qdrant snapshot..."
INDEX_NAME_VAL="$(grep -E '^INDEX_NAME=' "${ENV_FILE}" | tail -n 1 | cut -d= -f2- || true)"
INDEX_NAME_VAL="${INDEX_NAME_VAL:-ragent_bge_m3_hybrid_chunks_v2}"
SNAP_JSON="$(compose exec -T api python -c "import urllib.request; req=urllib.request.Request('http://qdrant:6333/collections/${INDEX_NAME_VAL}/snapshots', method='POST'); print(urllib.request.urlopen(req, timeout=60).read().decode())" 2>/dev/null || true)"
if [[ -n "${SNAP_JSON}" ]]; then
  echo "${SNAP_JSON}" > "${TARGET_DIR}/qdrant-snapshot.json"
  SNAP_NAME="$(python3 -c "import json,sys; d=json.loads(sys.argv[1]); print((d.get('result') or {}).get('name',''))" "${SNAP_JSON}" 2>/dev/null || true)"
  if [[ -n "${SNAP_NAME}" ]]; then
    compose exec -T api python -c "import urllib.request,sys; sys.stdout.buffer.write(urllib.request.urlopen('http://qdrant:6333/collections/${INDEX_NAME_VAL}/snapshots/${SNAP_NAME}', timeout=120).read())" > "${TARGET_DIR}/${SNAP_NAME}"
    echo "  - Saved ${TARGET_DIR}/${SNAP_NAME}"
  fi
else
  echo "  - Skipped Qdrant snapshot (collection '${INDEX_NAME_VAL}' not ready or api not running)"
fi

echo "[3/3] Archiving SeaweedFS metadata/object volume..."
docker run --rm \
  -v ragent-prod_s3:/data:ro \
  -v "$(cd "${TARGET_DIR}" && pwd):/backup" \
  alpine:3.21 tar czf /backup/seaweed-s3.tar.gz -C /data .
echo "  - Saved ${TARGET_DIR}/seaweed-s3.tar.gz"

echo "Backup completed: ${TARGET_DIR}"
ls -lh "${TARGET_DIR}"
