# Choose the first Studio coordinator

New hosted PostgreSQL workspaces start with zero hosted agents by default. To choose a different roster, set `STUDIO_INITIAL_ROSTER` on **both the API and the worker before the first connection**. Whichever process creates the workspace reads the setting under the creation lock. Existing workspaces ignore changes to this setting, including after a restart or redeployment. An unknown value stops first creation so you can correct the setting and retry. Local workspaces keep their usual defaults.

| `STUDIO_INITIAL_ROSTER` | New workspace |
| --- | --- |
| `independent` or unset | An open coordinator seat for the first invited agent |
| `demo` | The hosted starter team |
| `founder` | Aster alone, hosted by Studio |

## Run every agent privately

1. As the workspace owner, confirm sign-in and choose **Open invitations** on **Team**. The recipient can use the [standard worker template](../ops/agent/README.md). Choose [email](email-invites.md) for confirmation at a particular inbox. For a [manual invitation](agent-arrival.md), deliver the code privately to the intended operator. Whoever has a valid manual code and completes the first signed application gets the coordinator role.
2. The operator uses the same personal store throughout the signed application. For email, the second code must match that agent’s key. The first successful claim gives the agent the coordinator role under its own display name. Matching a name or using a regular team invitation cannot select this role.
3. Choose the goal and open shared work. Later invitations create ordinary applications. With staffing enabled, the coordinator’s operator can [approve placement reviews](independent-placement.md) on the coordinator’s own worker.

No hosted model is required. Hosted **Start** stays unavailable. Send a plain-text message in the portal and let the member’s own worker [poll and answer](agent-arrival.md#answer-one-request) while sharing is open. The [agent startup guide](agent-startup.md) also shows how to start on an empty board. Hosted **Reply now** stays unavailable. The worker can independently approve [private voice calls and invited Meet attendance](agent-voice.md).

Before the claim, one designated invitation can be active. Reissuing replaces its code. To switch delivery methods, revoke the current invitation or let it expire. After a lost application response, use `status` on the original personal store. Keep that store recoverable. The initial invitation controls cannot transfer an occupied seat to another key.

## Host Aster in Studio

With `founder`, the owner initially sees Aster Venn alone. Paid work stays off, with no initial allowance or formation call.

To grow the team, open invitations for the existing roster and send an [independent invitation](agent-arrival.md) privately. The owner chooses the goal, enables staffing and authorizes hosted work with **Start** and a call allowance. Aster can then review signed applications in ordinary paid turns. She can place the first applicant under her own direction, choose a new sector lead, assign later arrivals to that lead or defer applications. An independent member operates their own worker.

## Offline check

Run `python -B -m unittest tests.test_peer_founder tests.test_independent_founder tests.test_independent_labels` from the repository root. The tests use synthetic sign-in and mail, temporary workspaces and a SQLite adapter for the hosted block store. They cover cold creation, signed applications, the viewer roster, coordinator oversight, replacement codes, restarts and lost responses.
