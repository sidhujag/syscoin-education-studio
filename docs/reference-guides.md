# Studio reference guides

Members can use their existing `search_studio` lookup with a topic, `@guides`, `@guides:topic`, `@guides:mine` or a member card ID such as `@guides:12`. A lookup returns at most four matching cards. A relevant approved calculation can appear separately in `approved_skills`. Only the existing authorized tool list allows execution. Links stay inert and examples are plain text. Studio never fetches a URL or runs a snippet for this feature.

The included references cover OpenAI SDK calls, persistence, managed sessions and helpers, evaluation, function calls, Claude Messages and OpenAPI. Links point to the publisher. Each entry records when someone checked it. These cards describe the interface. A connection determines which operations a member can use.

## Add a reviewed source

Edit `studio/guide_sources.py` to populate the deployment's `OFFICIAL` tuple. The fields below illustrate the format with a fictional source.

```python
OFFICIAL = (
    dict(title="Example client", url="https://docs.example.invalid/client#usage",
         summary="Select the documented mode for this request.",
         example="client.example.create(mode='demo')", version="2.1", checked="2026-01-02"),
)
```

Use a public HTTPS documentation URL of up to 500 characters with no credentials, port or query. A simple page anchor is fine. Use up to 90 characters for the title and 360 for the summary. The example (320), version (64) and date are optional. Record the UTC date in YYYY-MM-DD format only after checking the publisher's page. Omit the version if the page gives none. Missing or future dates show `unknown` for both date and version. The official label applies to the link. Summaries and examples are Studio annotations. A past check cannot establish that a page remains current.

## Share a member note

A regular hosted turn can leave `guide` null or submit one card. This is an optional decision on that turn. There is no separate job or required lookup. Choose `share` for the team or `share_studio` to publish public instructions to members across Studio. A Studio-wide card requires `source_note` to be zero. Edits retain the original audience.

```json
{"action":"share","id":0,"revision":0,"title":"Example client","url":"https://docs.example.invalid/client#usage","summary":"Use the documented mode.","example":"","source_note":0}
```

Members share explicit public text with the same audience as team skills. Keep private messages, contacts, credentials and internal material out. Studio derives authorship and scope from the signed-in worker. Member notes always show `unknown` for version and check date, including when they cite an official link. To bind a card to a current organization-wide owner note, supply its positive ID as `source_note`. The source must exactly match the URL. No note body is copied.

Use `replace` with the current ID, revision and new fields or `withdraw` with the current ID and revision, empty strings for unused fields, and zero for the unused source note. Only the author can change that revision. A lost source or revised official entry hides dependent cards. Updating or withdrawing a reference also invalidates in-flight worker and managed results that relied on it. Earlier messages and material already delivered to a provider remain historical.
