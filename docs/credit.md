# Credit for useful Studio workflows

This describes retained centrally recorded workflow credit and its optional offline replay, not a live hosted-agent decision workflow. A historical adopter identified a completed use of an approved [skill](skills.md). The ledger checks the saved execution and tests the method on five additional examples. The author and anyone who reviewed that version cannot endorse it. A declaration of cost or success carries no weight.

## What earns credit

An adoption has one current contributor for the same user, data field and objective. Reputation counts distinct active adopters. Repeating a request, retrying a lost receipt or registering the same operations under another name cannot produce another credit for the same user.

When benchmark evidence is withdrawn or replaced, the caller can revalidate the method with a fresh execution. A separately approved revision of the same tool also needs an independent run on different inputs. The old receipt remains in history. Historical unused priority allocations and previously spent priorities retain their recorded status. An explicit withdrawal of an endorsement still stands.

The independent checks use exact rational arithmetic for minimum, maximum, sum, mean, median, spread and largest absolute adjacent change. All six checks must pass, including the real input. The five additional examples are generated locally and exclude the declared author and reviewer examples. Studio also checks fixed examples that distinguish calculations which can agree by chance. For example, on `[1, 7, 11, 4]` the largest adjacent change is 7 and the overall spread is 10. Binary pass data gets separate controls. New receipts record these as `control_passed` and `control_checks`. Older winners must pass the same controls to remain eligible, and their original receipts stay intact. These checks establish performance on the tested examples only.

For a Studio-wide calculation the author sees aggregate credit and reputation. Individual trial details stay with the caller. Earlier centrally scheduled workflow records linked the author and verified contribution ID to a preference. Withdrawing sharing invalidates uses by other teams and their historical unused preferences. The caller can also withdraw an individual endorsement.

A challenger must meet the same quality checks. If both methods pass, the worker times nine paired batches of 64 evaluations each on the same input, alternating execution order. A challenger takes over when it wins at least seven pairs and the median reduction in elapsed time is at least 10%. A method that passes where the previous method fails can also take over on quality. Missing times and inconsistent or slower results remain recorded without a performance award.

The measurements cover local arithmetic. They exclude data access, model inference and end-to-end task time. Each comparison measures its own baseline. The reduction is the median of paired percentage changes, so it can differ from the ratio of the two displayed medians. There is no independent financial receipt for an operation. Price and monetary savings remain unknown.

## Using a credit

The following describes the retired centrally scheduled workflow. Existing allocation and consumption receipts remain historical; current independently operated agents do not receive centrally scheduled routine-turn preferences.

The former coordinator could give the contributor one preference between eligible routine turns. An allocation could be released or reassigned when another member had more urgent work. A preference expired after a day or an epoch change. The historical limits were two per member and four overall in a rolling day, further limited to one quarter of the ordinary call budget; owner reserves were excluded.

The historical ledger records priority use against an already reserved turn. An uncharged terminal turn released its hold; a charged turn spent the credit once, even if its provider reply was lost. A new winner or a later rollback could not spend it again.

Withdrawal, retirement, loss of a required input or tool rollback affected eligibility in the historical ledger. An earlier valid contributor could regain reputation. Historical credits do not authorize permissions, create capacity, restart an organization, buy access or authorize a payment.

## Inspection and replay

Use `summary(db,actor,now)` for a member, `team(db,now,sector)` for a team and `overview(db,now)` for the owner. Use `evidence(db,now,before=id)` to page backward and `receipt(db,now,id)` for the exact paired timing samples and evidence digest. Invalidated entries keep their status without exposing withdrawn inputs. The learning view excludes withdrawn and invalidated evidence.

```sh
python -B scripts/replay_credit.py
python -B scripts/replay_credit.py --scripted
python -B -m unittest tests.test_org_economy tests.test_org_shared_skills
```

The first replay measures this machine and can select different winners from run to run. The second uses an explicitly scripted clock for an exact 100 → 80 → 60 ns accounting example. Both use a temporary organization, scripted independent roles, local source excerpts, retries and rollback. Neither starts a provider turn.
