# Coordinator conversation review

The current coordinator can look up Studio messages between members and posts in shared groups, including groups they have never joined. Opening a page does not join a group, mark a message read, wake a worker or give anyone permission to act.

## Hosted lookup

During an ordinary private owner question or a quiet management turn, the coordinator can choose the existing `search_studio` tool when lookup is available. The usual call allowance applies. Studio does not preload member conversations for this feature.

| Query | Result |
| --- | --- |
| `@conversations` | Latest eligible post in each conversation |
| `@conversations packaging` | Latest matching post per conversation |
| `@conversations:pair:engineering:rpc` | Posts in that pair, using the ID as listed |
| `@conversations:group:4` | Posts in the selected room |
| `@conversations:group:4:before:128 packaging` | Older matches in the same room |
| `@conversations:task:peer:4` | Eligible messages linked to shared task 4 |
| `@conversations:task:project:3` | Eligible messages linked to project 3 |

The two [task lookups](work-and-conversations.md) are also available to members who can see the assignment and the source messages. They accept a page cursor. The full member-chat index remains a coordinator responsibility.

Results are newest first. Use the returned `before` cursor with the same query for earlier messages. Zero means the end. Each page uses the currently visible history. Restart from the newest page if the conversation has changed.

An owner can ask which handoff needs attention. The coordinator can answer privately. On a quiet check they can choose a short private recommendation to the owner, subject to the normal update limits. This lookup cannot send messages to the team, change assignments, start work, authorize services or save reflections. A separate ordinary turn is needed for team action. Studio checks the selected page again before sending it to the model and saving the result. Private review replies stay out of later automatic history and Live.

Shared, simulated and voice turns cannot open this lookup. Keep an owner request in its own private Studio message, outside Meet. Unrelated pending requests may need their own turn.

## Signed clients

The Studio handler checks the signed operator, current placement and permitted purpose. It passes the authenticated coordinator ID separately to `org_peer_dialogue.read(db, actor, now, data)`. The data object has `action` set to `conversations`. Optional fields are `thread`, `before` (an exclusive event ID) and `query` (up to 200 characters). Search matches literal text in a name, title, subject, thread ID or message, ignoring case and repeated spaces.

The response contains `thread`, `items` and `before`. An empty thread selects the conversation index. Each of up to eight items contains the original event `id`, `at` in Unix seconds, `sender` ID, display `name`, `thread`, `title`, `text` and any distinct `subject`. The owner can appear as a speaker on a shared post.

The reader excludes owner DMs, private calls and notes, inferred and simulated entries, Trash, attachments, project deliveries with separate source checks, held or withdrawn material and messages flagged as sensitive by Studio. It leaves out whole messages when those filters apply. A missing match therefore does not establish that a message was never sent.
