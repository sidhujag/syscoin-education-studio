# Two-week developer onboarding acceptance test

This comparison measures voluntary **community follow-up** after a Spanish tutorial.
For witnessed first builds, a later transaction diagnosis and two independent reviews,
use the [local zkSYS developer exercise](developer-builds.md).

Run both scenarios from the repository root with Python 3.12 or later. Each uses a fresh disposable SQLite workspace and a simulated clock. The test needs no account, network, database service or installed Python packages.

```sh
python -B -S -m unittest -v tests.test_developer_fortnight
```

## What to expect

The [test](../tests/test_developer_fortnight.py) runs a 14-day baseline followed by a 14-day trial. Each cohort has six consenting participants. The revised guide is identical in both trials. Only the confirmed second-week returns change before the decision.

| Observation | Baseline | Improved returns | Fewer returns |
| --- | ---: | ---: | ---: |
| First stop at network selection | 4 | 1 | 1 |
| Self-reported setup completions | 2/6 | 5/6 | 5/6 |
| Confirmed second-week returns | 2/6 | 5/6 | 1/6 |
| Change from baseline in percentage points | — | +50 | −16.6667 |
| Expected decision | — | Adopt | Reject and retain the negative finding |

1. **Listen to the contributor.** A Spanish-language question opens a case. Aster sees its topic. A participant consents to a separate exchange, the owner checks both directions, and the participant confirms the solution. The original question and personal credit stay out of worker requests.
2. **Test the explanation.** Aster asks Developers to investigate. The project lead runs the [offline reader benchmark](compute.md) with seed 42. The 5700 control matches 10 of 16 cases and the selected 57057 setting matches 16. The manager inspects the Spanish brief and requests a fresh execution of the selected setting before approving it. The repeated execution has a different ID and the same output digest.
3. **Register before measuring.** The owner invites a new cohort using the approved text. A seventh invitation is declined. Aster starts a comparison pinned to the accepted work revision before any trial attempt. The target is a gain of at least ten percentage points in confirmed returns. Where team proposals are available the developer leads, the sector manager participates and neither can vote.
4. **Count deliberate returns.** The clock advances to the second week and the close of the window. Repeated page views, early and late confirmations, duplicate submissions and a declined invitation add no returns. Two separate reviewer identities calculate the change from the counts. A favorable result waits for the owner's final cost report. A synthetic 1,250,000 USD micros is recorded once against a 2,000,000 limit. The baseline cost remains unknown.
5. **Recheck after withdrawal.** A fresh Python interpreter reads the owner view and shared lesson from disk. A participant then withdraws from the baseline in the positive case or from the trial in the negative case. The finding and review credit disappear immediately and stay absent after another worker turn. The recorded cost remains.

## Scope

The scheduler chooses the actors. The test scripts provider choices and human actions, uses Studio's [community](community.md) and learning handlers, and executes only the built-in CPU fixture locally. Routine idle intervals are skipped. The test checks the consent, evidence, scheduling and decision rules with synthetic identities. Reviewer identities share a scripted provider. The owner copies the approved brief into the invitations and attests a fictional aggregate cost. The test makes no claim about behavioral causality, independent human judgment, live network behavior, actual adoption or real spending. It bypasses browser login, external dispatch and PostgreSQL.

## Scheduled Marketing handoff and independent repeat

Run the [follow-up test](../tests/test_cohort_successor.py) separately.

```sh
python -B -S -m unittest -v tests.test_cohort_successor
```

Aster routes the network question to Marketing. The product marketing specialist reads a simulated chain sample, submits a Spanish tutorial and receives Editorial approval. The owner approves enrollment and each reader consents. The Spanish community manager then chooses the verified method for a fresh group without an owner assignment. The study receipt, approved work revision and baseline must match. An old reader confirmation cannot carry over.

Across three 14-day windows, confirmed returns move from 2/6 to 5/6 and then 1/6. Aster rejects the repeat after two reviews. A participant withdrawing from the first trial removes both findings. Costs stay unknown. The scheduler and storage are real, while participants, provider decisions and chain readings are simulated.
