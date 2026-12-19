#!/bin/sh
# Install next to the operator compose.yaml as a forced command on a
# dedicated SSH key with the "restrict" option. Never run a caller's text.
set -eu
umask 077
case "${SSH_ORIGINAL_COMMAND:-}" in
    studio-live)
        cd "$(dirname "$0")"
        exec /usr/bin/docker compose exec -T worker python -B -m studio.agent_live_command
        ;;
    studio-meet)
        exec /usr/bin/python3 -ISB "$HOME/.local/share/syscoin-studio-meet/command.py"
        ;;
    *) exit 1 ;;
esac
