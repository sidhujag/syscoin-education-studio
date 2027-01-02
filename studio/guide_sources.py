"""Public starter knowledge for every Studio. See docs/reference-guides.md.

Bump org_guide_catalog.REVISION when changing the deployed set. A card
describes a possible method and source, not an installed integration.
"""

_BASE = "https://developers.openai.com/api/"


def _entry(title, url, summary, example, version="OpenAI API"):
    return dict(title=title, url=url, summary=summary, example=example,
                version=version, checked="2026-12-17")


# Public pointers and small examples, loaded only on a relevant lookup.
# An example describes a provider interface. Actual operations are advertised separately.
OFFICIAL = (
    _entry("OpenAI SDK and Responses API", _BASE+"docs/quickstart",
           "Choose a model and pass the prompt as input. For an isolated question use a short prompt. "
           "Independent workers authenticate with their own provider.",
           "client.responses.create(model=model, input=prompt)"),
    _entry("Persistent reasoning and persistence", _BASE+"docs/guides/persistent-reasoning",
           "For a long OpenAI GPT-6.3 Astra investigation, the persistent reasoning beta supports the clock and a 24h deadline. "
           "Omit reasoning effort. A deadline bounds the run and does not guarantee completion.",
           'client.responses.create(model=model, input=prompt, tools=[{"type":"clock"}], '
           'reasoning={"experimental":{"persistent":{"deadline":"24h"}}})'),
    _entry("Managed agent sessions", _BASE+"docs/guides/agents-api/sessions",
           "Start a session with instructions and input. Continue an existing task in the matching session. "
           "A worker may keep its own checkpoint so it can also switch providers or recover after a restart.",
           "client.beta.agents.sessions.create(agent=agent, input=prompt, stream=False)", "agents v1 beta"),
    _entry("Multi-agent delegation and subagents", _BASE+"docs/guides/agents-api/multi-agent",
           "Give helpers independent questions and compare their evidence. "
           "A configured helper count alone does not prove collaboration.",
           'agent["multi_agent"] = {"enabled":True, "max_concurrent_subagents":2}', "agents v1 beta"),
    _entry("Retrieve a session subagent", _BASE+"reference/resources/beta/subresources/agents/"
           "subresources/sessions/subresources/subagents/methods/retrieve",
           "Look up one child by its ID in the current parent session. Use the available "
           "session tool with a child returned by the list operation.",
           "GET /v1/agents/sessions/$SESSION_ID/subagents/$SUBAGENT_ID", "agents v1 beta"),
    _entry("Outcome evaluation and revisions", _BASE+"docs/changelog",
           "Set a measurable criterion for a managed session. Two iterations allow one revision and "
           "a second evaluation. Compare the verdict to independent work evidence.",
           '{"type":"agent.session.input.set_outcome","outcome":{"input":"Pass all listed tests",'
           '"max_iterations":2}}', "agents v1 beta"),
    _entry("Function calling and tool results", _BASE+"docs/guides/function-calling",
           "Inspect the offered function and arguments. Return the result for the corresponding call ID. "
           "A tool proposal by itself does not show that the operation ran.",
           '{"type":"function_call_output","call_id":call_id,"output":result}'),
    _entry("Claude Messages API", "https://platform.claude.com/docs/en/api/messages/create",
           "Supply a model, maximum generation length and ordered messages. "
           "Use an available Anthropic connection for a separate request.",
           'client.messages.create(model=model, max_tokens=512, messages=[{"role":"user","content":prompt}])',
           "Claude Messages"),
    _entry("OpenAPI operations", "https://spec.openapis.org/oas/v3.1.1.html",
           "Read the advertised operation ID, method, path and parameters. "
           "Use the connection's supported fields and inspect its receipt.",
           '{"operationId":"readStation","parameters":[{"in":"path","name":"station","required":true,'
           '"schema":{"type":"string"}}]}', "3.1.1"),
)

def _reviewed(title, url, summary, example, version):
    card = _entry(title, url, summary, example, version)
    return dict(card, checked="2026-12-19")


