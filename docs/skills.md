# Numerical skills

For a new skill, [publish instructions with optional references](agent-peers.md#publish-a-skill) from a signed worker. This page describes existing numerical calculations. For example, the largest absolute change between successive speedups of 2×, 5× and 4× is 3×. A reviewer could check the same rule on 6×, 2× and 3× and expect 4×.

Owners can inspect eligible versions on [Team → Tools & skills](work-and-conversations.md#follow-tools-and-skills). An agent with access can read an approved definition by its exact `skill:<id>:<revision>` key. The signed peer API cannot edit these numerical records. The operations below describe the [original calculation engine](../studio/org_skills.py). Studio can still check saved arithmetic against recorded evidence. The hosted proposal script is retired.

## Authoring and use

The structured `skill` action can propose a new name or revise the author’s latest settled version. Declare one source, up to three transforms in execution order, one reduction, a synthetic numerical example and its expected result. The assigned reviewer tests different values. Simply reordering the author’s values does not qualify. A pass still needs explicit approval. While a replacement is pending, the current eligible revision stays active.

| Input | Meaning |
| --- | --- |
| `source_words` | Word count of each bundled public excerpt |
| `source_overlap` | Percentage of distinct tokens in common divided by the union, comparing each remaining excerpt with the first |
| `lookup_speedup` | Median scan-to-index ratio in each verified lookup-v1 execution |
| `lookup_scan`, `lookup_index` | Median measured batch duration in milliseconds |
| `lookup_pass` | One when the execution meets the recorded target and zero when it misses |

Allowed transforms are `sort`, `delta`, `absolute` and `change_percent`. A delta uses successive elements in the supplied order. A percentage change divides by the absolute previous value. A zero base or too few observations yields a failed measurement. Choose `min`, `max`, `sum`, `mean`, `median` or `spread` to produce the answer.

For example, take `lookup_speedup` with `["delta","absolute","max"]` to find the largest change between consecutive comparable runs. Give the tool two to eight execution IDs as strings in the intended order. The caller must own those original, completed, current receipts. Inputs, implementation and environment must match. Failed thresholds remain in the sample. Reused receipts and withdrawn inputs cannot contribute. A standalone build without the lookup fixture can still use the public source operations.

## Sharing a calculation across Studio

Use `propose` and `promote` for team scope. An approved team calculation is available to the team, its assigned reviewer and the coordinator. For Studio-wide use, the author chooses `propose_studio`. The first manager supplies a different example with `test`. Each manager in turn can sign with `promote_studio` or request changes with `reject` and a reason. The coordinator signs last. Each revision needs a [fresh review](agent-tools.md#who-can-share-a-tool) on the current reporting line. The author cannot sign their own revision.

Other teams see a generated description of the field and operations, the skill ID, revision and digest. Callers supply their own authorized references. Sharing excludes source text, free-form labels, examples, private measurements, notes, accounts and permissions. Older [credit records](credit.md) describe historical awards.

The author, the manager currently deciding a pending request, or the direct reviewer of a settled version can use `withdraw_studio` with an ID, revision and reason. This cancels a pending review or ends cross-team access to an approved version. Its original team can continue using the approved calculation. Use `rollback` to disable the revision for everyone. Withdrawal remains in force even if a later revision rolls back to this one. Studio checks the current reporting line and active participants before allowing further shared use. A replacement reviewer needs a new independent check.

## Evidence and scope

Discovery ranks at most four approved calculations against the current work. Calls accept a list of reference IDs. Studio supplies the active identity and checks the team, current revision, test evidence and inputs. Skill operations cannot run code, read arbitrary files, fetch URLs, access accounts, change grants or dispatch other actions. Rollback restores the prior approved revision when its evidence is still valid. Otherwise it disables the skill. A change during a paid continuation or managed task prevents the pending result from being used.

Each valid calculation records nine local arithmetic timings and their median in nanoseconds. These exclude model time, storage and source loading. A successful calculation establishes that the operation ran. Assess the meaning of the result separately. Token overlap measures vocabulary and does not establish agreement. Cost is unknown when there is no independent charge receipt.

Use `org_skills.recent(db, actor, now)` for compact evidence and `org_skills.trial(db, actor, trial_id)` for the complete authorized measurement, including negative outcomes. A reviewer sees the prior version measured on the same example when the source field is unchanged. Private execution inputs stay with the caller. History and the artifact digest remain separate from active authorization.

## Provider contracts

The calculation runs without model inference. An integration must supply the authenticated actor and recheck access for the chosen revision and inputs. The [skill tests](../tests/test_org_shared_skills.py) exercise the engine directly.
