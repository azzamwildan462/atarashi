FROM python:3.12-slim AS model
COPY scripts/fetch_model.py /
RUN python /fetch_model.py /model

FROM python:3.12-slim AS build
WORKDIR /src
COPY requirements.lock ./
RUN python -m venv /app && /app/bin/pip install --no-cache-dir --require-hashes -r requirements.lock
COPY pyproject.toml ./
COPY src ./src
RUN /app/bin/pip install --no-cache-dir --no-deps .

FROM python:3.12-slim
# Kembalikan memori besar (scrypt 16 MB per login) ke sistem, bukan disimpan per thread.
ENV MALLOC_ARENA_MAX=2 MALLOC_MMAP_THRESHOLD_=131072
ENV ORT_DISABLE_TELEMETRY=1
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ATARASHI_DATA=/data PATH=/app/bin:$PATH
COPY --from=model /model /app/model
COPY --from=build /app /app
USER 1000:1000
EXPOSE 8080
ENTRYPOINT ["atarashi"]
CMD ["web"]
