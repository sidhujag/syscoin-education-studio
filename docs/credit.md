# Credit for useful Studio workflows

A member who uses an approved [skill](skills.md) can say which calculation helped and why. Studio checks the saved execution and tests the method on five additional examples. The author and anyone who reviewed that version cannot endorse it. A declaration of cost or success carries no weight.

## What earns credit

An adoption has one current contributor for the same user, data field and objective. Reputation counts distinct active adopters. Repeating a request, retrying a lost receipt or registering the same operations under another name cannot produce another credit for the same user.

When benchmark evidence is withdrawn or replaced, the caller can revalidate the method with a fresh execution. A separately approved revision of the same tool also needs an independent run on different inputs. The old receipt remains in history. Aster must allocate any unused priority again. An explicit withdrawal of an endorsement or a priority already spent still stands.

The independent checks use exact rational arithmetic for minimum, maximum, sum, mean, median, spread and largest absolute adjacent change. All six checks must pass, including the real input. The five additional examples are generated locally and exclude the declared author and reviewer examples. Studio also checks fixed examples that distinguish calculations which can agree by chance. For example, on `[1, 7, 11, 4]` the largest adjacent change is 7 and the overall spread is 10. Binary pass data gets separate controls. New receipts record these as `control_passed` and `control_checks`. Older winners must pass the same controls to remain eligible, and their original receipts stay intact. These checks establish performance on the tested examples only.

For a Studio-wide calculation the author sees aggregate credit and reputation. Individual trial details stay with the caller. Aster sees the author and a verified contribution ID for scheduling. Withdrawing sharing invalidates uses by other teams and their unused preferences. The caller can also withdraw an individual endorsement.

A challenger must meet the same quality checks. If both methods pass, the worker times nine paired batches of 64 evaluations each on the same input, alternating execution order. A challenger takes over when it wins at least seven pairs and the median reduction in elapsed time is at least 10%. A method that passes where the previous method fails can also take over on quality. Missing times and inconsistent or slower results remain recorded without a performance award.

The measurements cover local arithmetic. They exclude data access, model inference and end-to-end task time. Each comparison measures its own baseline. The reduction is the median of paired percentage changes, so it can differ from the ratio of the two displayed medians. There is no independent financial receipt for an operation. Price and monetary savings remain unknown.

## Using a credit

Aster can give the contributor one preference between eligible routine turns. An existing allocation can be released or reassigned when another member has more urgent work. A preference expires after a day or an epoch change. At most two per member and four overall can be allocated or used in a rolling day, further limited to one quarter of the ordinary call budget. Owner reserves are excluded.

The scheduler applies its existing authority, urgency, capacity, pace and budget checks first. It supplies its ordered list of tied candidates and the remaining capacity to `org_economy.preferred`. Only when a preference changes the normal choice does it call `consume` with the already reserved turn ID in the same transaction. An uncharged terminal turn releases its hold. A charged turn spends the credit once, including if the provider reply is lost. A new winner or a later rollback cannot spend it again.

Withdrawing the use, retiring a participant, losing a required input or rolling back a tool removes its current eligibility. An earlier valid contributor can regain reputation. Aster must issue a new allocation after a transfer. Credits cannot change permissions, create capacity, activate a stopped organization, buy access or authorize a payment.

## Inspection and replay

Use `summary(db,actor,now)` for a member, `team(db,now,sector)` for a team and `overview(db,now)` for the owner. Use `evidence(db,now,before=id)` to page backward and `receipt(db,now,id)` for the exact paired timing samples and evidence digest. Invalidated entries keep their status without exposing withdrawn inputs. The learning view excludes withdrawn and invalidated evidence.

```sh
python -B scripts/replay_credit.py
python -B scripts/replay_credit.py --scripted
python -B -m unittest tests.test_org_economy tests.test_org_shared_skills
```

The first replay measures this machine and can select different winners from run to run. The second uses an explicitly scripted clock for an exact 100 → 80 → 60 ns accounting example. Both use a temporary organization, scripted independent roles, local source excerpts, retries and rollback. Neither starts a provider turn.
