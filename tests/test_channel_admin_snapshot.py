"""A signed admin detail projects its current room once for pending invites."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_agent_chat as channels
from tests import test_agent_chat as fixture
from tests.independent_fixtures import place
from tests.native_signed_checks import measured, assert_read_only


class Snapshot:
    def test_exact_admin_room_and_invitation_checks(self):
        f = self.fixture()
        self.addCleanup(f.doCleanups)
        f.setUp()
        room = f.create()
        first = f.invite(room,f.ada,f.bob,"synthetic-bob")["invitation"]
        second = f.invite(room,f.ada,f.cam,"synthetic-cam")["invitation"]
        original = channels._read
        validator = channels._valid_invite
        measurements = []

        def compare(db, *args):
            def previous(*a, **kw):
                return validator(*a)

            def run(legacy):
                queries, work = [], []
                with (measured(db,work=work,sql=queries),
                      patch.object(channels,"_room",wraps=channels._room) as rooms,
                      patch.object(channels,"_members",wraps=channels._members) as members,
                      patch.object(channels,"_valid_invite",previous if legacy else validator)):
                    result = original(db,*args)
                assert_read_only(queries)
                return result, (rooms.call_count,members.call_count,len(queries),sum(work))

            old, baseline = run(True)
            result, current = run(False)
            self.assertEqual(result,old)
            self.assertEqual(current[:2],(1,1))
            self.assertLessEqual(current[2],baseline[2])
            measurements.append((baseline,current))
            return result

        def admin():
            with patch.object(channels,"_read",compare):
                return f.ada.chat.get(room)

        view = admin()
        self.assertTrue(view["admin"])
        self.assertEqual([i["id"] for i in view["invitations"]],[second,first])
        self.assertEqual(measurements[0][0][:2],(3,3))
        self.assertLess(measurements[0][1][2],measurements[0][0][2]-15)
        # A target-specific inbox still independently resolves the same exact
        # room and recipient. No author or eligible recipient is changed.
        self.assertEqual(f.bob.chat.invitations()["items"][0]["channel"]["audience"],view["audience"])
        self.assertRaises(ValueError,f.bob.chat.get,room)
        f.owner_group(room,"archive_group")
        self.assertEqual(admin()["invitations"],[])
        f.owner_group(room,"restore_group")
        self.assertEqual([i["id"] for i in admin()["invitations"]],[second,first])
        # A confirmed role move changes the original target grant. Old
        # invitations must not reappear even though the room is unchanged.
        offer=f.lead.work.placements()
        ids={r["name"]:r["application"] for r in offer["packet"]["applications"]}
        f.team.now+=1
        f.lead.work.place(offer,dict(partial=True,placements=[place(ids["Bob"],ids["Cam"],"community",role="Build investigator")]),
                          operation="synthetic-move")
        self.assertEqual([i["id"] for i in admin()["invitations"]],[second])
        self.assertFalse(f.bob.chat.invitations()["items"])
        # Joining invalidates the pending entry and cannot change the
        # original admin's exact already-confirmed group audience projection.
        invitation=f.cam.chat.invitations()["items"][0]
        f.cam.chat.accept(invitation,operation="synthetic-accept")
        accepted=admin()
        self.assertEqual(accepted["invitations"],[])
        self.assertIn(f.ids["Cam"],{m["id"] for m in accepted["members"]})
        self.assertFalse(f.cam.chat.get(room)["admin"])
        # Exact expiry is excluded, including with a still current placement.
        pending=f.invite(room,f.ada,f.lead,"synthetic-lead")["invitation"]
        item=next(i for i in admin()["invitations"] if i["id"]==pending)
        f.team.now=item["expires"]
        self.assertEqual(admin()["invitations"],[])
        self.assertFalse(f.lead.chat.invitations()["items"])


class NativeSnapshot(Snapshot, TestCase):
    fixture=fixture.Channels
