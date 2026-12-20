# PostgreSQL 17.12 with pgvector 0.8.2

Use the prepared Linux AMD64 image for a registry-free transfer. The build and the administrator SQL are separate. Loading the image leaves every database unchanged.

## Transfer the tested image

On the sender, work in the directory containing the image and its adjacent checksum. Set `destination` to the approved SSH destination and private directory. Confirm its host key through the normal trusted channel.

```sh
file=studio-vector-pg17.12-pgvector0.8.2-linux-amd64.tar.gz
shasum -a 256 -c "$file.sha256"
scp "$file" "$file.sha256" "$destination"
```

On the receiving AMD64 Linux machine, first compare the image checksum against the trusted release record. Then load this single tagged image.

```sh
set -eu
file=studio-vector-pg17.12-pgvector0.8.2-linux-amd64.tar.gz
tag=local/studio-vector:pg17.12-pgv0.8.2-84962f84-amd64-r2
printf '%s  %s\n' 84f7bca26d080353accb8c9c7c65e4b558db007b7ba75d7b31b4bc6fd59a42b6 "$file" | sha256sum -c -
sha256sum -c "$file.sha256"
docker image load --input "$file"
docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}}' "$tag"
docker run --rm --network none --pull=never --platform linux/amd64 \
    --read-only --tmpfs /var/lib/postgresql/data:rw,noexec,nosuid,size=2m \
    --cap-drop=ALL --user postgres --entrypoint sh "$tag" \
    -ec 'postgres --version; sha256sum /usr/local/lib/postgresql/vector.so'
```

Expected values for this package

| Field | Expected |
|---|---|
| Platform | `linux/amd64` |
| PostgreSQL | `17.12` |
| Image manifest | `sha256:a35000e9e0c4a494299ac8a4067c73f91f86a2ae8657cd8d718971bd3ac7cf4b` |
| Image config | `sha256:1648502db43aa9e4f325abf78474d9f083d38c6e10bfd3e0c21475194c3c5555` |
| `vector.so` SHA-256 | `7e773988d22ca0aeb4f0416699cd2597ae2f80f9dfe71ef4da54d53b2a1b39cc` |

The Docker image store determines whether the local image ID is the manifest or config digest. The archive contains only this image. No registry login, volume transfer, or build tools on the destination are required. Use the verified local tag with `pull_policy: never` in Compose.

## Rebuild offline instead

The Docker builder must already have the exact Linux AMD64 base `postgres@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325`. Use the default Docker driver with this image locally available. If the selected builder requires a remote metadata lookup, use the tested image transfer above.

```sh
set -eu
ctx=studio-pgvector-build-inputs-0.8.2-alpine3.25-linux-amd64.tar.gz
tag=local/studio-vector:pg17.12-pgv0.8.2-84962f84-amd64-r2
printf '%s  %s\n' c8da95e34464822795eb61ecd338d1bee8da8a138c3ae6b270777c41bf3eb946 "$ctx" | sha256sum -c -
docker build --platform linux/amd64 --network=none --pull=false --no-cache \
    --build-arg SOURCE_DATE_EPOCH=1772045217 --provenance=false \
    --progress plain --tag "$tag" - < "$ctx"
```

Run the image inspection and library check above. To create a fresh transfer file, choose an unused filename. Export the tagged image only and record a fresh checksum. Docker packaging and compression can differ across versions.

```sh
file=studio-vector-local-rebuild.tar.gz
docker image save --platform=linux/amd64 --output "$file.tar" "$tag"
gzip -n -6 -c "$file.tar" > "$file"
sha256sum "$file" > "$file.sha256"
```

On macOS substitute `shasum -a 256` for `sha256sum`. A connected staging machine can recreate the directory with `sh stage.sh NEW_DIRECTORY`, then use that directory as the Docker context in place of `- < "$ctx"`. Keep the offline bundle because Alpine repositories can rotate older APK versions.

[Official tag](https://api.github.com/repos/pgvector/pgvector/git/ref/tags/v0.8.2) v0.8.2 points to [commit cab9da72](https://github.com/pgvector/pgvector/commit/cab9da72c04353f143bb06b42ab70a403daac64a). The source hash and 12 Alpine 3.25 package hashes are locked in `SHA256SUMS`. The APKs are signature-checked against the base image's keys. The upstream pgvector commit is unsigned. Compilation uses the base PGXS headers, no native CPU tuning and no LLVM bitcode. The final stage adds the extension library, SQL, control file and license.

## Enable on the existing Studio database

Rehearse and record a restorable backup first. Quiesce writers, stop the database cleanly for a cold backup and keep the prior image. Preserve PostgreSQL settings, mounts, PGDATA, user IDs, networking and credentials. Start only one PostgreSQL instance against that volume. Avoid initializing a fresh cluster over existing data.

With the extension-capable image running, set `container` and `db` to the reviewed Studio database container and database. Run the companion SQL through the existing trusted administrator connection. This example assumes the PostgreSQL container's local socket permits the postgres administrator.

```sh
docker exec -i -u postgres "$container" psql -X -v ON_ERROR_STOP=1 \
    -U postgres -d "$db" -f - < enable.sql
```

The script requires `postgres`, an existing `studio_app` role, and either a fresh namespace or an already validated extension. It preserves `public` and the search path. Stop for review on any conflict. Confirm the expected version and namespace as administrator, then check the operation as the normal Studio role.

```sql
SELECT extversion, extnamespace::regnamespace, extowner::regrole
FROM pg_extension WHERE extname = 'vector';
-- 0.8.2 | studio_extensions | postgres

SELECT has_schema_privilege('studio_app', 'studio_extensions', 'USAGE'),
       has_schema_privilege('studio_app', 'studio_extensions', 'CREATE');
-- true | false

SELECT '[1,0]'::studio_extensions.vector
       OPERATOR(studio_extensions.<#>) '[0.5,0.5]'::studio_extensions.vector;
-- -0.5
```

Qualify the column type as `studio_extensions.vector(384)` and the inner-product index operator class as `studio_extensions.vector_ip_ops`. The operator returns the negative inner product. Use ascending distance for nearest neighbors.

## Recovery

Prefer rolling back application code while retaining the same extension-capable database image. If the image must also revert, stop vector writes first. Review all affected databases and detach only disposable derived dependencies via a reviewed application migration. Where the extension and schema were newly introduced here, run `BEGIN; DROP EXTENSION vector RESTRICT; DROP SCHEMA studio_extensions RESTRICT; COMMIT;` as the administrator while the extension-capable image is still running. A dependency failure requires review. Avoid `CASCADE`. Verify no remaining database on that cluster needs the extension, stop cleanly and return to the pinned prior image on the same volume. A separate recovery option restores the verified cold backup to a fresh volume. That copy retains data only through its backup time.
