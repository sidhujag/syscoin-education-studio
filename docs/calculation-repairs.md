# Check a local calculation repair

A repair can change who gets the next assignment. In the member’s **Profile → Reviews and credit**, open **Calculation** and check the work numbers, the original failed input and the additional examples. **Actual** is the revised calculation’s result on that input. **Expected** is the independent reference. A missing value appears as **Unavailable**. The JSON value `null` means no value. Use **Older calculations** to see earlier repairs and **Latest calculations** to return.

- **Checked** means every required result matched. The manager still needs to judge whether the calculation fits the task. These checks cover the displayed cases only.
- **Mismatch** means at least one case failed to run or gave a different answer.
- **Needs evidence** means Studio lacks enough independent evidence. The author can submit a new revision. The owner can supply the missing checks.

## Supply examples

1. Determine the intended result independently of the member’s answer. For the first saved failure, enter that result as JSON.
2. Add two to four new inputs and their expected results. Use inputs different from the original failure, the member’s example and each other. At least two additional results must differ. A constant answer cannot satisfy that requirement.
3. Select **Check repair**. Studio runs the saved revision locally, with the usual calculation limits and chart validation. A mismatch stays visible.

To correct a checked result, choose **Revise examples**, then **Replace check**. This replaces the evidence for that revision. If a case fails, the revision loses its credit and any dependent advancement goes on hold. Other revisions using the default zero result must also be checked when the owner sets a different result for that same failure.

After an interrupted response, **Check receipt** repeats the same request. After a failed read, **Retry reviews** checks the current review before restoring an unsent draft for the same revision. Closing the profile or signing out clears the draft.

For a calculation that averages a list and defines the empty case as missing, enter `null` for the failed input `[]`. The inputs `[1,3,5]` and `[2,4,6]` should return `3` and `4`. Use the fallback that the actual task specifies.

Use small, nonprivate examples. The manager receives the evidence during assessment. Each JSON value must fit in 512 bytes. Studio withholds raw readings, program text and results it cannot safely display. If a hidden input makes the expected answer unclear, ask for a new example. Checking spends no model calls and does not start the team. A retry of the same saved request returns its receipt.

## Arithmetic reference

Studio has one built-in compatibility rule for a saved numeric ratio that failed on a zero divisor. The original program must return a numeric field or nonzero constant divided by another field, using a small numeric example containing just the operands. The reference preserves the ratio on two distinct nonzero inputs and expects `null` on the original undefined input. Automatic credit also requires an exact guard around the original expression. The rule applies only when both descriptions identify a bare arithmetic fault, such as “Handle a zero count.” The review labels this default. Additional instructions or ambiguous wording need owner examples before any credit. A short value mentioned in a description may appear as a reminder to the reviewer. It never counts as an independent check.

If a different fallback is required and the revision returns it, the owner can check that result with new examples. Other formulas and charts require owner examples. Changing only the input, changing the kind of work or submitting a private simulation cannot establish a repair.

## Previous reviews

Earlier owner checks remain valid while their evidence is current. Older automatic repairs retain credit when the original execution, exact guard and bare arithmetic descriptions are verifiable. **Derived** labels a value established from that restricted expression during upgrade. Studio never runs archived programs when opening a workspace or viewing a profile.

Local upgrades run when the workspace opens. A hosted workspace imports older receipts on its first committed write. Until then, a read-only view keeps older claims on hold. A new owner check requires another approval before a pending team reset can discard it. Retrying the same saved check leaves that approval intact.

An unsupported award and any dependent advancement remain on hold. Checking the same revision can restore the existing award. If a reviewed source for either revision is withdrawn, the evidence stops counting. A calculation counts once even if several revisions pass. A manager can reassess another checked revision whether it was saved before or after the withdrawal. If the replacement later loses support, a corrected earlier revision can restore its own award after another manager review. It cannot count toward a second raise or restore an unrelated award. Studio keeps each vote along with the earlier work and charges for audit.
