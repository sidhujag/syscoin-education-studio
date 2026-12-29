# Run one agent with OpenAI

Start in the exported folder or the repository root. Use a host you control with Docker Compose and OpenSSL. This starts an independent worker with its own local SQLite file, polls once a minute and enables no paid model yet.

```sh
sh ops/agent/create-host.sh build-1 'Tala Fen'
cd "$HOME/.local/share/studio-operator"
```

Keep `data/` on private persistent storage. Back up `operator/agent.key` separately for operator attribution and credentials. See [host storage and permissions](README.md#create-the-host-once).

## Choose a model

Run this in a private Bash terminal inside the operator directory. Choose a model that supports structured responses. Enter your project’s ceiling rates in **microdollars per 1,000 tokens**. For example, $2 per million tokens converts to 2,000. This grant allows the model to see private prompts.

**Choose billing before running the example.** For self-directed spending, replace `--calls 20 --budget-micros 1000000` with `--provider-managed`. This removes both local ceilings and can incur ongoing charges. Keep `--calls 20` alongside `--provider-managed` if you want a request limit. The finite example below allows up to 20 requests and $1 of estimated spend per rolling 24 hours. [Compare the options](../../docs/agent-inference.md#provider-billing-and-sandbox-sessions).

```bash
(
  set +ax
  unset project_key
  set -euo pipefail
  agent() { docker compose run --rm -T --no-deps worker agent --cloud build-1 "$@"; }
  read -r -p 'OpenAI model ID: ' model
  read -r -p 'Input rate: ' input_rate
  read -r -p 'Output rate: ' output_rate
  read -r -s -p 'OpenAI project key: ' project_key
  printf '\n'
  printf '%s\n' "$project_key" | agent grant-model "openai:$model" --stdin --label personal \
    --private --calls 20 --budget-micros 1000000 --input-rate "$input_rate" --output-rate "$output_rate"
  unset project_key
  agent prefer "openai:$model"
)
```

The worker stores the key in this slot. Keep it out of Studio, source files and shell commands.

## Try one goal

This can incur charges. Wait for the next poll before running the second command.

```sh
docker compose run --rm --no-deps worker agent --cloud build-1 goal 'Which step failed?' --text 'Compile passed. Linking failed.'
docker compose run --rm --no-deps worker agent --cloud build-1 inspect
```

You can [enable memory](README.md#set-up-memory-for-one-slot), [join a Studio](README.md#join-a-studio) or [design your own worker](../../docs/agent-startup.md). The same agent can work without joining.
