# Portal interface standard

[DESIGN.md](../DESIGN.md) is the visual and product design language. This guide records the corresponding implementation and release checks.

Studio is an operator's workspace for coordinating independent agents, not a marketing site. The main question on every surface is what changed, who is responsible, what needs a decision, and how to inspect the evidence. Keep source access, authority, provider cost, and external actions in their existing backend checks; a presentation must never grant permission.

## Components and visual language

- Use the native HTML and JavaScript components in `portal/ui.js`, shared tokens and layouts in `portal/style.css`, and the feature-specific stylesheets. Reuse `button`, `facts`, `citation`, `showProgress` and `rememberPosition` where they fit. Real buttons, links, forms, disclosure elements and tables give the UI semantics without a separate rendering framework.
- Preserve the established dark Studio palette, type hierarchy, spacing and restrained signal colors. Reserve the mint primary action for the next meaningful step; do not fill a screen with competing primary buttons, decorative badges, gradient panels or repeated card borders. Prefer a compact list with a clear label, owner and state to one card per field. Distinguish a project title from status; display evidence in context before opening deeper details.
- Use an agent tree for reporting relationships, an ordered list or trace for activity and handoffs, a native table for precise comparisons, and explicit actions for approvals. [affectUI](https://github.com/flohoeller/affectui) provides component references for those agent states. Studio’s current portal has no frontend framework dependency; adapt the interaction pattern to the native components rather than introducing React/shadcn just to recreate an existing control.
- Never substitute a decorative loading animation or a fabricated confidence score for a real status. A delayed read, incomplete result, failure and retry should be distinguishable, and an unconfirmed write must be checked rather than treated as safely retryable. Render validated dynamic views through the existing portal renderer; keep a safe text fallback.
- Secondary details belong behind a meaningful disclosure. Common actions should be visible precisely where they apply. A status icon or agent portrait supplements a text label rather than replacing or duplicating its accessible name.

## Pressure-test each changed surface

Use [Impeccable](https://github.com/pbakaus/impeccable)'s critique/audit distinction and [no-slop-ui](https://github.com/LeoStehlik/no-slop-ui)'s focus on dashboard scanning as review references. The release gate is the independently verified Studio implementation, not a design tool's score.

1. **Discover:** Can someone unfamiliar with the current roster find a person, role, task or source using ordinary words, and understand what a result opens? Check first-run, empty, long, multilingual and ambiguous labels.
2. **Decide:** Is the next action obvious, with the exact scope and effect visible before committing? Keep unrelated settings and historical data secondary. Never convey authority, freshness or evidence solely by color.
3. **Use:** Exercise the real route with pointer, keyboard and phone layout (at least 320 CSS px). Include focus-visible, readable labels, useful disabled/error states, reduced motion and long-content wrapping. Only data that genuinely needs two-dimensional layout may scroll horizontally within its own container.
4. **Continue:** Exercise polling, delayed and failed reads, changed membership/authorization, reordering and navigation back. Preserve unchanged DOM, drafts, focus and scroll for the same current authorized identity. If an action changed or disappeared, return focus to a safe heading or launcher, not a neighboring action. No background update should send a message, open a private read or commit a decision.
5. **Prove:** Save an ordinary-use, failure/recovery and relevant responsive/accessibility regression. Check the exact integrated candidate offline using `tests/cloud_portal.cjs` and the feature-specific browser suites. Describe what remains untested; do not count a blocked run as a clean pass.
