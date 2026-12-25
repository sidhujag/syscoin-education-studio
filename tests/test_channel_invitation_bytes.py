"""Current signed invitation pages keep complete audiences within the wire budget."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_store, org_agent_chat as chat, org_people
from tests import test_agent_chat as fixtures


class Pages:
    def setUp(self):
        f = self.f = self.fixture()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def invitation(self, number, people=0, *, pad=0):
        f=self.f
        room=f.ada.chat.create(f"Invitation reading {number}",operation=f"room-{number}")["group_id"]
        with f.team.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=?",(room,)).fetchone()[0]
            for i in range(people):
                # Long multilingual labels exercise UTF-8 (not character count).
                suffix="研"*13+"AB" if pad and i<2 else ""
                if pad==83 and i==0:
                    suffix+="C"
                result=org_people.change(db,f.team.now,dict(action="add",group_id=room,revision=revision,
                    name=f"Élodie María 大學 Research Participant {i}"+suffix,
                    email=f"reader{i}@example.org"),owner="owner@example.org")
                revision=result["revision"]
        return f.invite(room,f.ada,f.bob,f"invite-{number}")["invitation"]

    def read(self, before=0, *, sizes=None):
        if sizes is None:
            sizes=[]
        def measure(value):
            encoded=agent_store.encode(value)
            fields={"id","from_member","expires","channel"}
            if isinstance(value,dict) and set(value)==fields:
                sizes.append(len(encoded.encode()))
            elif isinstance(value,list) and value and isinstance(value[0],dict) and set(value[0])==fields:
                sizes.append(len(encoded.encode()))
            return encoded
        with patch.object(chat,"encode",side_effect=measure):
            page=self.f.bob.chat.invitations(before=before)
        return page,sizes

    def test_real_rich_pages_serialize_each_complete_invitation_once(self):
        expected=[self.invitation(0)]
        small,small_sizes=self.read()
        self.assertEqual([i["id"] for i in small["items"]],expected)
        self.assertEqual(len(small_sizes),1)
        expected.extend(self.invitation(n,35) for n in range(1,23))
        before=0
        pages,work=[],[]
        while True:
            page,sizes=self.read(before)
            pages.append(page)
            delivered=len(agent_store.encode(page["items"]).encode())
            self.assertLessEqual(delivered,54000)
            work.append((delivered,sum(sizes)))
            if not page["before"]:
                break
            self.assertEqual(page["before"],page["items"][-1]["id"])
            before=page["before"]
        self.assertEqual([i["id"] for page in pages for i in page["items"]],list(reversed(expected)))
        self.assertGreater(len(pages),1)
        self.assertLess(len(pages[0]["items"]),20,"wire limit must bind before the count limit")
        for page,next_page in zip(pages,pages[1:]):
            self.assertGreater(len(agent_store.encode([*page["items"],next_page["items"][0]]).encode()),54000)
        self.assertEqual(len(pages[0]["items"][0]["channel"]["people"]),35)
        print("INVITATION_JSON_BYTES",work,flush=True)
        for delivered,encoded in work:
            # One additional complete preview may be measured at the boundary.
            self.assertLessEqual(encoded,delivered+6000)

    def test_count_cursor_keeps_the_exact_lookahead(self):
        expected=[self.invitation(n) for n in range(21)]
        page,sizes=self.read()
        self.assertEqual([i["id"] for i in page["items"]],list(reversed(expected[1:])))
        self.assertEqual(page["before"],expected[1])
        older,_=self.read(page["before"])
        self.assertEqual([i["id"] for i in older["items"]],[expected[0]])
        self.assertEqual(older["before"],0)
        # The valid twenty-first row is a lookahead, not another serialization.
        self.assertEqual(len(sizes),20)
        self.assertLessEqual(sum(sizes),len(agent_store.encode(page["items"]).encode()))

    def test_exact_54000_utf8_bytes_and_older_cursor(self):
        # The current owner writer supports this dense synthetic audience. Its
        # padding makes the compact invitation array exactly 54,000 bytes.
        exact=self.invitation(0,516,pad=82)
        page,_=self.read()
        self.assertEqual([i["id"] for i in page["items"]],[exact])
        self.assertEqual(len(agent_store.encode(page["items"]).encode()),54000)
        self.assertEqual(page["before"],0)
        new=self.invitation(1)
        first,_=self.read()
        self.assertEqual([i["id"] for i in first["items"]],[new])
        self.assertEqual(first["before"],new)
        older,_=self.read(first["before"])
        self.assertEqual(older,page)

    def test_over_54000_by_one_retains_the_existing_conflict(self):
        self.invitation(0,516,pad=83)
        sizes=[]
        with self.assertRaisesRegex(ValueError,"Choose a smaller channel audience"):
            self.read(sizes=sizes)
        # The old list encoder includes [] and the incremental one adapts
        # the same complete item size. Neither may return a partial audience.
        self.assertEqual(len(sizes),1)
        self.assertIn(sizes[0],(53999,54001))


class SQLite(Pages,TestCase):
    fixture=fixtures.Channels


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use an isolated PostgreSQL workspace.")
class Postgres(Pages,TestCase):
    fixture=fixtures.PostgresChannels
