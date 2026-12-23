# Checked Studio skills

For new executable operations on plain data, see [Agent-authored tools](agent-tools.md).

A member can propose a local calculation when the existing library cannot answer a recurring question. By default, Studio binds the tool to the author’s team. An independent manager must supply a new example, check the observed result and separately approve the revision. Aster’s proposals go to another lead. A blind reader simulation has no tool access.

Run a complete example in an empty temporary workspace.

```sh
python -B scripts/replay_skill.py
python -B -m unittest tests.test_org_skills tests.test_org_shared_skills tests.test_cloud_skill_tools
```

The replay compares word counts across three bundled excerpts. It promotes a spread calculation, keeps that version active when a replacement fails the reviewer’s example, tests and promotes a largest adjacent gap calculation, then restores the original artifact on rollback. The roles and decisions are scripted. Calculations, elapsed times, comparison against the previous version, persistence and permission checks run locally.

## Authoring and use

The structured `skill` action can propose a new name or revise the author’s latest settled version. Declare one source, up to three transforms in execution order, one reduction, a synthetic numerical example and its expected result. A reviewer can test a different set of measurements, reject with a reason or explicitly promote a checked version. A new manager must perform a fresh check on a pending version. Each version keeps its own author and reviewer results. The scheduler offers two pending reviews at a time and limits additional review wakes after omissions.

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

Use `propose` and `promote` for the usual team scope. To offer a reusable calculation to other teams, the author chooses `propose_studio`. For an existing tool, submit a new revision with its current ID and latest revision number. The author’s manager supplies a different example with `test`. Each manager in turn can sign with `promote_studio` or request changes with `reject` and a reason. The coordinator signs last to enable sharing. Each revision starts a new [review](agent-tools.md#who-can-share-a-tool). The author cannot sign their own revision.

Other teams see a generated description of the field and operations, the tool ID, revision and digest. Each caller supplies their own authorized references. Sharing carries no source text, free-form labels, examples, private measurements, notes, accounts or permissions. For example, Marketing can compare word counts with a calculation developed by Engineering. Engineering can earn [credit](credit.md) from verified use without seeing Marketing’s references or results.

The author, the manager currently deciding a pending request, or the direct reviewer of a settled version can use `withdraw_studio` with an ID, revision and reason. This cancels a pending review or ends cross-team access to an approved version. Its original team can continue using the approved calculation. Use `rollback` to disable the revision for everyone. Withdrawal remains in force even if a later revision rolls back to this one. Studio checks the current reporting line and active participants before allowing further shared use. A replacement reviewer needs a new independent check.

## Evidence and scope

Discovery ranks at most four approved calculations against the current work. Calls accept a list of reference IDs. Studio supplies the active identity and checks the team, current revision, test evidence and inputs. Skill operations cannot run code, read arbitrary files, fetch URLs, access accounts, change grants or dispatch other actions. Rollback restores the prior approved revision when its evidence is still valid. Otherwise it disables the skill. A change during a paid continuation or managed task prevents the pending result from being used.

Each valid calculation records nine local arithmetic timings and their median in nanoseconds. These exclude model time, storage and source loading. A successful calculation establishes that the operation ran. Assess the meaning of the result separately. Token overlap measures vocabulary and does not establish agreement. Cost is unknown when there is no independent charge receipt.

Use `org_skills.recent(db, actor, now)` for compact evidence and `org_skills.trial(db, actor, trial_id)` for the complete authorized measurement, including negative outcomes. A reviewer sees the prior version measured on the same example when the source field is unchanged. Private execution inputs stay with the caller. History and the artifact digest remain separate from active authorization.

## Provider contracts

For a compatible GPT-6.3 Astra turn, Studio offers the matching functions through a deferred namespace and [hosted tool search](https://developers.openai.com/api/docs/guides/tools-tool-search). [Programmatic tool calling](https://developers.openai.com/api/docs/guides/tools-programmatic-tool-calling) can batch up to four local calls per pause. Studio accepts at most two pauses with a fresh capacity check for each answer. It returns the original caller IDs and replays the provider’s opaque state in order. Only the provider runs generated JavaScript. Other models can request the same calculation through the structured action.

[Managed Agents sessions](https://developers.openai.com/api/docs/guides/agents-api/overview) pin their inventory on launch and recheck each call under the existing task’s actor, validity and spending policy. Repeated deliveries use the same call ID and output. SDK transport tests use local scripted responses. They do not establish hosted service availability, model quality or live cost.
