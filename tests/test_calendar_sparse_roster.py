"""Pure current Calendar selection across a sparse independent roster."""
from datetime import datetime,timezone
from unittest import TestCase

from studio import cloud_calendar, cloud_calendar_tags


NOW=1800000000
OWNER="organizer@example.invalid"
LINK="https://meet.google.com/abc-defg-hij"


def occurrence(i,emails,*,tag="",start=NOW-10,end=NOW+600,**fields):
    def at(value):
        return dict(dateTime=datetime.fromtimestamp(value,timezone.utc).isoformat())
    key=f"{i:06d}"
    return dict(dict(id=key,start=at(start),end=at(end),hangoutLink=LINK,status="confirmed",
        organizer=dict(email=OWNER,self=True),creator=dict(email=OWNER,self=True),
        attendees=[dict(email=email,responseStatus="accepted") for email in emails],
        iCalUID=key+"@google.com",summary="Current review "+tag,eventType="default",
        conferenceData=dict(conferenceId="abc-defg-hij",
                            conferenceSolution=dict(key=dict(type="hangoutsMeet")))),**fields)


class CalendarSparseRoster(TestCase):
    def test_sparse_current_roster_keeps_order_and_bounds_address_reads(self):
        class Address(str):
            calls=0
            def casefold(self):
                Address.calls+=1
                return super().casefold()
        accounts={f"actor-{i}":Address(f"guest{i}@example.invalid") for i in range(1000)}
        events=[occurrence(i,[str(accounts[f"actor-{2*i+1}"]),str(accounts[f"actor-{2*i}"])])
                for i in range(100)]
        replies=[]
        visits=cloud_calendar.invitations(events,OWNER,accounts,NOW,replies=replies)
        expected=[f"actor-{i}" for i in range(200)]
        self.assertEqual(list(visits),expected)
        self.assertEqual([target["actor"] for target in replies],expected)
        self.assertLess(Address.calls,4000)
        self.assertEqual(len({v.ticket for v in visits.values()}),200)
        Address.calls=0
        self.assertEqual(cloud_calendar.invitations([],OWNER,accounts,NOW),{})
        self.assertEqual(Address.calls,0)
        Address.calls=0
        small=cloud_calendar.invitations(events[:3],OWNER,accounts,NOW)
        self.assertEqual(list(small),expected[:6])
        self.assertEqual(Address.calls,3006)
        # Dense pages keep the direct roster order rather than sorting every
        # person into the exact-address index for every occurrence.
        dense=[occurrence(i,[str(value) for value in accounts.values()]) for i in range(5)]
        Address.calls=0
        self.assertEqual(cloud_calendar.invitations(dense,OWNER,accounts,NOW),{})
        self.assertEqual(Address.calls,10000)

    def test_indexed_occurrences_preserve_duplicate_and_exact_tag_fences(self):
        actors=cloud_calendar_tags._Roster(
            dict(a="UPPER@example.invalid",b="upper@example.invalid",c="real@example.invalid",
                 d="tag:"+"f"*64,e="tag:"+"F"*64),OWNER)
        tag="[Studio:Agent-"+"a"*20+"]"
        actors.tags[tag]=actors["d"]
        class Uninvited(str):
            calls=0
            def casefold(self):
                Uninvited.calls+=1
                return super().casefold()
        actors.update({f"uninvited-{i}":Uninvited(f"unused{i}@example.invalid") for i in range(36)})
        early=[occurrence(i,[]) for i in range(1,6)]
        current=occurrence(6,["upper@example.invalid"],tag=tag)
        future=occurrence(7,["real@example.invalid"],start=NOW+100,end=NOW+200,tag=tag)
        replies=[]
        visits=cloud_calendar.invitations([*early,current,future],OWNER,actors,NOW,replies=replies)
        self.assertEqual(list(visits),["a","b","d"])
        self.assertEqual([target["actor"] for target in replies],["a","b","c"])
        self.assertEqual(Uninvited.calls,36)
        duplicate=occurrence(8,["UPPER@example.invalid","upper@example.invalid"],tag=tag)
        self.assertEqual(list(cloud_calendar.invitations([*early,duplicate],OWNER,actors,NOW)),["d"])
        self.assertEqual(cloud_calendar.invitations([*early,current,dict(id=current["id"],status="cancelled")],
                                                    OWNER,actors,NOW),{})
