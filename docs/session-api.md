# Checking your managed work

## Find your Studio task

Use `search_studio` with `@tasks` to see up to eight of your recent assignments, active first. Use `@tasks:12` for your own task 12, including an older assignment. These are Studio task numbers. The lookup stays inside Studio and runs through the ordinary search tool, including on a managed assignment without helpers.

Each receipt includes the task number, type, creation time, status, spending and helper limits. Reported spending in USD cents and helpers used stay unknown while a receipt is pending. A task number grants no access to another person's work. Withdrawn results and out-of-scope projects are omitted. Shared Meet calls and simulated readers cannot use this lookup.

## Inspect this session

The parent on a helper-enabled managed assignment can use `openai_request` to check progress. A normal reply or a task with no helpers needs no extra tool or request. Keep the original assignment's spending limit and time window in mind. Use the helper's returned evidence to assess the work. An active helper can be idle, and a completed turn alone says nothing about quality.

The following input lists the current parent turn and every GET path this tool accepts for this session. The catalog is generated from the same route definitions as the request parser. Studio uses the session already retrieved for this action and never lists project sessions.

```json
{"method":"GET","path":"/v1/agents/sessions/$SESSION_ID"}
```

Ask for the current helper list with this tool input.

```json
{"method":"GET","path":"/v1/agents/sessions/$SESSION_ID/subagents"}
```

Use an ID from the returned list to inspect one helper. If the complete list contains exactly one direct helper, this shorthand also works.

```json
{"method":"GET","path":"/v1/agents/sessions/$SESSION_ID/subagents/$SUBAGENT_ID"}
```

Studio fills in the current session. The worker uses the existing authorized SDK client and the SDK adds the [Agents beta header](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/subresources/subagents/methods/retrieve). The member never supplies or receives a key. Use a relative API path and exactly the two fields above. URLs, query strings, headers, request bodies and writes are unsupported.

## Supported reads

For the parent, append the suffix to `/v1/agents/sessions/$SESSION_ID`. For a [direct helper](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/subresources/subagents/methods/list), append it to `/v1/agents/sessions/$SESSION_ID/subagents/<id>`. Use the ID from the list. The [individual helper](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/subresources/subagents/methods/retrieve) shows its status and available opening and closing times. The current parent turn ID also works directly.

| Suffix | What Studio returns |
| --- | --- |
| `/turns` | [Recent turns](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/subresources/subagents/subresources/turns/methods/list) with IDs, statuses and available creation, start and completion times |
| `/turns/<turn_id>` | [One listed turn](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/subresources/subagents/subresources/turns/methods/retrieve) with the same fields |
| `/items` | [Recent items](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/subresources/subagents/subresources/items/methods/list) with final message and tool metadata |
| `/turns/<turn_id>/items` | The same metadata for just that turn |

An assistant final needs a completed turn and a completed message. Only its message ID, turn ID and status appear. Web searches and command executions show their IDs and statuses. A completed command can have a reported exit code. Missing codes remain unknown. The parent can also see its function result IDs, call IDs and statuses. Neither tool execution nor a final message verifies that the assignment succeeded.

Times use Unix seconds. Each activity list is one page of at most eight records, newest first. A true `has_more` means the window may omit earlier records. A missing entry or an unconfirmed read cannot establish that a helper failed or finished. No helper setup, raw message text, reasoning, files, tool output or provider error details are returned.

## Limits and replay

Studio checks the [requesting parent turn](https://developers.openai.com/api/reference/resources/beta/subresources/agents/subresources/sessions/subresources/turns/methods/retrieve) and direct helper membership. OpenAI's [multi-agent guide](https://developers.openai.com/api/docs/guides/agents-api/multi-agent) describes the parent and helper distinction. The tool allows eight reads per assignment and up to four calls in a batch containing a read. A single tool call may require multiple bounded SDK requests to check ownership and current activity. No paging loop runs.

The worker checks the current member, session, authorization, lease, budget, Stop and backoff around reads. The workspace remains unlocked during SDK calls. A duplicate tool call can reuse only the same request and its saved metadata under the same assignment. An uncertain read consumes one allowance slot and stays unconfirmed. Retrying delivery of a saved result uses the original event key and does not repeat the helper lookup.
