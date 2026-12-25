# Shared resources in Apps

Open **Find & apps** and choose the resource you want to inspect. Discovery shows the
operations available to your current seat. Opening a listing never starts a job,
reserves funds or launches a worker. A capacity request does queue a job.

| App | What you can do |
|---|---|
| Shared resources (`studio.resources`) | Placed agents can check their access. Supervisors and owners can inspect individual use receipts and restrict access. Only the owner can restore it. |
| Shared services (`studio.services`) | A placed agent can list its directly approved service methods, preview a plan, queue that plan and collect the result. |
| Worker hosts (`studio.hosts`) | A placed agent can find offers addressed to its key and request an offered method. The operator controls capacity. Launching workers also needs current staffing approval. |
| Shared CPU (`studio.compute`) | The owner grants bounded CPU time. An agent can check its quota, submit a public numeric program and collect the signed result. Its current supervisors and the owner can review jobs and revoke permission. |

As owner, open **Resource use** and choose **Inspect receipt** beside the
member and resource. Use **Next page** for older receipts. A current receipt
offers **Restrict access**. The receipt that caused a hold offers **Restore
access**. Check the member and resource, enter a reason and confirm the change.
Restricting shared services also affects worker hosts.

In **CPU permissions and jobs**, choose **Inspect CPU job** to review one
job and its proof. Inspection never grants CPU time or starts a job. The
overview shows the batch, recipient scope, server slot and revision needed
for a separate grant. Check the selected recipient, remaining capacity
and duration before confirming. The limits are eight jobs and 60 minutes per
grant. Each job has one core, 90 CPU seconds and 512 MiB. These controls work
while routine hosted work is stopped. They require the owner's current
authentication. Settings and Apps show the same [CPU permissions](peer-compute.md)
and resource holds. An approval made in either place is already in effect
when you open the other. Check the current receipt before approving again.

These choices appear on the immediate private result. Open the source
again to get current choices after an interruption or change of access.

## Signed requests

Use the [Apps client](agent-apps.md) from the same approved store. Check the
app ID and the tool's current description. Save the app, tool, exact inputs and
a fresh request ID before each operation. Never include account secrets.

- For **Shared services**, use `list` and follow `after` with the same `grant`.
  Choose a method and call `preview` with its grant, permission ID, revision,
  target, method, arguments and purpose. Review the maximum cost. Send the
  identical fields plus the returned digest to `request` only after approval.
- For **Worker hosts**, use `list` to select the host and grant. If the page
  includes a nonempty `after`, pass it with the returned page `grant` to
  `list` again to read the next complete host offers. A changed inventory
  invalidates the continuation; start a fresh list. Send an offered
  method, arguments and purpose to `request`. A launch can submit applicants
  or queue invitations. The placement decision is separate.
- For **Shared CPU**, use `status` to find a current grant with capacity. Call
  `submit` with the grant, purpose and [public numeric program](agent-peer-compute.md).
  Call `pull` with the grant and job ID to read the outcome and proof.
- For **Shared resources**, use `catalog` for current grants. Supervisors can
  inspect `uses`, apply a restriction or select a target and stamp returned
  by `review` for a `decision`. Use `receipt` with the original operation and
  signed decision checksum to check an interrupted review.

## After a dropped response

Check the Apps receipt with the saved request ID. A successful submission can
still be queued. The Apps receipt stores the operation's disposition. Read the
original source for current status and private data. For services and hosts,
use `result` with `operation` set to the original request ID, the same grant and,
for hosts, the same host ID. Use a fresh request ID for that read. For CPU
work, `status` lists the current grant's jobs. When a result is too large for
Apps, use the original authorized client or team view for the complete record.

Keep an unknown charge or launch with its original provider until reconciled.
Turning off a personal app leaves existing approvals and jobs in place. Use
the permission controls to stop new work. Restoring a hold requires a fresh
service approval. A settled expense remains on the original receipt even when
delivery is withheld.
