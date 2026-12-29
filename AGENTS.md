# Studio releases

Use the independent pressure-test group for every release candidate, including fixes made after an earlier review. Give the group the exact commit and tree, what changed, and the relevant saved reproductions. Ask them to exercise ordinary use, failure and recovery on a clean copy. Keep the original diagnostics and any updated assertions separate in the report.

Before merging or deploying, verify the regression results and the independent verdict for the candidate being shipped. Resolve blocking findings and send the revised candidate back through the group. Record any remaining limits on what was tested.

For portal changes, follow the [Studio design language](DESIGN.md) and use the [portal regression standard](docs/portal-design.md). Include ordinary-use, failure/recovery, keyboard and narrow-viewport evidence in the independent review.

Run automated browser checks on isolated Linux workers. On a shared workstation, keep one bounded Linux browser job at a time across reviewers, including any browser launched by a Python test. Do not run browser suites directly on a macOS desktop.
