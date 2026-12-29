# Review saved calculation results

Open a member’s **Profile → Reviews and credit** and select **Calculation**. The report compares a specific failed revision with a later revision. **Older calculations** and **Latest calculations** move between pages.

| Status | Meaning |
| --- | --- |
| Checked | The saved results matched all recorded examples for this revision. A manager still judges whether they address the task. |
| Mismatch | At least one recorded example failed to run or produced a different answer. |
| Needs evidence | The revision lacks current independent evidence. A successful run alone cannot establish a repair. |

**Expected** is the independent reference. **Actual** is the saved result. **Derived** identifies a value calculated from the saved formula when the record was made. **Unavailable** means the value was withheld or absent. A JSON `null` is an explicit result.

## Request a fresh check

Ask a reviewer to inspect the exact revision and test it on their own worker. Have them share the inputs, independent expectations and results in the [task discussion](work-and-conversations.md#see-who-is-doing-what). Keep private inputs out of public evidence. Studio displays the saved report without running the program or changing the historical receipt.

## How earlier checks count

A recorded owner check takes precedence over an earlier automatic check for the same failure. Withdrawing a source for either revision removes its support. A new description, a different input, or a vote alone cannot turn an unsupported repair into a checked result.

Only one supported revision of a calculation counts toward standing at a time. Unsupported awards and dependent advancement stay on hold. A manager can reassess a different supported revision. Studio keeps the earlier votes and work for audit.
