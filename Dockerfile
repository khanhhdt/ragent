FROM ghcr.io/astral-sh/uv:0.11.15 AS uv

FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
ARG INSTALL_MODELS=0
ARG INSTALL_OPENVINO=0

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-vie \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app \
    && install -d -o app -g app /home/app/model-cache \
    && install -o app -g app /dev/null /home/app/model-cache/.initialized
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
ENV PATH="/app/.venv/bin:$PATH"
RUN if [ "$INSTALL_MODELS" = 1 ]; then set -- --extra models; else set --; fi \
    && uv sync --locked --no-cache --no-dev --no-install-project "$@"
RUN if [ "$INSTALL_OPENVINO" = 1 ]; then \
      uv pip install --no-cache openvino==2026.5.0; \
    fi
ENV DOCLING_ARTIFACTS_PATH=/opt/docling-models DOCLING_DEBUG_PROFILE_PIPELINE_TIMINGS=true
ARG INSTALL_TABLEFORMER_ACCURATE=0
RUN HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_XET=1 python - <<'PY'
import os
from pathlib import Path

from huggingface_hub import snapshot_download

root = Path(os.environ["DOCLING_ARTIFACTS_PATH"])
tableformer_patterns = ["model_artifacts/tableformer/fast/*"]
if os.environ.get("INSTALL_TABLEFORMER_ACCURATE") == "1":
    tableformer_patterns.append("model_artifacts/tableformer/accurate/*")
repos = (
    ("docling-project/docling-layout-heron", "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8",
     ["config.json", "preprocessor_config.json", "model.safetensors"]),
    ("docling-project/docling-models", "v2.3.0", tableformer_patterns),
)
for repo, revision, files in repos:
    snapshot_download(repo, revision=revision, allow_patterns=files, local_dir=root / repo.replace("/", "--"))
PY
RUN HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_XET=1 python - <<'PY'
import os

from docling_core.transforms.chunker.tokenizer.huggingface import download_tokenizer

download_tokenizer("BAAI/bge-m3", os.environ["DOCLING_ARTIFACTS_PATH"], revision="5617a9f61b028005a4858fdac845db406aefb181")
PY
COPY ragent ./ragent
COPY evaluation ./evaluation
RUN uv pip install --no-deps --no-cache .
COPY alembic.ini ./
COPY migrations ./migrations
USER app
EXPOSE 8000
CMD ["uvicorn", "ragent.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
