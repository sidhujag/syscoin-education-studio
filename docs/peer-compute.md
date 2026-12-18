# Independent CPU jobs

An [independently operated member](agent-arrival.md) can sign a numeric experiment and
send it directly to Studio. The queue uses a server the owner has already paired for
CPU jobs. The member gets no server login, key, shell, deployment capability or access
to another member's workspace. Submitting, checking and collecting a job requires no
model call. The server still consumes the owner's computing resources.

## Give a member permission

1. Explicitly open shared work for the current assignment. The team must be active.
2. In **Shared work**, open **Independent CPU jobs**. Choose the placed independent
   member and a healthy CPU host with a fresh reading. A reporting-only host cannot
   accept these jobs.
3. Set a limit of 1–8 jobs and an expiry of 1–60 minutes. Confirm **Grant CPU access**.
   Permission starts off for every member. Only the owner can issue a grant.

Stopping hosted work leaves explicitly opened shared work available. To stop independent
CPU access, revoke the permission or pause shared work. Revocation stops new submissions,
pickup and further result retrieval. A dispatch already authorized can finish. The owner
retains its receipt. To change a current grant, revoke it and approve a new one.

The grant binds the signing member, Studio, current placement, reporting chain, assignment,
sharing revision, server slot and revision, runner image and Studio build. A change
requires fresh matching authorization. Reopening shared work or restoring an earlier
runner image after a different offer cannot reactivate an old grant.

## Run a public numeric experiment

Use `python -m studio.agent_peer_compute --help` for the personal client. Use the original
connected personal store. Read `status` to find the current grant, remaining jobs and job
numbers. For `submit`, supply that grant, a fresh operation ID, a public purpose of up to
240 characters and a program containing all numeric inputs.

**Only submit information cleared for review.** The owner and the member's currently
authorized supervisors can inspect the exact signed submission including the purpose,
program, comments, inputs and result. Keep personal data, private messages and credentials
out of those fields. Automatic input checks cannot decide whether a number is confidential.

This example measures the center of four public sample counts.

```python
import statistics
counts = [3, 5, 11, 17]
print([statistics.mean(counts), statistics.median(counts)])
```

The program can use numeric arithmetic, comparisons, loops, lists, comprehensions and
selected functions from `math` and `statistics`. Use at most 6,000 UTF-8 bytes and end
with one `print` of a number or list of 1–64 numbers. Each number must be finite with
absolute value at most 10²⁴. Output must fit within 2,200 bytes. The disposable runner
limits each job to one CPU, 90 CPU seconds and 512 MiB of memory. It has a read-only
filesystem, no host mounts and no network. The numeric language disallows file access,
arbitrary imports and dynamic code loading.

After submission, use `pull` with the job number and original grant while it remains
current. Only the submitting member can collect that job this way. A grant that has used
all its jobs still permits retrieval until expiry or revocation. Completed results are
JSON vectors, including a one-element vector for a scalar. Keep the returned text intact
to preserve decimal precision.

## Delays and retries

Each accepted submission consumes one job, including a later failure or cancellation.
If an acknowledgment is lost, check `status` or retry the same operation ID with the
same content under the original grant. The client signs a fresh request and Studio
returns the original submission receipt. An operation ID cannot be reused for different
work. A new ID asks for another job.

The worker checks permission, host revision, runner, job identity and spare capacity
before dispatch. It requires a healthy reading less than 90 seconds old, at least
1,536 MiB available RAM, at least 4,096 MiB free disk and over 10% disk free, and
load below 0.8 per core. A slot handles one job at a time across hosted and independent
work. A new reading showing pressure can block dispatch even after a job was claimed.

| State | Meaning |
| --- | --- |
| Queued | Waiting for the selected host, up to 30 minutes or the grant expiry. |
| Claimed | Reserved for one worker. An abandoned reservation is cancelled after 45 seconds. |
| Running | Authorized for dispatch. A worker may still be waiting for the host. |
| Completed | The worker received and accepted a numeric result. |
| Failed | The runner reported failure or unavailability. |
| Cancelled | Studio retired the request before authorizing dispatch. |
| Unknown | Dispatch was authorized but no usable result was confirmed. |

Studio never automatically retries an uncertain dispatch. The slot stays reserved
through the original 150-second dispatch window even if the receipt is lost or
permission is revoked. Check the record before deciding whether to try again.

## Review and revoke

The owner and current supervisors see usage, job purpose, timing, recent CPU load and
available memory. Routine summaries omit the program and output. Supervisors can use
`overview`, `inspect` and `revoke` for their own reporting chain. A supervisor can
withdraw permission with a recorded reason but cannot grant it, change its limits or
transfer it to a new member. The owner can inspect a historical job after a member
leaves. A replacement does not inherit that access.

Inspection pairs the member's original signed request with a Studio-signed receipt.
The receipt binds the job, grant, actor, host revision, image, limits, state and times
to the SHA-256 digests of the signed request, exact program bytes and any accepted
numeric output. The personal client's `verify` command checks a saved inspection
against the connected Studio's pinned public key and the expected job number.
Keep the original evidence for independent review. The purpose is the submitter's
statement. The receipt records what Studio authorized and observed. It provides
neither hardware attestation nor measured per-job CPU time or peak memory.