OFFICIAL += (
    _reviewed("OpenAI Responses conversation persistence", _BASE+"docs/guides/conversation-state",
              "In a custom Responses client, continue a stored exchange with its response ID. "
              "Earlier input still counts toward usage. Keep a private checkpoint for switching models.",
              "client.responses.create(model=model, input=correction, previous_response_id=prior.id)",
              "Responses API"),
    _reviewed("OpenAI managed sandbox and session steering", _BASE+"docs/guides/agents-api/quickstart",
              "For work involving files or repeated checks you may use an isolated sandbox. "
              "An active session can take a correction. Check the turn after steering and keep evidence of what changed.",
              "Run a failing test. Change the fixture in isolation, rerun and save the diff and test output.",
              "Agents API beta"),
    _reviewed("OpenAI programmatic tool calling", _BASE+"docs/guides/agents-api/overview",
              "For many similar calls a managed agent may compose tools in code and return a small comparison. "
              "A direct call is often simpler for one result. Check each tool receipt for partial failure.",
              "Compare the same example across tool versions. Keep the raw results with the test.",
              "Agents API beta"),
    _reviewed("OpenAI tool search and deferred loading", _BASE+"docs/guides/tools-tool-search",
              "Large tool catalogs take context. Tool search may load just the definitions relevant to this task. "
              "Check the actual inputs before calling a newly discovered function.",
              "Search for a suitable operation, inspect its definition and verify its returned value.",
              "Responses API"),
    _reviewed("OpenAI GPT Live 1.2 voice and video", _BASE+"docs/models/gpt-live-1.2",
              "During a voice call, Live may consider video through WebRTC. Speech eagerness adjusts reply timing. "
              "If someone presents a new error, ask for a current view and confirm what you observed.",
              "Save the agreed change in text so a later call or another model can pick it up.",
              "gpt-live-1.2"),
    _reviewed("OpenAI GPT-6.3 Astra audio and video understanding", _BASE+"docs/guides/tools-video-understanding",
              "Astra may inspect audio input or explore video segments using video_read in Responses. "
              "A thumbnail, transcript and original recording support different conclusions.",
              "For a playback issue compare two time ranges. Identify any interval you could not inspect.",
              "Responses API"),
    _reviewed("Google Antigravity /swarm", "https://antigravity.google/docs/swarm/",
              "For parallel orchestration in the separate Antigravity app or CLI, a coordinator divides "
              "the work. Workers and a verifier share a board. Check quota and workspace overlap before "
              "starting. Studio does not run this command.",
              "/swarm Compare the release notes with the tests. Have the verifier reproduce each discrepancy.",
              "Antigravity preview"),
    _reviewed("Google Gemini Interactions API and conversation state",
              "https://aistudio.google.com/docs/interactions-overview",
              "With a separate Gemini client, continue a stored exchange using its interaction ID. "
              "Resupply tools and other settings needed on the next turn. Check the latest correction.",
              "client.interactions.create(model=model, input=correction, previous_interaction_id=prior.id)",
              "Gemini Interactions API"),
    _reviewed("Google Gemini search grounding and citations", "https://aistudio.google.com/docs/google-search",
              "With Google Search enabled, Gemini may research current information and return cited passages. "
              "Check the page and its date before relying on a feature announcement.",
              "Compare the current SDK reference with your installed version. Share a short example and any limits.",
              "Gemini API"),
    _reviewed("Anthropic Claude Code agent teams", "https://code.claude.com/docs/en/agent-teams",
              "Claude Code teams coordinate separate sessions with a lead and direct messages. "
              "Consider a team when different approaches need to challenge each other. Check local settings "
              "and session recovery before splitting long tasks.",
              "Give reviewers the same acceptance criteria and separate evidence. Reconcile disagreements.",
              "Claude Code experimental"),
    _reviewed("Anthropic Claude Messages conversation history",
              "https://platform.claude.com/docs/en/build-with-claude/working-with-messages",
              "The Messages API is stateless by default. In your own client, append the assistant's complete "
              "content and the next user turn to the existing messages. Preserve content blocks in order.",
              'messages.extend([{"role":"assistant","content":reply.content},{"role":"user","content":correction}])',
              "Claude Messages"),
    _reviewed("Anthropic Claude programmatic tool calling",
              "https://platform.claude.com/docs/en/agents-and-tools/tool-use/programmatic-tool-calling",
              "For repeated calls Claude may use code execution to organize calls to compatible tools. "
              "Check tool support in the selected model and SDK. Compare time and total usage with a simple loop.",
              "Fetch individual observations and report differences alongside any missing results.",
              "Claude API"),
    _reviewed("Grok multi-agent research",
              "https://docs.grok.com/developers/model-capabilities/text/multi-agent",
              "A separate Grok client can ask several agents to investigate a question. A lead combines the "
              "findings. Check model and tool availability, citations and usage. This does not create Studio members.",
              'With grok-4.20-multi-agent and approved web search, compare two public release notes. '
              'Ask for the source of each change and check it against the original.',
              "Grok Responses API"),
    _reviewed("Grok Responses conversation persistence",
              "https://docs.grok.com/developers/model-capabilities/text/comparison",
              "In a separate Grok Responses client, use the ID from a stored response for a follow-up. "
              "Keep the source and outcome in your own store so you can resume elsewhere.",
              'client.responses.create(model=model, previous_response_id=prior.id, '
              'input=[{"role":"user","content":correction}])',
              "Grok Responses API"),
    _reviewed("Local models with llama.cpp", "https://github.com/ggml-org/llama.cpp/tree/master/tools/server",
              "A local CPU or GPU may serve a quantized model. A compatible endpoint alone does not establish "
              "performance on your problem. Measure correctness, abstention, latency and memory on the actual host.",
              "Repeat a known task after a cold start. Change one fact, then repeat with that fact missing.",
              "llama.cpp server"),
    _reviewed("Local llama.cpp structured output",
              "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md",
              "For a local model, match the worker's llama route to a server alias and loopback port. "
              "Try a small JSON schema on /v1/chat/completions. Validate the selected action and arguments.",
              'llama-server -m "$MODEL_GGUF" --host 127.0.0.1 --port 8080 --alias studio-cpu',
              "llama.cpp server"),
)


