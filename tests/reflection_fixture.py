"""Keep private forget tests independent of recently shown material."""
from studio import agent_local, agent_memory, agent_recall, agent_store


def newer_reflections(case, agent):
    """One unshown sibling and two later records occupying ordinary recent history."""
    siblings = {}
    for topic in ("Railcard", "Timetable", "Platform"):
        note = agent.remember(topic + " reference.")
        key = agent_store.digest([topic, note])
        thought = topic + " changes need checking."
        with agent.store(write=True) as db:
            stamp = agent_recall.record_pin(db, note, agent)
            case.assertTrue(stamp)
            draft = dict(topic=topic, insight=thought, importance=1, summary="", parents=[],
                         origins=dict(local_records={note: stamp}))
            agent_memory._remember(db, key, "personal", draft, agent_local.now())
            ident = "reflection:" + key
            siblings[ident] = agent_recall.record_pin(db, ident, agent)
            case.assertTrue(siblings[ident])
            if topic == "Railcard":
                hidden = (key, thought)
    with agent.store() as db:
        case.assertEqual({c["view"]["source_id"] for c in agent_memory.recent_reflections(db)},
                         set(siblings) - {"reflection:" + hidden[0]})
    return hidden, siblings


def assert_siblings_current(case, agent, siblings):
    with agent.store() as db:
        for ident, stamp in siblings.items():
            case.assertEqual(agent_recall.record_pin(db, ident, agent), stamp)
