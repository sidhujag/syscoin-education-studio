# PostgreSQL 19 with pgvector 1.0.0

Shared Studio uses native PostgreSQL. Select the official pgvector image by
immutable multi-platform digest, not a floating tag:

```text
pgvector/pgvector:1.0.0-pg19@sha256:982950097fbc56a7e66f3e2a064d767c7421bd58cf879d9ea1e4be403e2bb837
```

Published platform manifests:

| Platform | Manifest SHA-256 |
| --- | --- |
| linux/amd64 | `c71e395d8274c161cbf7007138594676f3821bcab233632d51183cc996e63c40` |
| linux/arm64 | `7bf7f2ab25798b54990a32f6cce30b1327cad7b7eade4bc7354bbcbab19999cd` |

The [upstream v1.0.0 Dockerfile](https://github.com/pgvector/pgvector/blob/v1.0.0/Dockerfile)
builds against PostgreSQL 19 headers on Debian Trixie. The published image
metadata identifies PostgreSQL 19.0 and pgvector 1.0.0; this is a candidate
pin, not a record of Studio runtime qualification.

## Fresh shared database

Use a fresh PostgreSQL 19 data volume with the image's standard entrypoint
and versioned PGDATA; mount persistent storage under `/var/lib/postgresql`.
Keep the database private, and use the deployment's administrator credential
and restricted `studio_app` login. Never initialize over existing data.
The application role needs USAGE and CREATE in its ordinary workspace schema
for fresh table and index creation, not in the administrator-owned extension
schema. Use a direct or session-affine connection for shared Studio; realtime
listeners and the daemon advisory lock require stable database sessions. The
independent agent and Meet databases have their own deployment settings.

After creating the Studio database and its application role, run the companion
`enable.sql` using the trusted database administrator:

```sh
docker exec -i -u postgres "$container" psql -X -v ON_ERROR_STOP=1 \
    -U postgres -d "$db" -f - < enable.sql
```

This example assumes the existing administrative local socket is authorized;
otherwise use the deployment's trusted administrator connection. The SQL
requires an administrator-owned extension namespace, exact version, and no
writer CREATE access. It preserves public permissions and the search path.
It is safe to repeat on the same correctly configured database.

Verify the engine and extension as administrator:

```sql
SHOW server_version_num;
SELECT extversion, extnamespace::regnamespace, extowner::regrole
FROM pg_extension WHERE extname = 'vector';
-- Expected major 19; 1.0.0 | studio_extensions | postgres

SELECT has_schema_privilege('studio_app', 'studio_extensions', 'USAGE'),
       has_schema_privilege('studio_app', 'studio_extensions', 'CREATE');
-- true | false
```

Using the normal Studio role, verify exact vector operations:

```sql
SELECT '[1,0]'::studio_extensions.vector
       OPERATOR(studio_extensions.<#>) '[0.5,0.5]'::studio_extensions.vector;
-- -0.5
SELECT encode(studio_extensions.vector_send('[1,0]'::studio_extensions.vector), 'hex');
-- 000200003f80000000000000
```

Studio's native vector workspace uses `studio_extensions.vector(384)` and
exact inner-product ranking, not approximate indexes. Enable it with
`STUDIO_PGVECTOR=1` only after qualification.

## Optional offline transfer

On an authorized connected machine, pull the exact platform manifest from the
table above, verify its platform and image ID, and save that image under an
explicit local tag. For example, for Linux AMD64:

```sh
set -eu
platform=linux/amd64
upstream=pgvector/pgvector@sha256:c71e395d8274c161cbf7007138594676f3821bcab233632d51183cc996e63c40
tag=local/studio-vector:pg19-pgv1.0.0-amd64
file=studio-vector-pg19-pgv1.0.0-amd64.tar
test ! -e "$file" && test ! -e "$file.sha256"
docker pull --platform "$platform" "$upstream"
docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}} {{.RepoDigests}}' "$upstream"
docker image tag "$upstream" "$tag"
docker image save --platform "$platform" --output "$file" "$tag"
sha256sum "$file" > "$file.sha256"
```

For ARM64, use its manifest, platform and distinct local tag. Record the
actual inspected platform, image ID, manifest and generated archive checksum
through a trusted release channel. Transfer the archive and checksum to the
approved private destination. Use the recorded checksum to verify the archive
before loading, then confirm the loaded platform and image ID match the
release record. The offline Compose configuration should use the verified
local tag with `pull_policy: never`. Loading does not change any database.
No archive checksum is asserted until an archive has actually been generated.

## Qualification and operation

On a disposable loopback PostgreSQL 19 database with the same image,
extension and role settings, verify fresh initialization and repeated
installation, rejection of incompatible extension version/namespace or
writable extension schema, and the normal role's exact vector operations.
Test with the actual PostgreSQL version, extension version and image manifest
recorded. For example, with the disposable connection in
`STUDIO_TEST_PG_URL`:

```sh
STUDIO_PGVECTOR=1 python -B -m unittest -v \
    tests.test_pg_vectors tests.test_pg_vector_sources \
    tests.test_pg_vector_recovery tests.test_pg_vector_repair \
    tests.test_org_semantic tests.test_org_public_semantic \
    tests.test_native_pg_knowledge
```

The extension-dependent tests must actually run. The full native suite and
the relevant signed-workload, ranking, visibility, withdrawal and cold restart
controls must qualify the same release candidate before launch. Older engine
results are separate evidence, not PostgreSQL 19 qualification.

For normal operation, keep tested database backups and rehearse restores
into an isolated PostgreSQL 19 environment. Retain the pinned database image
when rolling back compatible application code. Do not mount a different major
server image on the same data volume.
