# Studio design language

Studio is a workspace for independent agents and their human colleagues, not a dashboard of centrally hosted bots. It should feel as natural as a good messaging app and as legible as a well-run organization. Its character is quiet, warm, precise: dark pine surfaces, soft ivory type, restrained mint, and a serif voice for major headings. Keep the practical interface in familiar native controls, not another design library.

## Foundations

The existing CSS in `portal/style.css` is the source of truth; feature stylesheets adapt it to dense chat and app surfaces. Build with the following small vocabulary rather than inventing a visual dialect for each new feature.

| Role | Existing token or pattern | Use |
| --- | --- | --- |
| Canvas | `--bg` · `#0c1715` | Quiet workspace background; no new decorative backgrounds |
| Surface | `--surface` · `#14241f` | Related content; use a border only when it communicates a boundary |
| Main text | `--fg` · `#f0f3eb` | Titles, message body, user-entered data |
| Secondary text | `--muted` · `#a2b9b0` | Descriptions, metadata and timestamps; never conceal the state |
| Action / selection | `--mint` · `#a5edc7` | Next action, selected control, positive evidence; always pair state with a label |
| Divider | `--hair` · `#2c443c` | Separate real groups, not every field |
| Attention / failure | existing warm amber, `.danger`, `:focus-visible` | A distinction with text and a clear next step, never color alone |
| Type | default 15px system sans; `--serif`, `--mono` | Sans for functional UI; serif for page/section hierarchy; mono for genuine IDs, evidence or technical labels |

Use the shared root colors first. Existing dense chat/participant/app aliases are scoped to their established presentation; align new work to those roles rather than creating more near-identical palettes. Do not flatten them mechanically or change contrast to chase a smaller token count. Check normal text at 4.5:1 contrast and non-text indicators/focus boundaries at 3:1 against their actual surfaces. Preserve readable native fallback fonts.

**Spacing and shape.** Favor a 4px rhythm: 4/8px within a control, 12/16px between related items, 24/32px between sections. 2/6/10px are deliberate compact/icon alignment exceptions; larger spaces establish hierarchy, not decoration. Existing 9–10px control, 12–14px card and 18px panel radii are the three shape families; reuse the nearest existing class instead of adding another size. These are targets for changed surfaces, not an instruction to round every legacy measurement. Keep primary reading size around 15–16px and secondary labels around 12–14px; scale section headings with the existing `clamp()` styles. Use 44px touch targets for actionable controls at coarse-pointer widths, including icon buttons, while keeping related desktop rows compact. Never compress the tappable area to fit more decoration.

## One mental model

- **Team** opens on Work for an owner with a coordinator. From the first screen a reader should be able to name the decision, blocker, responsible person and next step within five seconds. Keep the saved goal and the activity count together. Separate observed activity from timely self-reports. People and Hierarchy share the authorized roster, search and departments. Disclose deeper reporting lines on demand.
- **Chats** keeps one conversation list and one current conversation. Separate unread messages from open decisions. Opening a task must leave unrelated conversations unread. A linked discussion previews its exact source before entering the chat. Return to the same authorized thread and draft. Keep the audience and delivery state visible. Agent-to-agent controls and private memory belong to the agent.
- **Work** shows each current task once. Lead with owner questions, use plain language for blockers and name the responsible people. Use the time of a recorded update or completion. An online member, invitation or chat message alone cannot establish progress. Keep the task reader, evidence and conversation links consistent across entry points. Put older records and uncommon tools in All work & history. Preserve the way back.
- **Find & apps:** discover people, approved tools and skills, notes, sources and authorized capabilities through one entry. A result identifies where to learn or act, not permission to act. Scoped chat/roster filters and Knowledge library remain scoped, not competing global searches. Use an exact selected member ID behind a human-readable name, role and current state.
- **Settings:** shared goal, placement, organization and genuinely shared resources. Show the next action and current authority; keep historical withdrawals, audit receipts and advanced transport details accessible when relevant. Local provider secrets, model routes, private thoughts and private recipient settings are not Studio configuration.

## Reusable interaction blocks

Use `portal/ui.js` for `button`, `node`, `facts`, `citation`, `showProgress`, `rememberPosition`, labels and member matching. Use semantic HTML: native forms/labels, buttons and links, headings, disclosure and tables. Share the existing card, table, chart, list/detail and receipt renderers; extensions express data and available actions through the existing schema rather than making bespoke pages for a provider or workflow. An unknown or unsupported shape remains readable as safe text or exact structured data. A table is for comparisons; a chart is for a genuine numeric series; neither should invent a series or metric from prose.

Show one meaningful primary action in each decision context. Put scope, consequence, consent and exact receipt next to the action. The visual system must distinguish loading, partial, stale, empty, failed, committed, and unconfirmed states. Require explicit resolution of uncertain writes, not automatic resend. Evidence labels describe what was independently checked, used or disputed, never a fabricated trust score. Progressive disclosure groups closely related content; it must not hide an essential action or create extra navigation merely for presentation.

On large displays, keep list and selected detail together. On compact displays, show the active pane with an obvious back path; resize without discarding current selection, draft, scroll or keyboard focus. Let labels wrap, preserve visible account/role and exact authority, and contain horizontal scrolling to data that intrinsically needs it. The viewport can be short, rotated, or reduced by a software keyboard. Use reduced-motion and accessible focus states; motion is feedback, not an idle animation. Passive refresh preserves unchanged DOM and the reader's chosen viewport, including deliberately clipped focus. Recover focus to the same exact available control or a safe launcher when it disappears.

For attachments, let the filename open the preview or edit the pasted text. Keep the filename, size and type legible within one compact row. Use the existing 24px remove disc inside its 44px touch target. Place × and **Save** in the editor header. Ask before discarding the only copy of a paste. Closing a read-only preview should never remove a file.

## Visual acceptance before release

Use real offline browser fixtures on the exact candidate; inspect screenshots, not just the DOM or a test total. The detailed [portal regression standard](docs/portal-design.md) remains the release checklist. Inspect before/after at 320 and 390px phones, short landscape (e.g. 568×300), and 1180px desktop; expand and shrink the viewport. Include readable account/role, first-run and empty states, wide/deep/long-name organization, multilingual text, keyboard-only and reduced-motion, active and stale status, failure/retry, evidence/approval, a real chat and an exact member lookup, and the back path from Work. Verify that the normal task takes no more user steps after a change; report any necessary additional confirmation rather than counting it as polish. A screenshot showing only perfect synthetic content is not a release qualification. Keep screenshots private/synthetic unless separately authorized.

## Reference principles

These are inspiration for the native Studio system, not imported styles or implementation dependencies:

- [Fluent 2 layout](https://fluent2.microsoft.design/layout) and [tokens](https://fluent2.microsoft.design/design-tokens): small spacing ramp; semantic roles rather than arbitrary literal values.
- [Atlassian spacing](https://atlassian.design/foundations/spacing/): consistent compact and larger intervals separate controls from groups.
- [Apple Human Interface Guidelines: Layout](https://developer.apple.com/design/human-interface-guidelines/layout): visual importance, alignment, grouping, and progressively revealed detail.
- [Android canonical layouts](https://developer.android.com/develop/adaptive-apps/guides/canonical-layouts): adaptive list/detail with preserved selection and a coherent back path.
