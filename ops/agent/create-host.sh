#!/bin/sh
# First install only. Keep the operator's state and credentials out of the checkout.
set -eu
umask 077
test "$#" -eq 2 || { echo "Usage: sh create-host.sh SLOT 'Display name'" >&2; exit 2; }
slot=$1
case "$slot" in ''|[!a-zA-Z0-9]*|*[!a-zA-Z0-9:_.-]*) echo "Choose a slot ID." >&2; exit 2;; esac
test "${#slot}" -le 100 && test -n "$2" || exit 2
location=$(cd "$(dirname "$0")" && pwd -P)
dest=${AGENT_HOME:-"$HOME/.local/share/studio-operator"}
case "$dest" in /*) ;; *) echo "Choose an absolute operator directory." >&2; exit 2;; esac
test ! -e "$dest" || { echo "Operator directory exists. Resume the existing host there." >&2; exit 1; }
docker compose version >/dev/null
id=$(openssl rand -hex 8)
image=${AGENT_IMAGE:-}
if test -z "$image"; then
    image=studio-agent:local-$id
    docker build -t "$image" -f "$location/Dockerfile" "$location/../.."
fi
# Resolve the chosen local image before provisioning storage. No pull on first start.
case "$image" in ''|*[!a-zA-Z0-9._/:@-]*|-*) exit 2;; esac
docker image inspect "$image" >/dev/null
mkdir -p "$(dirname "$dest")"
mkdir -m 700 "$dest"
cp "$location/compose.yaml" "$dest"
cd "$dest"
mkdir operator data
openssl rand -base64 32 >operator/agent.key
# Bind mounts preserve ownership. Never run the worker itself as root.
uid=$(id -u)
user=$uid:$(id -g)
if test "$uid" = 0; then
    user=65534:65534
    chown "$user" operator operator/agent.key data
fi
: >worker.env
cat >.env <<CONFIG
COMPOSE_PROJECT_NAME=studio-agent-$id
AGENT_IMAGE=$image
AGENT_USER=$user
AGENT_COMMAND=serve --decide $slot
AGENT_POLL_SECONDS=60
CONFIG
# Use only this installation's Compose settings, even on a shared operator host.
unset COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES COMPOSE_DISABLE_ENV_FILE
unset AGENT_IMAGE AGENT_COMMAND AGENT_USER AGENT_POLL_SECONDS AGENT_REALTIME
docker compose run -T --no-deps --rm worker agent --cloud "$slot" init -- "$2" >/dev/null
docker compose up -d --wait worker
printf 'Operator host ready in %s\nBack up data/ and keep operator/agent.key separately.\n' "$dest"
