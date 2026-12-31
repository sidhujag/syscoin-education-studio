"""Context guard for retained private records."""


def private(context):
    return not any(k in context for k in (
        "decision_request","group_request","team_result","huddle","simulation",
        "reading_project","voice_request","voice_followup"))
