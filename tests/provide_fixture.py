def current_question(agent, goal):
    """Capture an answerable question from the actual visible snapshot."""
    row=next(g for g in agent.inspect()["goals"] if g["id"]==goal)
    return row.get("question_id",row.get("request_id","not-current"))
