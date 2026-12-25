FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7

WORKDIR /app
COPY LICENSE requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r requirements.txt vercel-sandbox==1.4.1 'openai[realtime]==3.72.0' \
    && python -m pip check

RUN groupadd --gid 10001 studio \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin studio

COPY studio/org_multilingual.py ./studio/
COPY scripts/setup_org_models.py ./scripts/
ENV STUDIO_MEMORY_MODEL_DIR=/home/studio/semantic TOKENIZERS_PARALLELISM=false
USER 10001:10001
RUN python -B scripts/setup_org_models.py \
    && python -B -c "from studio import org_multilingual as m; assert len(m.Multilingual(m.location()).encode(['memory'])[0][1]) == 1536"
COPY studio/*.py ./studio/
COPY sources/ ./sources/
# Keep large, short-lived SQLite snapshots on separate mappings so glibc
# can return them when a worker goes idle. Keep smaller allocations pooled.
ENV HOME=/home/studio PYTHONUNBUFFERED=1 MALLOC_MMAP_THRESHOLD_=2097152
CMD ["python", "-B", "-m", "studio.cloud_daemon"]
