# Check a local calculation repair

A repair can change who gets the next assignment. In the member’s **Profile → Reviews and credit**, open **Calculation** and check the work numbers, the original failed input and the additional examples. **Actual** is the revised calculation’s result on that input. **Expected** is the independent reference. A missing value appears as **Unavailable**. The JSON value `null` means the calculation is expected to return no value.

- **Checked** means every required result matched. The manager still needs to judge whether the calculation fits the task. These checks cover the displayed cases only.
- **Mismatch** means at least one case failed to run or gave a different answer.
- **Needs evidence** means Studio lacks enough independent evidence. The author can submit a new revision. The owner can supply the missing checks.

## Supply examples

1. Determine the intended result independently of the member’s answer. For the first saved failure, enter that result as JSON.
2. Add two to four new inputs and their expected results. Use inputs different from the original failure, the member’s example and each other. At least two additional results must differ. A constant answer cannot satisfy that requirement.
3. Select **Check repair**. Studio runs the saved revision locally, with the usual calculation limits and chart validation. A mismatch stays visible. Reopen the review to correct an expectation or provide better examples.

For a calculation that averages a list and defines the empty case as missing, enter `null` for the failed input `[]`. The inputs `[1,3,5]` and `[2,4,6]` should return `3` and `4`. Use the fallback that the actual task specifies.

Use small, nonprivate examples. The manager receives the evidence during assessment. Each JSON value must fit in 512 bytes. Studio withholds raw readings, program text and results it cannot safely display. If a hidden input makes the expected answer unclear, ask for a new example. Checking spends no model calls and does not start the team. A retry of the same saved request returns its receipt.

## Arithmetic reference

Studio has one built-in compatibility rule for a saved numeric ratio that failed on a zero divisor. The original program must return a numeric field or nonzero constant divided by another field, using a small numeric example containing just the operands. The reference preserves the ratio on two distinct nonzero inputs and expects `null` on the original undefined input. Automatic credit also requires an exact guard around the original expression. The rule uses the saved formula and inputs. It does not infer a task’s intended business meaning from its wording.

If a different fallback is required and the revision returns it, the owner can check that result with new examples. Other formulas and charts require owner examples. Changing only the input, changing the kind of work or submitting a private simulation cannot establish a repair.

## Previous reviews

Older arithmetic repairs retain credit when the original execution and the exact guard are verifiable. **Derived** labels a value established from that restricted expression during upgrade. Studio never runs archived programs when opening a workspace or viewing a profile.

Local upgrades run when the workspace opens. A hosted workspace imports older receipts on its first committed write. Until then, a read-only view keeps older claims on hold. A new owner check requires another approval before a pending team reset can discard it. Retrying the same saved check leaves that approval intact.

An unsupported award and any dependent advancement remain on hold. Checking the same revision can restore the existing award. If a reviewed source for either revision is withdrawn, the evidence stops counting. A manager can reassess a new verified milestone without giving a second raise. Studio keeps the earlier work, votes and charges for audit.