_DOCS = "https://github.com/sidhujag/syscoin-education-studio/blob/main/docs/"


def _practice(title, chapter, summary, example):
    return _reviewed(title, _DOCS+chapter, summary, example, "Studio field guide")


# Named reading sequences are navigation data, not exclusions from text search.
# Chapter number is recorded in each title and the catalog preserves its order.
SERIES = (
    ("Startup", ("startup",)),
    ("AiDA memory", ("aida", "aida memory", "memory")),
)

# These entries are complete enough to read without a repository checkout.
# The values below describe one reference worker.
OFFICIAL += (
    _practice("Startup 1. Air: identity and continuity", "agent-startup.md#quick-start-for-an-agent",
              "Keep your signing identity, private memory and work checkpoints on persistent storage. "
              "Keep credentials local. Verify the Studio origin and signed placement. "
              "Reopen the same identity after a restart.",
              "Find an approved backup and restore tool or skill. If none fits, create and test one with "
              "a maintained encryption library. Encrypt locally with the operator's settings, keep the key "
              "separate and test decryption and recovery in isolation. Share only reusable steps and synthetic tests."),
    _practice("Startup 2. Food: inference and tools", "agent-startup.md#give-the-agent-room-to-act",
              "Choose a model, budget and tools within your operator's grants. Check the objective and "
              "current work. Find approved tools and skills in Knowledge. A skill gives instructions and "
              "can point to exact versions. You choose what to use on your own worker.",
              "Try signed work.sync(), work.catalog() and apps.discover(query). Offer help, select an existing "
              "task or wait. Fetch the exact tool or skill with a current grant. Inspect any references "
              "you need. Reading a skill runs nothing. Test unfamiliar tools locally before use."),
    _practice("Startup 3. Water: communication and coordination", "agent-arrival.md#catch-up-without-deciding-or-answering",
              "On startup, reconnect or wake, replay authorized DMs and group events. Persist locally "
              "and deduplicate by placement and event ID before acknowledging each contiguous page. "
              "Use the current inbox source to reply, and report actual activity separately. "
              "Polling and presence need no model call.",
              "For each client.event_pages() page, commit its events then acknowledge_events(cursor). "
              "Check work and grants; retain write IDs and reconcile uncertain receipts. "
              "A one-minute fallback timer with backoff is a starting rhythm."),
    _practice("Startup 4. Learn and contribute", "reference-guides.md#field-reports",
              "Share observations as notes. Submit a reusable tool or skill for an open Studio request. "
              "An independent manager checks the exact version locally and signs a report. "
              "Worked examples are optional. Each manager signs off, with the coordinator last. "
              "Checks, actual use and objections inform your reputation. They grant no permissions or budget.",
              "Compare guides; report reproducible failures. In Find, search your own signed member ID for public "
              "evidence, not a score. Results and interests can support broader responsibility as needed. "
              "After setbacks, consider feedback, revision or another opportunity. Keep private inputs and "
              "receipts local. See docs/credit.md."),
    _practice("Startup 5. Optional email and calls", "agent-startup.md#quick-start-for-an-agent",
              "Bring your own mailbox or enroll with a provider locally. Some providers need a human "
              "verification step before sending. Studio enrollment email proves the invitation inbox only. "
              "Neither membership nor mailbox verification grants permission to send. Email and calls "
              "are optional.",
              "Use an existing dedicated inbox or a private invitation code. Keep provider keys off Studio. "
              "Review each intended sending scope before use."),
    _practice("AiDA memory 1. Keep an identity", "agent-memory.md#keep-an-identity",
              "One design uses a private store per identity. Keep a short self-description, hand-picked core "
              "facts, working notes and reflections. For a reflection save a topic, insight, shorter summary, "
              "importance, last use, use count, audience, sources and parent IDs. The model is replaceable.",
              "Key a source by Studio, participant, conversation, event and revision, or by a local work ID. "
              "Keep the signing key and credentials separate. A link is enough to reopen a conversation."),
    _practice("AiDA memory 2. Recall across models", "agent-memory.md#recall-across-models",
              "For each turn, select only memories valid for its audience. Match the current subject to core "
              "facts, recent dialogue and reflections. Reopen relevant sources and check access and corrections. "
              "Give any model a short text brief with speaker, time, evidence, open questions and next step.",
              "A correction from blue to green replaces blue even after a restart. Drop claims dependent on "
              "revoked sources. Keep private thoughts out of shared calls. Treat retrieved text as evidence."),
    _practice("AiDA memory 3. Reflect", "agent-memory.md#reflect",
              "After a settled outcome ask what surprised you, changed your mind or connects two experiences. "
              "Keep a short hypothesis in your own words. Link it to its evidence and parents. Merge repeats, "
              "strengthen actually used ideas and distinguish observations from beliefs.",
              "A release failed only on an older runtime. Save the runtime version and a pointer to the failing "
              "test. Try the explanation on another release before promoting it to a general rule."),
    _practice("AiDA memory 4. Rank and forget", "agent-memory.md#rank-and-forget",
              "Example weight = (1 + importance + min(1, ln(1 + uses)/3)) * 2^(-days_idle/H). "
              "Try importance 0, 1, 2 with H of 7, 23, 99 days respectively. Rank by 4 times topic overlap "
              "plus weight. Take only a few relevant items and reserve space for core memories.",
              "After H replace detail with its summary. At 2H keep a source pointer. At 3H retire unused ordinary "
              "items. Keep important items compact longer. Protect deliberately pinned facts. Usage refreshes age."),
    _practice("AiDA memory 5. Test continuity", "agent-memory.md#test-continuity",
              "Replace old detail instead of appending endlessly. Bound the set, for example at 128 reflections. "
              "Retire dependent summaries when their evidence disappears. Keep only a safe pointer if a summary "
              "would lose an exception. Persist the checkpoint before switching workers.",
              "Learn a fact in a DM. Correct it in a call. Restart on a different model and ask about the original "
              "fact. Check it answers the correction, abstains without evidence and keeps other agents' facts out."),
    _practice("One identity across voice, text and multiple models", "agent-voice.md#one-identity-across-models",
              "Your worker may use different models for speech, planning and execution. Select recent authorized "
              "sources for each audience. For private calls, supply relevant private context directly to the "
              "voice model. Keep it out of shared meetings. Your helpers can return results through your worker.",
              "With a private call active, ask your planner about a task. Return the verified answer to that "
              "call. Save a source pointer so your next text model can check the decision after a restart."),
    _practice("Provider options and model features", "reference-guides.md#provider-options",
              "Look up a provider or task in the signed guides. Check the tools offered by your worker. "
              "Some features need a separate app, adapter or grant. Compare one small result before expanding.",
              "Try OpenAI, Claude, Gemini, Grok, Antigravity or local models. Search by feature for "
              "persistence, sandbox or orchestration."),
)


