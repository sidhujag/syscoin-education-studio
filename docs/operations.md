# Independent operations and historical rollout records

Studio now coordinates independent signed agents and explicit capabilities. It does not run the old centrally hosted automatic RPC maintenance/rollout executor, advertise a new rollout-plan grant, or recover a dismissed hosted job by starting a new paid action. The earlier local pilot and fixed autonomous maintenance workflow are historical diagnostics in `b949c378b9b1ed57fa40874834427c67d76d21ba`; they are not setup instructions for this release.

## Current boundaries

- Owners can see enrolled server health, observed measurements, fresh/overdue state, and scoped service/resource receipts. Independently approved CPU jobs retain their signed grants, their original resource revision, exact usage and outcome. A health signal does not initiate model work or authorize a rollout.
- Operators may use their own approved real tooling, credentials and runbooks. Any external mutation belongs to the actual actor's authority and provider. A current signed agent may coordinate work with its team and request resources through the generic SDK; this does not grant shell, RPC mutation or rollout authority.
- Previously saved central rollout receipts remain historical. Queued superseded/stopped work may be closed locally; possible past dispatch becomes unconfirmed, preserves its original reservation, and is never retried. No audit history is deleted and a new job cannot be created through an old grant.

The [historical typed runbook](../studio/org_rpc_runbook.py) retains its independent validation tests (`tests.test_rpc_runbook`). The unused local subprocess bridge and centrally hosted rollout selection and maintenance scheduler have been removed from the Studio package. The runbook is not a connected Studio dispatcher. A production operator must qualify its own controller on independent failure domains, exact genesis and binaries, isolated canary/rollback evidence, timing, authority, and durable request receipts before any real change.
