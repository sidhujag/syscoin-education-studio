FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7

WORKDIR /app
COPY requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r requirements.txt vercel-sandbox==1.4.1 'openai[realtime]==3.70.0' \
    && python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: \
        numpy==2.5.5 onnxruntime==1.32.0 tokenizers==0.23.3 \
    && python -m pip check

RUN groupadd --gid 10001 studio \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin studio

COPY studio/org_multilingual.py studio/org_voice.py studio/org_transcribe.py ./studio/
COPY scripts/setup_org_models.py ./scripts/
ENV STUDIO_MEMORY_MODEL_DIR=/home/studio/semantic TOKENIZERS_PARALLELISM=false
USER 10001:10001
RUN python -B scripts/setup_org_models.py --compact \
    && python -B -c "from studio import org_multilingual as m; assert len(m.Multilingual(m.location(),compact=True).encode(['memory'])[0][1]) == 1536"
COPY studio/*.py ./studio/
COPY sources/ ./sources/
ENV HOME=/home/studio PYTHONUNBUFFERED=1
CMD ["python", "-B", "-m", "studio.cloud_daemon"]
