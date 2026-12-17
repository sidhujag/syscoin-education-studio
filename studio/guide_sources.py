"""Deployment-maintained official references for search_studio. See docs/reference-guides.md."""

_BASE = "https://developers.openai.com/api/"


def _entry(title, url, summary, example, version="OpenAI API"):
    return dict(title=title, url=url, summary=summary, example=example,
                version=version, checked="2026-12-17")


# Public pointers and small examples, loaded only on a relevant lookup.
# An example describes a provider interface. Actual operations are advertised separately.
OFFICIAL = (
    _entry("OpenAI SDK and Responses API", _BASE+"docs/quickstart",
           "Choose a model and pass the prompt as input. For an isolated question use a short prompt. "
           "Studio handles authentication for connected services.",
           "client.responses.create(model=model, input=prompt)"),
    _entry("Persistent reasoning and persistence", _BASE+"docs/guides/persistent-reasoning",
           "For a long Responses investigation, supply the hosted clock and a 24h deadline. "
           "Omit reasoning effort. A deadline bounds the run and does not guarantee completion.",
           'client.responses.create(model=model, input=prompt, tools=[{"type":"clock"}], '
           'reasoning={"experimental":{"persistent":{"deadline":"24h"}}})'),
    _entry("Managed agent sessions", _BASE+"docs/guides/agents-api/sessions",
           "Start a session with instructions and input. Continue an existing task in the matching session. "
           "Studio keeps the durable member record across conversations.",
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
