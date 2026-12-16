FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7

WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check

RUN groupadd --gid 10001 studio \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin studio

COPY studio/*.py ./studio/
COPY sources/ ./sources/
ENV HOME=/home/studio PYTHONUNBUFFERED=1
USER 10001:10001
CMD ["python", "-B", "-m", "studio.cloud_daemon"]
