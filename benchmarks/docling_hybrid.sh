#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

export RAGENT_IMAGE=ragent/backend:docling-hybrid RAGENT_WEB_IMAGE=ragent/web:docling
export INSTALL_MODELS=1 INSTALL_OPENVINO=1
export WEB_PORT=3028 KEYCLOAK_PORT=8188 OIDC_PUBLIC_URL=http://localhost:8188 JAEGER_PORT=16792
export EMBEDDER=bge MODEL_BACKEND=openvino MODEL_DEVICE=cpu MODEL_CPU_THREADS=6
export EMBEDDING_MODEL_PATH=/models/bge-m3-int8-ov MODEL_REVISION=138ab1770a737dc929654b2c5e35bf9d316ab80c
export RERANKER_REVISION=d31e461aebf0e78125d8bfb53339f4ea80ded2d9
export LLM_MODE=fake LLM_API_KEY= OCR_ENABLED=true
export UPLOAD_LIMIT_PER_MINUTE=120 CHAT_LIMIT_PER_MINUTE=600 OTEL_ENDPOINT=http://jaeger:4317

results="$PWD/artifacts/bizdocbench-docling-hybrid"
only=()
subset=()
project_suffix=
if [[ ${1:-} == --smoke ]]; then
    shift
    results="$results/smoke"
    only=(--only academic_002 finance_001 legal_007 technical_009)
    subset=(--subset)
    project_suffix=-smoke
fi
if (($#)); then
    printf 'Usage: bash benchmarks/docling_hybrid.sh [--smoke]\n' >&2
    exit 2
fi

mkdir -p "$results"
mkdir -p "$PWD/artifacts/bizdocbench-parser-comparison"
exec 9>"$PWD/artifacts/bizdocbench-parser-comparison/.lock"
flock -n 9 || { printf 'Another ingestion benchmark is running.\n' >&2; exit 75; }
compose=()
runner=
cleanup() {
    if [[ -n $runner ]]; then
        docker stop -t 3 "$runner" >/dev/null 2>&1 || true
    fi
    if ((${#compose[@]})); then
        "${compose[@]}" stop -t 5 >>"$results/compose.log" 2>&1
    fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

available_kib() {
    awk '/^MemAvailable:/ {print $2}' /proc/meminfo
}

guarded_run() {
    local phase=$1
    shift
    runner="$project-$phase"
    "${compose[@]}" run --no-deps --rm -T --name "$runner" --user "$(id -u):$(id -g)" \
        -v "$PWD/artifacts:/datasets:ro" -v "$results:/results" -v "$PWD/benchmarks:/app/benchmarks:ro" \
        worker "$@" >>"$results/$phase.log" 2>&1 &
    local pid=$! available worker_state api_state
    while kill -0 "$pid" 2>/dev/null; do
        available=$(available_kib)
        api_state=$(docker inspect --format '{{.State.Running}}/{{.State.OOMKilled}}' "$api")
        worker_state=stopped
        if [[ $phase == ingestion ]]; then
            worker_state=$(docker inspect --format '{{.State.Running}}/{{.State.OOMKilled}}' "$worker")
        fi
        printf '%s %s %d %s %s\n' "$(date -Iseconds)" "$phase" "$available" "$worker_state" "$api_state" \
            >>"$results/ram.log"
        if ((available < 1024 * 1024)) || [[ $api_state != true/false ]] ||
            [[ $phase == ingestion && $worker_state != true/false ]]; then
            printf 'RAM/service guard stopped %s (%d MiB available, worker/API %s %s).\n' \
                "$project/$phase" "$((available / 1024))" "$worker_state" "$api_state" | tee -a "$results/ram.log" >&2
            if [[ $phase == ingestion && $worker_state == true/false && $api_state == true/false ]]; then
                record_ram || true
            fi
            exit 75
        fi
        sleep 2
    done
    wait "$pid"
    runner=
}

record_ram() {
    local peak service container
    local -a counters=()
    for service in worker api qdrant; do
        container=$("${compose[@]}" ps -q "$service") || return 1
        peak=$(docker exec "$container" sh -ec 'if [ -r /sys/fs/cgroup/memory.peak ]; then cat /sys/fs/cgroup/memory.peak; else cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes; fi') || return 1
        counters+=("$service" "$peak")
    done
    python3 - "$results" "${counters[@]}" <<'PY'
import json
import sys
from pathlib import Path

output = Path(sys.argv[1])
samples = [line.split() for line in (output / "ram.log").read_text().splitlines()]
peaks = {service: int(value) for service, value in zip(sys.argv[2::2], sys.argv[3::2], strict=True)}
path = output / "RAM.json"
if path.is_file():
    previous = json.loads(path.read_text())["peak_bytes_through_ingestion"]
    peaks = {service: max(value, previous.get(service, 0)) for service, value in peaks.items()}
report = {
    "peak_bytes_through_ingestion": peaks,
    "peak_scope": "container_peaks_observed_at_ingestion_stop_or_completion",
    "min_host_mem_available_bytes": min(
        int(row[2]) * 1024 for row in samples if len(row) == 5 and row[1] == "ingestion" and row[2].isdigit()
    ),
}
temporary = path.with_suffix(".tmp")
temporary.write_text(json.dumps(report, indent=2) + "\n")
temporary.replace(path)
PY
}

if ! docker image inspect "$RAGENT_IMAGE" >/dev/null 2>&1; then
    docker compose build api
fi
if [[ -f $results/QA.json && -f $results/RAM.json && -f $results/BAO-CAO.json ]]; then
    printf 'Benchmark already saved to %s\n' "$results"
    exit 0
fi
if (($(available_kib) < 5 * 1024 * 1024)); then
    printf 'RAM guard requires 5 GiB available before startup.\n' >&2
    exit 75
fi
export INDEX_NAME="ragent_bizdocbench_docling_hybrid_ready46_v1${project_suffix//-/_}"
project="ragent-docling-hybrid-ready46$project_suffix"
compose=(docker compose -p "$project" -f docker-compose.yml -f benchmarks/ingestion.resources.yml
    -f benchmarks/docling-hybrid.compose.yml --profile observe)
printf 'Starting Docling HybridChunker in %s with %s CPU threads and a 1 GiB host RAM reserve\n' "$project" "$MODEL_CPU_THREADS"
if [[ ! -f $results/RAM.json || ! -f $results/BAO-CAO.json ]]; then
    export ENABLE_RERANKER=false RERANKER_MODEL=
    "${compose[@]}" up -d --no-build --wait --wait-timeout 180 web worker jaeger >>"$results/compose.log" 2>&1
    worker=$("${compose[@]}" ps -q worker)
    api=$("${compose[@]}" ps -q api)
    guarded_run ingestion python -m benchmarks.ingestion --data /datasets --out /results \
        --collection "$INDEX_NAME" --concurrency 1 --ready-only "${only[@]}"
    record_ram
fi
"${compose[@]}" stop -t 5 worker >>"$results/compose.log" 2>&1
export ENABLE_RERANKER=true RERANKER_MODEL=/models/bge-reranker-v2-m3-int8-ov
"${compose[@]}" up -d --no-build --wait --wait-timeout 180 web jaeger >>"$results/compose.log" 2>&1
api=$("${compose[@]}" ps -q api)
guarded_run evaluation python -m benchmarks.docling_retrieval --data /datasets --out /results "${subset[@]}"
printf 'Benchmark saved to %s\n' "$results"
