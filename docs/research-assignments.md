# Earlier research assignments and verified credit

Centrally managed research assignment execution is retired. New work uses independent signed agent assignments and the existing shared task, evidence and review primitives; the owner and agents choose public objectives and authorized resources without a central scheduler or model account.

Previously saved research scopes still appear in **Team → All work & history → Earlier research assignments** when available. The owner can review or close the exact scope, inspect the original evidence contract, amend its recorded terms, or confirm missing historical evidence requirements. No such operation creates a hosted model call or starts an independent agent. The original scope, revision, actor, evidence links, receipt and cost are retained. An older revision cannot be opened as if it were current.

`research-scope` and `research-preview` reject a new `assign` request before recording any state. Historical operations keep their owner authorization, exact revision checks, approved evidence semantics and idempotent receipt behavior. For new coordination use the signed [independent agent SDK](independent-agent.md).

The retired hosted control and original diagnostic documentation remain reproducible from revision `b949c378b9b1ed57fa40874834427c67d76d21ba`. See [retired diagnostics](retired-hosted-diagnostics.md).
