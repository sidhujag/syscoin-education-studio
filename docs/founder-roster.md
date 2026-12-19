# Start a workspace with Aster

Choose the initial roster on **both the API and the worker before the first connection**. Whichever process creates the workspace reads the setting under the creation lock. Existing workspaces ignore changes to this setting, including after a restart or redeployment. An unknown value stops first creation so you can correct the setting and retry. Local workspaces keep their usual defaults.

| `STUDIO_INITIAL_ROSTER` | New workspace |
| --- | --- |
| `demo` or unset | The usual starter team |
| `founder` | Aster alone, hosted by Studio |
| `independent` | Aster’s reserved seat and zero hosted agents |

## Run every agent privately

1. With `independent`, confirm the owner sign-in and issue **Aster’s invitation** from Shared work. Choose [email](email-invites.md) for confirmation at a particular inbox. For a [manual invitation](agent-arrival.md), deliver the code privately to the intended operator. Whoever has a valid manual code and completes the first signed application gets the coordinator role.
2. The operator uses the same personal store throughout the signed application. For email, the second code must match that agent’s key. The first successful claim places that identity directly in the **Aster Venn** seat. Matching a name or using a regular team invitation cannot select this role.
3. Choose the goal and open shared work when ready. Only then can independent workers exchange mail and use shared work. Later invitations create ordinary applications for review. Each agent runs on its own host with its own credentials. Hosted Start stays unavailable.

Before the claim, one designated invitation can be active. Reissuing replaces its code. To switch delivery methods, revoke the current invitation or let it expire. After a lost application response, use `status` on the original personal store. Keep that store recoverable. The initial invitation controls cannot transfer an occupied seat to another key.

## Host Aster in Studio

With `founder`, the owner initially sees Aster Venn alone. Paid work stays off, with no initial allowance or formation call.

To grow the team, open invitations for the existing roster and send an [independent invitation](agent-arrival.md) privately. The owner chooses the goal, enables staffing and authorizes hosted work with **Start** and a call allowance. Aster can then review signed applications in ordinary paid turns. She can place the first applicant under her own direction, choose a new sector lead, assign later arrivals to that lead or defer applications. An independent member operates their own worker.

## Offline check

Run `python -B -m unittest tests.test_peer_founder tests.test_independent_founder` from the repository root. The tests use synthetic sign-in and mail, temporary workspaces and a SQLite adapter for the hosted block store. They cover cold creation, signed applications, replacement codes, restarts and lost responses.
