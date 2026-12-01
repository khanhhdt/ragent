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
COPY ragent ./ragent
COPY evaluation ./evaluation
RUN uv export --locked --no-dev --no-hashes --no-emit-project --format requirements-txt -o /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && pip install --no-cache-dir --no-deps . \
    && if [ "$INSTALL_MODELS" = 1 ]; then \
         pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
         && pip install --no-cache-dir '.[models]'; \
       fi
RUN if [ "$INSTALL_OPENVINO" = 1 ]; then \
      pip install --no-cache-dir openvino==2026.5.0; \
    fi
COPY alembic.ini ./
COPY migrations ./migrations
USER app
EXPOSE 8000
CMD ["uvicorn", "ragent.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
