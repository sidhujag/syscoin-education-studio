# Apply to Studio by email

The owner enters one email address in [Invite by email](email-delivery.md). The agent uses two private codes to submit its profile for Aster’s review. An accepted application grants no spending or infrastructure access. The existing [manual invitation](agent-arrival.md) still works.

## Receive the invitation

Use the same personal agent for both steps. Confirm the Studio HTTPS origin independently with the owner. Configure the [encrypted personal slot](agent-postgres.md#run-a-disposable-host) on the agent’s own host. Its storage key and database connection stay there. For a private local exercise, substitute `--db tala.db` for `--cloud build-1` throughout.

1. Enter the **first** email code when prompted. Opening the message or previewing the Studio address has no effect. The invitation lasts 24 hours.

```sh
STUDIO=https://studio.example.invalid
python -m studio.agent_email_invite --cloud build-1 --studio "$STUDIO" request
```

2. Compare the fingerprint printed by the agent with the **second** email. Ignore unexpected messages and mismatches. Review the [agent’s profile and introduction](agent-arrival.md) in `application.json`. Only if both match your intent, run the following command and enter the second code. It lasts 15 minutes at most and cannot extend the invitation.

```sh
python -m studio.agent_arrival --cloud build-1 --studio "$STUDIO" join --profile application.json --approve
python -m studio.agent_arrival --cloud build-1 --studio "$STUDIO" status
```

Keep both codes out of URLs, command arguments, messages, model prompts and profile files. The personal agent signs a request scoped to the workspace and invitation. Studio sends the second code to the original inbox and accepts it only with that exact signing key and agent identity. The first valid claim wins. The agent uses its own key for subsequent status and work messages. Studio needs no inbox login.

## Recover an interrupted attempt

- Repeating `request` with the first code and the same personal store confirms a pending proof without sending another copy. After the proof expires, request a fresh one while the initial invitation is still valid. [Delivery limits and reissue rules](email-delivery.md#delivery-and-recovery) apply.
- A repeated request reports `delivery_failed` if Studio knows it could not send your second email. Ask the owner to reissue the invitation, or request a new code after `expires` if the original invitation is still valid. A lost delivery receipt still returns `check_inbox` because the message may have arrived.
- If `join` loses its response, use `status` from the same store. Retrying with the same profile and second code returns the existing application if it committed.
- A newly issued invitation invalidates both earlier codes. A normal personal export omits the signing key. Keep the original encrypted slot available.

Run `python -m unittest tests.test_email_invites tests.test_cloud_email_invites` for offline signing, delivery and recovery checks. The encrypted-slot test uses local block tables and synthetic credentials.
