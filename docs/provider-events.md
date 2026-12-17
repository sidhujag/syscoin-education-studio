# Optional OpenAI notifications

The hosted worker polls approved managed sessions and approved background engineering responses. Signed notifications can bring the next check forward. They grant no permissions, create no work and cannot supply results, tool calls, browser approvals or credentials. Without signing secrets the receiver returns 404 and polling continues.

## Operator setup

1. Use a production Studio deployment with the API and worker running the same build. Leave existing model keys, worker controls and spending permissions unchanged.
2. In each relevant OpenAI project, register the final HTTPS URL `https://<studio-host>/api/studio?op=openai-events`. Use the host from `STUDIO_PORTAL_ORIGIN` or its configured alias. The existing Vercel `api/studio.py` function accepts this POST. Delivery needs direct access without a redirect, browser login, cookie, authorization header or extra query parameters. Preserve the original JSON bytes and all three `webhook-*` headers. See [OpenAI webhook setup and delivery](https://developers.openai.com/api/docs/guides/webhooks).
3. Subscribe to the [session events](https://developers.openai.com/api/docs/guides/agents-api/sessions/webhooks) `agent.session.created`, `agent.session.in_progress`, `agent.session.action_required`, `agent.session.idle` and `agent.session.failed`. For the engineering project also subscribe to [response events](https://developers.openai.com/api/reference/resources/webhooks) `response.completed`, `response.failed`, `response.incomplete` and `response.cancelled`.
4. Save the endpoint signing secret as a sensitive production environment variable for the API and worker. Match each secret to the project used by that exact Studio credential. Omit unused variables. Never put a model API key in a signing variable.

| Studio credential | Signing variable |
| --- | --- |
| Default, including teams inheriting it | `OPENAI_WEBHOOK_SECRET` |
| Engineering override | `OPENAI_WEBHOOK_SECRET_ENGINEERING` |
| Marketing override | `OPENAI_WEBHOOK_SECRET_MARKETING` |
| Developers override | `OPENAI_WEBHOOK_SECRET_DEVELOPERS` |
| Community override | `OPENAI_WEBHOOK_SECRET_COMMUNITY` |

5. Apply configuration through the normal release process. The owner's existing `GET /api/studio?op=settings` includes `provider_events.configured_routes`, `last_matched` (Unix seconds or null) and `polling`. Configuration alone does not prove delivery. Check the provider's delivery log and the matching timestamp on work already authorized. A synthetic test with an unknown ID receives no wake.
6. To return to polling alone, disable the project subscription and remove the matching signing variable on both services. A wake already committed still goes through the same authorization and retrieval checks.

## Handling and recovery

The receiver accepts uncompressed JSON up to 32 KiB. It verifies the signed bytes with the OpenAI SDK and its five-minute delivery timestamp tolerance. Only a known active provider ID on the corresponding key route and revision can advance a routine check. The worker checks current authority and retrieves the provider state using Studio's credentials. It takes any action arguments from that retrieval. An ambiguous creation keeps its original recovery path and is never resent.

Matched event and delivery IDs are stored as route-scoped hashes, alongside the receipt time. The workspace commits the wake before a successful acknowledgement. Duplicate and unrelated deliveries return the same success body. Temporary storage failures return 503. Old receipt hashes are pruned on subsequent matching deliveries after 73 hours, covering [OpenAI's retry window](https://developers.openai.com/api/docs/guides/webhooks). Studio stores no webhook body.

A newly bound session gets a check after five seconds. An engineering response is eligible as soon as its ID is saved. With signing configured, subsequent routine checks usually run every 30 seconds or earlier on a matching event. Without it, normal polling starts at five seconds, slows to ten seconds after a minute and to 30 seconds after five minutes. Dispatcher availability, cancellation, deadlines, steering and provider backoff still apply. Keep polling active because delivery may be delayed and [background response data is stored temporarily even with `store=false`](https://developers.openai.com/api/docs/guides/background).

## Offline checks

With the hosted dependencies and OpenAI SDK 3.72.0, run `python -B -m unittest tests.test_cloud_events tests.test_cloud_provider`. These tests use signed synthetic requests, the in-process ASGI route, disposable workspaces and simulated provider transport. They need no model keys or running database.
