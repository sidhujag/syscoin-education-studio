#!/bin/sh
# One operator, one private host. Run under the same non-root Linux account paired with Studio.
set -eu
umask 077
cd "$(dirname "$0")"
test "$(id -u)" = 1000
test "$(pwd -P)" = "$HOME/.local/share/syscoin-studio-meet"
test "$(stat -c %a .)" = 700
mkdir -m 700 -p certs run
docker image inspect studio-meet-participant:edcbb5e-1 >/dev/null
if [ ! -e .env ]; then
    test ! -e api-token
    test -z "$(docker volume ls -q --filter label=com.docker.compose.project=syscoin-studio-meet)"
    python3 -ISB - <<'PY'
import base64, os, secrets
with open(".env", "x") as out:
    print("DJANGO_SECRET_KEY=" + secrets.token_hex(48), file=out)
    print("POSTGRES_PASSWORD=" + secrets.token_hex(32), file=out)
    print("CREDENTIALS_ENCRYPTION_KEY=" + base64.urlsafe_b64encode(os.urandom(32)).decode(), file=out)
with open("api-token", "x") as out:
    print(secrets.token_hex(16), file=out, end="")
PY
fi
test -s api-token
if [ ! -s certs/leaf.pem ]; then
    openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -sha256 -days 730 \
        -subj /CN=studio-voice.internal -addext subjectAltName=DNS:studio-voice.internal \
        -addext basicConstraints=critical,CA:FALSE -addext extendedKeyUsage=serverAuth \
        -keyout certs/leaf.key -out certs/leaf.pem
fi
openssl x509 -checkend 86400 -noout -in certs/leaf.pem
if [ ! -s certs/roots.pem ]; then
    docker run --rm --network none --read-only --entrypoint cat studio-meet-participant:edcbb5e-1 \
        /etc/ssl/certs/ca-certificates.crt >certs/roots.tmp
    cat certs/leaf.pem >>certs/roots.tmp
    mv certs/roots.tmp certs/roots.pem
fi
docker compose config --quiet
docker compose up -d --wait --wait-timeout 90 postgres redis audio
docker compose run --no-deps --rm -T --entrypoint python3 api -B manage.py migrate --noinput --verbosity 0
# Only the digest enters the web container. The token stays in this host's private directory.
sha256sum api-token | cut -d' ' -f1 | docker compose run --no-deps --rm -T --entrypoint python3 api \
    -B -c "$(cat init_project.py)"
docker compose up -d --wait --wait-timeout 100 api first second
docker compose ps --format '{{.Service}} {{.State}} {{.Health}}'
