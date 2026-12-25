# Studio releases

Use the independent pressure-test group for every release candidate, including fixes made after an earlier review. Give the group the exact commit and tree, what changed, and the relevant saved reproductions. Ask them to exercise ordinary use, failure and recovery on a clean copy. Keep the original diagnostics and any updated assertions separate in the report.

Before merging or deploying, verify the regression results and the independent verdict for the candidate being shipped. Resolve blocking findings and send the revised candidate back through the group. Record any remaining limits on what was tested.

For portal changes, follow the [Studio design language](DESIGN.md) and use the [portal regression standard](docs/portal-design.md). Include ordinary-use, failure/recovery, keyboard and narrow-viewport evidence in the independent review.
