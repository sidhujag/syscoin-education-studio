# Choosing what to remember and recall

Studio keeps each member's identity, current goals, people they can address, task, relevant
conversation and authority in the work request. Direct and group messages retain their
speaker and audience. Private conversation, spoken statements and explicit replies keep
their existing source and visibility checks. The usual retrieval step still scores the
actual question, uses the semantic index when available, and includes direct matches,
active personal views and the team pins used for outreach.

On hosted work turns that can use a lookup, Studio leaves out unrelated recent notebook
entries, lists of example markets and funding ideas, duplicate adoption facts and unrelated
reporting lines. The member sees their own management chain, direct reports and the
reporting lines for names in the question. A small chart marks partial results. The existing
large-team overview and lookup cap still apply above 64 people. Review requirements for
spending and all work restrictions remain in the request. There is no separate model call
to classify intent. The same rule applies to a greeting and an investigation.

## Private conversation history

Studio keeps the original messages and confirmed transcript lines in the workspace.
On an owner DM, a stopped-team reply or a private call it selects recent conversation
and, separately, up to six relevant entries in a 1,400-byte summary. Each entry gives
the speaker, UTC source time and a reference to the original. Long entries may use
a complete sentence marked as an excerpt. The request includes the snapshot time so
the member can tell when a fact was last confirmed. A preference can remain useful
for months, while a server-health observation may need a fresh check in minutes.

The summary uses the owner's words. It costs no extra inference request. Studio keeps
48 priority references per member and indexes eligible older owner statements by topic
and reply relationships. The index holds fingerprints and source IDs. A fingerprint is
only a search aid. Studio checks membership, audience, time and withdrawal against the
originals whenever it reads them. The first private message or private call reservation
indexes earlier conversations for that member. Before then a read can do this work in
memory. A correction can refer back through several replies. A request for an original
value can surface both versions, with the superseded value marked historical.

This is selective recall. Different wording, an ambiguous correction or competing topics
can still cause a miss. When the member has a lookup available, they can request an
original by reference. An exact lookup can exceed the summary size. Shared Meet and
group requests do not get this private lookup. The message history and corrections
remain usable when the inference model changes. Managed tasks have their own provider
sessions. Ordinary replies don't depend on a provider maintaining a transcript.

For repeated passages in the same direct request, the hosted provider can point
to the exact text already included elsewhere in the request. The timestamp and
speaker stay with each occurrence. The workspace retains both original records.

## Searching

The member can use search_studio with a topic or one of these exact queries.

| Query | Result |
| --- | --- |
| @core | Current core notes visible to this member |
| @shared, @sector, @team, @personal | The requested audience's latest visible notes |
| @reflections, @preferences | The member's own reflections or managed preferences |
| @notes:12,34 | The indicated visible notes, including the full text |
| @dialogue:topic | Selected owner statements from this private conversation |
| @dialogue:dm:7, @dialogue:voice:3 | One exact message or transcript line by its reference, with a known correction when applicable |
| @roster | Organization chart subject to the normal size limit |
| @examples | Funding and outreach guidance for this role |
| @guides:topic | [Public SDK examples and shared instructions](reference-guides.md) |
| @guides:mine | The member's own active reference cards |
| @access | Current permissions for private work and what the member can request |
| @receipts, @receipts:12 | The member's own [service attempts](service-connections.md#checking-an-earlier-request) with results subject to current access |

For an active task with helpers, the parent can also [check its own subagents](session-api.md).
Studio resolves the current session and supplies authentication at dispatch.

Notebook queries return up to six notes. A topic search can show a shortened body with
a truncation flag. Listing a specific ID cannot expand the audience, recover a withdrawn
note or reinterpret a partial meeting transcript. Reading the same note in full after an
excerpt updates the trace once. The lookup and the answer use separate receipts on
Responses. Requesting a lookup can add one paid continuation. No lookup is required.
When the role or starting allowance precludes search, the earlier prefetch policy applies.
Admission is checked again atomically just before sending. Competing work can still
remove an offered tool at that point. Reader simulations retain their restricted path.

Managed assignments keep the original brief, active priorities, independent history and
memory tools, workflow checks and spend cap. They can fetch the member's preferences from
Studio as needed. Lookup results keep their existing digest and source dependencies.
Managed reports still see a snapshot of the roster. A normal Responses turn rechecks
its roster before accepting an answer. A roster entry grants no permission to message
that person. These changes leave Live and shared Meet profiles on their existing paths.

