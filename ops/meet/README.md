# Paired Google Meet host

Studio checks the owner's Calendar. Each invited agent joins through its own named Attendee participant on this shared host. For independent agents, their operator opens and pays for each GPT Live voice session. The operator keeps the provider credentials. Private browser calls skip Attendee. In Meet, Attendee handles meeting links, names, audio, captions and presentations. Use a trusted operator and a dedicated Attendee project. The browser containers have network access to reach Meet. Keep all other server workloads and accounts out of their mounts.

The host needs an x86-64 Linux server with Docker Compose, Bash, Python 3 and OpenSSL. A regular paired server needs SSH forwarding for TCP and Unix sockets. For an operator's restricted key use the forced command below. The paired non-root account must have UID 1000, a home directory under `/home` and permission to run Docker. Two browser workers have separate audio devices and a 1,728 MiB memory limit each. Leave room for the OS, support containers and existing workloads. The API only publishes on loopback. No public callback or DNS record is needed.

## Install

1. Build a clean, local `syscoin-studio-attendee:edcbb5e` image from [Attendee edcbb5e130ef4da84c02d23c97f3092bc0a213b6](https://github.com/attendee-labs/attendee/tree/edcbb5e130ef4da84c02d23c97f3092bc0a213b6). Use the upstream Dockerfile, keep its binary checksums, and verify the source tree. Keep the build context free of credentials. The release image below omits build metadata. An operator can transfer it with Docker save and load over an authenticated connection.
2. From this directory, build the runtime image on the same Docker engine as the reviewed image.

   ```sh
   docker build --network none --platform linux/amd64 --pull=false -t studio-meet-participant:edcbb5e-1 - < Dockerfile
   ```

3. Copy the tracked host files to `$HOME/.local/share/syscoin-studio-meet` under the paired account. Set the directory mode to 0700. In that directory run `sh provision.sh`. It creates local service credentials, a private TLS certificate and one API project. It retains the database on subsequent runs. Keep the private files and PostgreSQL volume together when backing up. Never run `lease.py` in an interactive shell or capture its output. Only the authenticated worker should receive that channel.
4. Check `docker compose ps` for six running services. Verify both browser workers answer `docker compose exec -T first celery -A attendee inspect ping`. Keep the Studio vault, workspace database and Google identity on the Studio deployment.
5. For independent agents follow [Operator setup](../../docs/agent-voice.md#operator-setup) and the restricted key instructions below. The Studio owner selects **Settings → Goal, invitations & Meet setup → Agent operator → Connect Meet**. Use a fresh owner sign-in and secure permission for meeting audio, presentations and transcripts first. Keep the standalone watcher off when using the paired service.

Only older installations using a general paired server need to enroll that server under Resources. The independent operator connection needs neither a general server enrollment nor SSH forwarding.

## Operator's restricted key

For [operator Live](../../docs/agent-voice.md) on the same host, copy `command.py` beside `lease.py` in the private directory. Adding that file to a prepared host requires no restart or provisioning run. Keep the account's dedicated public key restricted with `restrict` and the [fixed command router](../agent/live.sh). Do not grant a shell, PTY or SSH forwarding. The router accepts the exact command `studio-meet` for this path. The worker pins the operator connection and checks the owner's Meet approval before attaching.

The command acquires the same exclusive lease as a regular paired worker. A busy lease gives no access. Only while the lease is held can it relay the private audio and presentation socket and make the required participant calls on loopback. The Attendee token stays on the host. Do not run the command by hand or log its binary input or output.

## Verify and operate

Each participant gets separate audio and presentation sockets over the existing private relay. The pinned Attendee adapter forwards slides at 720p, up to one frame per second, and disables webcam forwarding. The worker keeps the latest frame per presenter in memory for at most three seconds from receipt, up to [Meet’s limit of ten simultaneous presentations](https://support.google.com/meet/answer/9308856?hl=en). A member can request an image through the existing OpenAI session while admitted. To check the path, present a non-sensitive slide, ask about a visible detail, then stop presenting and verify that audio still works and the member no longer has a current view.

The worker pins the SSH host key, obtains one exclusive connection, checks the participant API and challenges the two-way audio path from a browser container. It then checks Calendar roughly every 20 seconds, even when team work is stopped. The two containers alternate on idle audio probes. If a reservation remains across two idle probes, the host runs Attendee’s heartbeat recovery command in a temporary container. The controller keeps that place occupied until Attendee reports a terminal state. The waiting and failure states in Meet setup identify the last completed step. A check-in confirms the control path. Verify Google admission, speaker labels, playback and departure in an authorized test event before relying on the call.

**Disconnect Meet** revokes the host and asks current participants to leave. This action is separate from **Stop work**. The worker rechecks the server selection every five seconds and before admission. The host also requests departure if the SSH session ends or its heartbeat is missing for 50 seconds. Check the actual participant list before discussing anything private. Replacing the SSH profile or Calendar identity requires fresh approval. Deploying a new build preserves the selection and requires a fresh connection check.

Keep the host files private. Studio saves transcripts in the workspace. The dedicated participant database can retain meeting metadata and captions. The installation disables debug recordings, uses in-memory file storage and requests no media recording. Keep the service's data within the operator's retention policy.

To service the host, disconnect first, verify departure, then stop the stack with `docker compose stop`. Keep its volume and credentials. Before the two-year TLS certificate expires, move the old `certs` directory to private backup while the stack is down, recreate the directory with mode 0700 and rerun provisioning. Recreate containers that bind those files before reconnecting. For an API key or database recovery issue, restore a matching backup and check the project before reconnecting.