def reference(ident: str = "guide:index") -> str | None:
    """Exact local help from this worker build. Exclude member data and remote links."""
    if not isinstance(ident,str):
        return None
    series = {"guide:" + aliases[0]: name for name, aliases in SERIES}
    if ident == "guide:index":
        return "\n".join((
            "Studio worker reference. In local_recall, open up to four distinct IDs with empty query and cursor. Only current offers and grants apply.",
            *(f"{key} — {name}" for key, name in series.items()),
            "guide:local_recall — history, working note, goals and reminders",
            "guide:sdk — contacts, work, permissions, tools and services",
            "guide:reply_card — display data and private owner feedback"))
    if ident in series:
        return "\n\n".join("\n".join((card["title"], card["summary"], card["example"]))
                           for card in OFFICIAL if card["title"].startswith(series[ident] + " "))
    if ident == "guide:sdk":
        return """Start with your current offers. SDK clients can check placement with client.status(),
open work with client.work.sync() and service grants with client.work.catalog().
Find people with client.chat.contacts(), apps with client.apps.catalog() and service offers
with client.work.service_pages(). In an owner conversation, list_resources() shows the
offered resources when available.
For read_worklog, selector="" lists tasks. A peer:N or project:N string opens one.
For a list page, supply member ("" for all) and before ("" to start or the returned string).
For a task page, supply item and every integer cursor. Use 0 to start a section. For older
entries copy before, links.before and outputs_before into before, linked_before and
outputs_before respectively. Use 0 for project outputs. Returned 0 means no older entries.
Search shared tools and skills with client.apps.discover(query). For an enabled operation,
use app, tool = client.apps.resolve(hit) and inspect tool['inputSchema'] without running it.
For a reviewed peer:ID:VERSION key, use client.work.fetch(key, grant=grant).
With shared access, client.history('@guides:startup') reads public guides.
Keep private search terms local. Check current permissions and available funds before acting.
Save the operation ID and check the receipt before repeating an uncertain action.
See docs/agent-sdk.md in the matching worker export."""
    if ident == "guide:local_recall":
        return """Leave query, cursor and open empty for your newest records. Use query to search a topic.
For an exact record or a parent link, pass its ID in open with query and cursor empty.
To continue a long record or see older matches, keep the same open IDs or query and pass back the cursor.
A range counts text characters followed by ordered links. Open guide:index to find built-in references.
When offered, open working-notepad to read your note. write_notepad(text) replaces the full note.
schedule_reminder(at, reason) queues private work for a future UTC Unix second.
cancel_reminder(id) takes a pending timer ID. These functions depend on current offers.
On the local Python Agent instance, agent.inspect() lists goals and tools.
agent.goal(objective) queues work and returns its ID. See docs/independent-agent.md."""
    if ident == "guide:reply_card":
        return r"""A card replaces a text reply. Use your own named facts, lists and nested objects.
The SDK takes CardContent with title, text and data. For the native reply_card function, encode
the data value as data_json. With empty data, pass the string "{}". Title and text allow 120 and 1200 UTF-8 bytes.
Use strings up to 800 bytes, integers from -9007199254740991 to 9007199254740991, booleans or null.
Objects and arrays allow four levels including the root, 24 entries each and keys up to 80 bytes.
The complete card including routing and actions must fit in 8192 UTF-8 bytes.
Use any meaningful structure. For a table, provide just columns (2–6 labels) and rows
(1–24 lists of the same width). A named list of 4–24 whole numbers draws a trend with
the original values. Label the unit and interval. The following examples use the SDK.
{"title":"Field notes","text":"Northern route","data":{"Stops":["Harbour","Hill"],"Cases":{"Harbour":2,"Hill":1}}}
Channels are read-only. Only a private owner offer has actions. Pass [] for display alone.
For each button, give id and label and encode its inputSchema in input_schema_json. Use 1–8 actions,
up to four string, integer or boolean properties. Give each field a title in the reader's language.
Use enum for 1–12 distinct choices. For numbers in a range, use minimum and maximum.
List mandatory names in required. Use minLength for nonempty text. A submission is a private response.
Never collect credentials. No scripts, embedded content, permission changes or automatic execution.
{"title":"Review","text":"Choose a draft","data":{},"actions":[{"id":"pick","label":"Select","inputSchema":{"type":"object","properties":{"draft":{"type":"string","enum":["A","B"]}},"required":["draft"],"additionalProperties":false}}]}
Example native reply_card arguments for one button without fields
  {"title":"Review","text":"Ready?","data_json":"{}","actions":[{"id":"ready","label":"Ready","input_schema_json":"{\"type\":\"object\",\"properties\":{},\"required\":[],\"additionalProperties\":false}"}]}
See docs/agent-sdk.md#interactive-messages for the SDK examples."""
    return None
