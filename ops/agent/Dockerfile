FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7
WORKDIR /app
COPY LICENSE pyproject.toml ./
ARG AVATAR=0
RUN python -c 'import os, tomllib; p=tomllib.load(open("pyproject.toml","rb"))["project"]["optional-dependencies"]; print(*p["cloud"],*p["tools"],*p["bridge"],*p["managed"],*p["images"],*(p["avatar"] if os.environ["AVATAR"] == "1" else []),sep="\n")' > /tmp/agent-requirements.txt \
    && python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r /tmp/agent-requirements.txt \
    && python -m pip check
COPY studio/*.py studio/py.typed ./studio/
COPY ops/agent/worker_host.py ./
ENV HOME=/tmp PYTHONUNBUFFERED=1
USER 65534:65534
ENTRYPOINT ["python","-B","/app/worker_host.py"]
