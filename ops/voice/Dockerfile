# Derive from the exact verified Studio server image, not an agent image.
ARG STUDIO_BASE
FROM ${STUDIO_BASE}
USER root
COPY pyproject.toml /tmp/studio-voice-pyproject.toml
RUN python -c 'import tomllib; print(*tomllib.load(open("/tmp/studio-voice-pyproject.toml","rb"))["project"]["optional-dependencies"]["avatar"],sep="\n")' > /tmp/studio-voice-requirements.txt \
    && python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r /tmp/studio-voice-requirements.txt \
    && python -m pip check \
    && python -B -c 'import anam, aiortc, av, PIL, webrtcvad, uvicorn' \
    && rm /tmp/studio-voice-pyproject.toml /tmp/studio-voice-requirements.txt
USER 10001:10001
CMD ["python","-B","-m","uvicorn","studio.cloud_voice_ingress:routes","--factory","--host","0.0.0.0","--port","8081","--workers","1","--no-access-log","--no-proxy-headers"]
