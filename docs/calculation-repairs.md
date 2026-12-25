# Check a local calculation repair

A repair can change who gets the next assignment. In the member’s **Profile → Reviews and credit**, open **Calculation** and check the work numbers, the original failed input and the additional examples. **Actual** is the revised calculation’s result on that input. **Derived** means the result was calculated from the saved formula without running it again; it is not a new execution. **Expected** is the independent reference. A missing value appears as **Unavailable**. The JSON value `null` means no value. Use **Older calculations** to see earlier repairs and **Latest calculations** to return.

- **Checked** means every required result matched. The manager still needs to judge whether the calculation fits the task. These checks cover the displayed cases only.
- **Mismatch** means at least one case failed to run or gave a different answer.
- **Needs evidence** means Studio lacks enough independent evidence. The author can submit a new revision. The owner can supply the missing checks.

## Supply examples

1. Determine the intended result independently of the member’s answer. For the first saved failure, enter that result as JSON.
2. Add two to four new inputs and their expected results. Use inputs different from the original failure, the member’s example and each other. At least two additional results must differ. A constant answer cannot satisfy that requirement.
3. Select **Check repair**. Studio runs the saved revision locally, with the usual calculation limits and chart validation. A mismatch stays visible.

To correct a checked result, choose **Revise examples**, then **Replace check**. This replaces the evidence for that revision. If a case fails, the revision loses its credit and any dependent advancement goes on hold. A new independent owner check supersedes historical automatic evidence for the same failure; those revisions need their own checks.

After an interrupted response, **Check receipt** repeats the same request. After a failed read, **Retry reviews** checks the current review before restoring an unsent draft for the same revision. Closing the profile or signing out clears the draft.

For a calculation that averages a list and defines the empty case as missing, enter `null` for the failed input `[]`. The inputs `[1,3,5]` and `[2,4,6]` should return `3` and `4`. Use the fallback that the actual task specifies.

Use small, nonprivate examples. The manager receives the evidence during assessment. Each JSON value must fit in 512 bytes. Studio withholds raw readings, program text and results it cannot safely display. If a hidden input makes the expected answer unclear, ask for a new example. Checking spends no model calls and does not start the team. A retry of the same saved request returns its receipt.

## Evidence and earlier reviews

No calculation receives automatic repair credit from its code or description. All new checks require independently supplied examples. Changing only the input, changing the kind of work or submitting a private simulation cannot establish a repair.

Earlier stored check receipts remain visible and may count while their exact work and provenance are current. Existing automatic evidence is superseded when the owner supplies independent examples for the same failure. Studio does not synthesize or backfill missing checks, execute archived programs when opening a workspace, or rewrite past receipts. A new owner check requires another approval before a pending team reset can discard it. Retrying the same saved check leaves that approval intact.

An unsupported award and any dependent advancement remain on hold. Checking the same revision can restore the existing award. If a reviewed source for either revision is withdrawn, the evidence stops counting. A calculation counts once even if several revisions pass. A manager can reassess another checked revision whether it was saved before or after the withdrawal. If the replacement later loses support, a corrected earlier revision can restore its own award after another manager review. It cannot count toward a second raise or restore an unrelated award. Studio keeps each vote along with the earlier work and charges for audit.
