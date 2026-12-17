"""Synthetic worker and mocked HTTP checks for repeated private chat excerpts."""

import json
from unittest import TestCase

from studio import cloud_provider, org_chat, org_store as store
from tests import test_cloud_context as wire, test_cloud_provider as http


QUESTION = ("My favorite color for the Orchid poster is vermilion. Keep it warm and use the lighter "
            "shade for all supporting illustrations throughout the guide.")
ANSWER = ("I have recorded vermilion for the Orchid poster. I will check contrast and keep the "
          "supporting illustrations in the lighter shade.")


def packet():
    return dict(you=dict(id="coordinator"),
        messages=[dict(id=30, sender="owner", kind="message", body=QUESTION)],
        private_dialogue=[dict(ref="dm:7", speaker="owner", kind="correction", replaces="dm:2", text=QUESTION)],
        earlier_owner_messages=[dict(id=7, kind="message", created_at=70, title="Color", body=QUESTION)],
        direct_history=[dict(id=9, sender="coordinator", recipient="owner", created_at=71, body=ANSWER)],
        earlier_studio=[dict(at=70, sender="owner", via="Studio", text=QUESTION),
                        dict(at=71, sender="you", via="Studio", text=ANSWER)],
        last_moves=[dict(kind="progress", peer_id=None, created_at=71, body=ANSWER)])


class ChatProjection(TestCase):
    def test_only_repeated_text_changes_and_every_reference_points_directly_to_a_literal(self):
        original = packet()
        compact = cloud_provider._chat_history(original)
        expected = packet()
        owner = {"same_text_as": "private_dialogue[ref=dm:7].text"}
        reply = {"same_text_as": "direct_history[id=9].body"}
        expected["earlier_owner_messages"][0]["body"] = owner
        expected["earlier_studio"][0]["text"] = owner
        expected["earlier_studio"][1]["text"] = reply
        expected["last_moves"][0]["body"] = reply
        self.assertEqual(compact, expected)
        self.assertEqual(original, packet())
        self.assertLess(len(cloud_provider._json(compact)), len(cloud_provider._json(original)))

    def test_no_guess_across_speakers_locations_ties_or_changed_text(self):
        c = packet()
        c["private_dialogue"][0]["ref"] = "voice:7"
        c["earlier_studio"][0]["via"] = "Studio call"
        c["earlier_studio"][1]["sender"] = "owner"
        c["last_moves"][0]["body"] += " "
        self.assertEqual(cloud_provider._chat_history(c), c)
        c = packet()
        c["private_dialogue"][0]["excerpt"] = True
        c["earlier_studio"][0]["at"] += 1
        c["direct_history"].append(dict(c["direct_history"][0], id=10))
        self.assertEqual(cloud_provider._chat_history(c), c)
        c["direct_history"] = [dict(c["direct_history"][0], recipient="marketing")]
        self.assertEqual(cloud_provider._chat_history(c), c)

    def test_plain_text_survives_in_mixed_and_shared_turns(self):
        for extra in (dict(group_request={}), dict(voice_request={}), dict(decision_request={}),
                      dict(group_chats=[dict(posts=[dict(body="Hi")])]), dict(simulation=True),
                      dict(messages=packet()["messages"] + [dict(sender="marketing", kind="handoff")])):
            c = dict(packet(), **extra)
            self.assertEqual(cloud_provider._chat_history(c), c)

    def test_image_and_continuation_reuse_the_same_input_and_routed_opt_out_works(self):
        from studio.cloud_media import Preview
        from studio.cloud_tools import Search
        h = http.HostedProvider()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.http.getresponse.side_effect = [http.reply(http.response()) for _ in range(4)]
        context = packet()
        for extra in (dict(lookup=True), dict(continuation=(Search("query", "call", []), []))):
            h.call(context=context, images=[Preview(30, 0, "image/png", b"example")], **extra)
            parts = json.loads(h.http.request.call_args.kwargs["body"])["input"][0]["content"]
            self.assertEqual(json.loads(parts[0]["text"]), cloud_provider._chat_history(packet()))
            self.assertEqual(parts[-1]["type"], "input_image")
        h.call(name="engineering_issue", context=context)
        self.assertEqual(wire.content(json.loads(h.http.request.call_args.kwargs["body"])), packet())
        h.provider = cloud_provider.Provider(h.key, compact_history=False).routed("studio", None)
        h.call(context=context)
        self.assertEqual(wire.content(json.loads(h.http.request.call_args.kwargs["body"])), packet())
        self.assertEqual(context, packet())

    def exchange(self):
        p = wire.Packet()
        self.addCleanup(p.doCleanups)
        p.setUp()
        f = p.f
        with store.database(f.path, write=True) as db:
            q = store.event(db, f.now-2, "owner", "message", "Color", QUESTION, peer="coordinator")
            r = store.event(db, f.now-1, "coordinator", "progress", "Answer", ANSWER)
            org_chat.answer(db, "coordinator", r, [dict(id=q, body=QUESTION)])
            latest = store.event(db, f.now, "owner", "message", "Reply", "Can we use these Orchid colors?",
                                 peer="coordinator", notify=True, reply_to=r)
        return p, q, r, latest

    def test_hosted_lookup_preserves_full_quote_and_binds_only_the_new_question(self):
        p, q, r, latest = self.exchange()
        p.lookup = f"@dialogue:dm:{q}"
        c = wire.content(p.turn(question=""))
        first, second = p.packets
        self.assertEqual(first["input"][:2], second["input"][:2])
        self.assertEqual(c["earlier_owner_messages"][0]["body"], {"same_text_as":f"private_dialogue[ref=dm:{q}].text"})
        self.assertEqual(c["last_moves"][0]["body"], {"same_text_as":f"direct_history[id={r}].body"})
        self.assertEqual(c["messages"][0]["answers"], dict(id=r, title="Answer", body=ANSWER))
        self.assertEqual(json.loads(second["input"][-1]["output"])["dialogue"][0]["text"], QUESTION)
        self.assertEqual([row[0] for row in p.f.rows("SELECT message FROM org_chat_answers ORDER BY report")], [q, latest])

    def test_correction_in_flight_still_interrupts_answer_and_leaves_the_question_open(self):
        p, q, _, latest = self.exchange()
        p.during = lambda: p.f.ask("coordinator", "Actually my favorite Orchid poster color is lavender now.")
        self.assertTrue(p.f.tick())
        first, = p.packets
        self.assertIn("same_text_as", wire.content(first)["earlier_owner_messages"][0]["body"])
        self.assertEqual(tuple(p.f.one("SELECT status,charged FROM org_turns")), ("interrupted", 1))
        self.assertEqual(p.f.one("SELECT message FROM org_chat_answers")[0], q)
        self.assertEqual(p.f.one("SELECT unread FROM org_events WHERE id=?", latest)[0], 1)