## Saving

The strict work reply has a memory key. Members choose an empty string to skip writing,
a short lesson, or a structured perspective with a subject, thought, reason, level of
attention, confidence, source and optional previous note ID. A member can revise their
own view using evidence available in that turn. A personal impression carries no
authority to overwrite another person's account. The system does not require a memory
write, follow-up model pass or new session to answer a message.

## Full workflow comparison

With the same synthetic conversations, a coordinator's greeting sent the same number of bytes with an empty notebook and with unrelated notes. The investigation included matching material. The developer instructions and schema remained stable between greeting and investigation within each role and channel.

| Example | Earlier request | Integrated request | Earlier conversation context | Integrated conversation context |
| --- | ---: | ---: | ---: | ---: |
| Coordinator with an empty notebook | 37,116 | 37,447 | 11,739 | 8,243 |
| Coordinator with prior notes | 44,755 | 37,447 | 19,126 | 8,243 |
| Coordinator investigating a question | 47,111 | 40,896 | 21,410 | 11,584 |
| Group greeting | 47,138 | 39,830 | 19,439 | 8,556 |
| Staff greeting | 31,866 | 25,761 | 14,322 | 4,586 |
| Scheduled coordinator turn | 42,269 | 36,963 | 17,147 | 8,152 |

These figures are UTF-8 bytes captured by the test below. The comparison uses the evidence and project changes at `2bf1c6c` as the earlier baseline and adds the hosted toolkit, studies, correspondence and permission discovery. The request includes instructions, model settings, tools and the response format. Extra tools can increase a cold request. The test used no paid calls and provides no measurement of tokens, cache hits, cost or response time.

## Earlier isolated comparison

The same test harness captured UTF-8 request bodies on the original rc8 and the isolated
context change. The transport intercepted actual serialized gpt-6.3-astra requests with
scripted answers and OpenAI Python 3.70 session creation through MockTransport. No
remote service, model, installed encoder, cache hit, token count or billing was measured.
Figures are bytes. Context is the decoded compact user JSON, or compact working identity
for managed tasks. Each row used a fresh synthetic database.

| Scenario | Request before | Request after | Context before | Context after |
| --- | ---: | ---: | ---: | ---: |
| Aster greeting, empty notebook | 34,772 | 30,795 | 11,739 | 8,243 |
| Aster greeting, DM | 42,411 | 30,795 | 19,126 | 8,243 |
| Aster investigation, DM | 44,767 | 34,244 | 21,410 | 11,584 |
| Aster greeting, group | 44,794 | 33,178 | 19,439 | 8,556 |
| Aster investigation, group | 47,150 | 36,627 | 21,723 | 11,897 |
| Staff greeting, DM | 30,215 | 19,802 | 14,322 | 4,586 |
| Staff investigation, DM | 32,571 | 23,251 | 16,606 | 7,927 |
| Aster scheduled work | 39,925 | 30,311 | 17,147 | 8,152 |
| Managed review, no preferences | 2,964 | 2,917 | 957 | 704 |
| Managed review, four preferences | 5,315 | 2,917 | 3,293 | 704 |

The seeded work examples had nine long synthetic notes across personal, shared and team
audiences. Three matched the investigation. All three remained in the request. The
managed examples used four 577-character preferences or no preferences. Actual sizes
depend on evidence, optional tools and workflow state. Each ordinary sample used one
request. The separate lookup test confirmed two receipts and identical initial inputs
on continuation including the developer guidance.

| Explicit developer text | Bytes before | Bytes after | First 12 SHA-256 digits after |
| --- | ---: | ---: | --- |
| Aster DM | 16,780 | 16,478 | 71828a8a26ff |
| Aster group | 18,029 | 17,727 | 0cd48d29d958 |
| Staff DM | 10,971 | 10,669 | c1506362d08a |
| Aster scheduled work | 16,455 | 16,153 | 1ba00ed48994 |

The developer text and strict output schema were identical for the greeting and
investigation within each role and channel. Changing roles or tools may change the
prefix. Managed requests use their separate session contract.

Run from the source directory with the worker dependencies and tracing disabled.
For comparison set PYTHONPATH to the original tree and run the same script file.

    OPENAI_AGENTS_DISABLE_TRACING=1 python -B -m unittest tests.test_cloud_context
    OPENAI_AGENTS_DISABLE_TRACING=1 PYTHONPATH="$PWD" python -B tests/test_cloud_context.py
