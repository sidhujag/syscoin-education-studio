"""Real poll fencing with synthetic Calendar pages and a disposable workspace."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_calendar, cloud_meet, org_attendance, org_invited, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_metrics import trace_statements
from tests.native_signed_checks import assert_read_only


NOW=1800000000
OWNER="owner@example.invalid"
MEMBER="engineering"
OTHER="coordinator"
GUEST="guest@example.invalid"
LINK="https://meet.google.com/abc-defg-hij"


def when(t):
    return dict(dateTime=datetime.fromtimestamp(t,timezone.utc).isoformat())


def guest(name=MEMBER,status="needsAction"):
    return dict(email=name+"@example.invalid",responseStatus=status)


def event(**changes):
    return dict(dict(id="private-event",summary="Project   review",start=when(NOW-10),end=when(NOW+600),
                     hangoutLink=LINK,status="confirmed",organizer=dict(email=OWNER.upper()),
                     attendees=[guest(),guest("guest")]),**changes)


class Invited(TestCase):
    def setUp(self):
        self.now=NOW
        self.enterContext(patch("time.time",side_effect=lambda:self.now))
        for call in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(call,side_effect=AssertionError("Offline only")))
        self.path=seeded_roster.init(self,self.now)
        self.service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path),config=SimpleNamespace(owner=OWNER))
        self.calendar=object.__new__(cloud_calendar.Calendar)
        self.calendar.owner=OWNER
        self.calendar.workspace=self.path
        self.calendar.session=SimpleNamespace(get=self.request)
        self.requests=[]
        with self.db(True) as db:
            db.executemany("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'fake',%s)""",
                [(a,a,guest(a)["email"],self.now) for a in (MEMBER,OTHER)])

    def db(self,write=False):
        return store.database(self.path,write=write)

    def restart(self):
        previous=self.path
        self.path=self.service.swarm.db_path=self.calendar.workspace=reopen_workspace(self,previous)
        previous.pool.close()

    def request(self,url,**kwargs):
        self.requests.append((url,kwargs))
        page,status,during=self.response
        if during:
            during()
        return SimpleNamespace(status_code=status,json=lambda:page)

    def poll(self,*items,status=200,during=None,**extra):
        self.response=(dict(items=items,**extra),status,during)
        return cloud_meet._poll(self.service,self.calendar,None,self.now,{})

    def offers(self,actor=MEMBER):
        with self.db() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            with trace_statements() as sql:
                result=org_invited.offers(db,actor,self.now)
            assert_read_only(sql)
            return result

    def check(self,item,actor=MEMBER):
        with self.db() as db:
            return org_invited.current(db,actor,self.now,item["id"])

    def test_only_the_organizer_and_the_invited_member_with_one_read(self):
        self.assertFalse(self.offers())
        self.assertFalse(self.poll(event()))
        receipt,=self.offers()
        self.assertEqual(set(receipt),{"id","origin","sender","title","at","ends"})
        self.assertEqual((receipt["sender"],receipt["title"],receipt["at"],receipt["ends"]),
                         (OWNER,"Project review",NOW-10,NOW+600))
        self.assertEqual(self.check(receipt),receipt)
        self.assertIsNone(self.check(receipt,OTHER))
        self.assertFalse(self.offers(OTHER))
        with self.db() as db:
            row=dict(db.execute("SELECT * FROM org_invited").fetchone())
            self.assertIsNone(org_invited.current(db,MEMBER,self.now,receipt["origin"]))
            for secret in (GUEST,LINK,"abc-defg-hij","private-event",guest()["email"]):
                self.assertNotIn(secret,str(row))
        self.assertEqual(len(self.requests),1)
        url,args=self.requests[0]
        self.assertTrue(url.endswith("/events"))
        self.assertFalse(args["allow_redirects"])
        self.assertEqual(args["params"]["singleEvents"],"true")
        self.assertEqual(args["params"]["orderBy"],"startTime")
        self.assertNotIn(guest()["email"],str(args))
        self.now+=20
        self.restart()
        self.poll(event())
        self.assertEqual(self.offers(),[receipt])

    def test_unconfirmed_incomplete_declined_and_wrong_organizer_never_grant_a_reply(self):
        for changes in (dict(status="cancelled"),dict(status="tentative"),dict(attendeesOmitted=True),
                dict(organizer=dict(email=GUEST)),dict(hangoutLink=LINK+".invalid"),dict(hangoutLink=""),
                dict(attendees=[]),dict(attendees=[guest(),guest()]),dict(id=""),dict(start={"date":"2027-01-15"}),
                dict(attendees=[guest(status="declined")]),dict(attendees=[guest(status="unknown")]),
                dict(end=when(NOW)),dict(end=when(NOW-40))):
            with self.subTest(changes=changes):
                self.assertFalse(self.poll(event(**changes)))
                self.assertFalse(self.offers())
        self.poll(event(),event(status="cancelled"))
        self.assertFalse(self.offers())
        self.service.config.owner=GUEST
        self.poll(event())
        self.assertFalse(self.offers())

    def test_multiple_members_and_ambiguity_are_local(self):
        both=event(attendees=[guest(status="accepted"),guest(OTHER,"tentative")])
        self.poll(both)
        a,=self.offers()
        b,=self.offers(OTHER)
        self.assertEqual(a["origin"],b["origin"])
        self.assertNotEqual(a["id"],b["id"])
        self.assertIsNone(self.check(b))
        self.assertFalse(self.poll(both,event(id="other")))
        self.assertFalse(self.offers())
        self.assertEqual(self.offers(OTHER),[b])
        self.assertIsNone(self.check(a))

    def test_registration_revocation_and_exact_mailbox_on_every_lookup(self):
        for change in ("UPDATE org_accounts SET issue='not verified'",
                       "UPDATE org_accounts SET checked_at=NULL",
                       "UPDATE org_accounts SET handle='different@example.invalid' WHERE member_id='engineering'",
                       "UPDATE org_accounts SET account_id='replacement' WHERE member_id='engineering'",
                       "UPDATE org_members SET active=0,retired_at=1800000000 WHERE id='engineering'",
                       "INSERT INTO org_reading(member_id) VALUES('engineering')",
                       "DELETE FROM org_accounts WHERE member_id='engineering'"):
            self.poll(event())
            row,=self.offers()
            with self.subTest(change=change),self.db(True) as db:
                db.execute("SAVEPOINT roster")
                db.execute(change)
                self.assertFalse(org_invited.offers(db,MEMBER,self.now))
                self.assertIsNone(org_invited.current(db,MEMBER,self.now,row["id"]))
                db.execute("ROLLBACK TO roster")
                db.execute("RELEASE roster")

    def test_future_targets_never_change_admission_and_conflicting_times_do_not_grant_mail(self):
        soon=event(start=when(NOW+15),end=when(NOW+120))
        later=event(id="later",start=when(NOW+600),end=when(NOW+720))
        far=event(id="far",start=when(NOW+store.DAY),end=when(NOW+store.DAY+60))
        self.assertFalse(self.poll(soon,later,far))
        first,second=self.offers()
        self.assertEqual((first["at"],second["at"]),(NOW+15,NOW+600))
        self.assertEqual(len(self.requests),1)
        with self.db() as db:
            # Native startup installs the schema, not an admission.
            self.assertIsNone(db.execute("SELECT 1 FROM org_attendance").fetchone())
            self.assertIsNone(org_attendance.view(db,MEMBER,self.now))
            self.assertIsNone(db.execute("SELECT 1 FROM org_calls").fetchone())
        self.now+=15
        self.assertFalse(self.poll(soon,later))
        self.assertEqual(self.check(first),first)
        self.assertEqual(self.check(second),second)
        self.assertFalse(self.poll(soon,later,dict(later,id="cross")))
        self.assertEqual(self.offers(),[first])

    def test_upcoming_conflict_does_not_cut_off_an_active_target_before_the_overlap(self):
        next_event=event(id="next",start=when(NOW+30),end=when(NOW+120))
        self.assertFalse(self.poll(event(),next_event))
        active,=self.offers()
        self.assertEqual(active["ends"],NOW+600)
        self.now+=29
        self.assertEqual(self.check(active),active)
        self.now+=1
        self.assertIsNone(self.check(active))
        self.assertFalse(self.poll(event(),next_event))
        self.assertFalse(self.offers())

    def test_recheck_account_after_calendar_read_before_commit_and_cannot_transfer_to_another_guest(self):
        self.poll(event())
        old,=self.offers()
        real=self.calendar.poll
        def change(now,**opts):
            result=real(now,**opts)
            with self.db(True) as db:
                db.execute("DELETE FROM org_accounts WHERE member_id=%s",(MEMBER,))
                db.execute("UPDATE org_accounts SET handle=%s WHERE member_id=%s",(guest()["email"],OTHER))
            return result
        with patch.object(self.calendar,"poll",side_effect=change):
            self.poll(event())
        self.assertFalse(self.offers())
        self.assertFalse(self.offers(OTHER))
        self.poll(event())
        new,=self.offers(OTHER)
        self.assertEqual(old["origin"],new["origin"])
        self.assertNotEqual(old["id"],new["id"])
        self.assertIsNone(self.check(old,OTHER))

    def test_shortening_reschedule_and_replacement_revoke_previous_id_but_keep_occurrence(self):
        current=event(end=when(NOW+3600))
        self.poll(current)
        first,=self.offers()
        self.assertEqual(first["ends"],NOW+3600)
        for edit in (dict(end=when(NOW+300)),dict(summary="New label"),
                     dict(hangoutLink="https://meet.google.com/xyz-efgh-hij"),
                     dict(start=when(NOW+150))):
            current.update(edit)
            self.poll(current)
            revised,=self.offers()
            self.assertNotEqual(first["id"],revised["id"])
            self.assertEqual(first["origin"],revised["origin"])
            self.assertIsNone(self.check(first))
            first=revised
        self.poll(dict(current,id="reissued"))
        new,=self.offers()
        self.assertNotEqual(first["origin"],new["origin"])
        self.assertIsNone(self.check(first))

    def test_recurring_series_dedupes_the_original_slot_only(self):
        series=event(recurringEventId="series",originalStartTime=when(NOW-10))
        self.poll(series)
        original,=self.offers()
        self.poll(dict(series,id="moved",start=when(NOW+30)))
        moved,=self.offers()
        self.assertEqual(moved["origin"],original["origin"])
        self.assertIsNone(self.check(original))
        self.poll(dict(series,id="new",originalStartTime=when(NOW+300),start=when(NOW+300)))
        other,=self.offers()
        self.assertNotEqual(moved["origin"],other["origin"])

    def test_no_raw_link_address_description_or_code_from_a_calendar_title(self):
        for label in (LINK,"abc-defg-hij",GUEST,"meet.google.com/abc-defg-hij",None,"X"*500):
            with self.subTest(label=label):
                self.poll(event(summary=label,description=LINK,location=GUEST))
                self.assertEqual(self.offers()[0]["title"],"Google Meet")
        self.poll(event(summary="Prueba de acceso – España"))
        self.assertEqual(self.offers()[0]["title"],"Prueba de acceso – España")

    def test_masked_retitle_after_restart_revokes_only_the_email_choice(self):
        first,second="Release / Engineering","Support / Onboarding"
        visit=self.poll(event(summary=first))
        self.assertFalse(visit)
        with self.db() as db:
            self.assertEqual(org_attendance.view(db,MEMBER,self.now)["state"],"offered")
        original,=self.offers()
        self.assertEqual(original["title"],"Google Meet")
        self.now+=5
        self.restart()
        self.assertEqual(self.poll(event(summary=second)),visit)
        current,=self.offers()
        self.assertIsNone(self.check(original))
        self.assertEqual(current,dict(original,id=current["id"]))
        with self.db() as db:
            saved=dict(db.execute("SELECT * FROM org_invited").fetchone())
            for name in (first,second):
                self.assertNotIn(name,str(saved))
                self.assertNotIn(name,str(current))

    def test_stable_masked_summary_keeps_choice_but_display_equivalents_do_not(self):
        for initial,changed in (("Private / Agenda","Google Meet"),("Team  check","Team check"),
                                ("Ａgenda","Agenda"),(None,"")):
            with self.subTest(initial=initial):
                self.poll(event(summary=initial))
                old,=self.offers()
                self.now+=5
                self.restart()
                self.poll(event(summary=initial))
                self.assertEqual(self.check(old),old)
                self.poll(event(summary=changed))
                new,=self.offers()
                self.assertEqual(new["title"],old["title"])
                self.assertIsNone(self.check(old))

    def test_expiry_at_end_or_60_seconds_from_request_and_no_revival(self):
        self.poll(event(end=when(NOW+2)))
        one,=self.offers()
        self.now+=2
        self.assertIsNone(self.check(one))
        start=self.now
        self.poll(event(),during=lambda:setattr(self,"now",start+40))
        two,=self.offers()
        self.now=start+59
        self.assertEqual(self.check(two),two)
        self.now+=1
        self.assertIsNone(self.check(two))
        self.poll(event())
        self.assertIsNone(self.check(two))
        self.assertEqual(self.offers()[0]["origin"],two["origin"])

    def test_empty_failed_and_overdue_responses_revoke_even_after_restart(self):
        for failure in ("empty","failed","late"):
            self.poll(event())
            item,=self.offers()
            if failure=="empty":
                self.poll()
            elif failure=="failed":
                with self.assertRaises(RuntimeError):
                    self.poll(status=503)
            else:
                with self.assertRaises(store.Conflict):
                    self.poll(event(),during=lambda:setattr(self,"now",self.now+60))
            self.restart()
            self.assertFalse(self.offers())
            self.poll(event())
            self.assertIsNone(self.check(item))

    def test_overlapping_reads_suspend_old_authority_and_only_newest_can_publish(self):
        self.poll(event())
        first,=self.offers()
        def cancel():
            self.assertIsNone(self.check(first))
            self.poll(event(status="cancelled"))
        self.poll(event(),during=cancel)
        self.assertFalse(self.offers())
        later=event(id="later",summary="Latest")
        self.poll(event(status="cancelled"),during=lambda:self.poll(later))
        saved,=self.offers()
        self.assertEqual(saved["title"],"Latest")
        self.poll(event(),during=lambda:self.poll(later),status=503)
        self.assertEqual(self.check(saved),saved)
        self.assertIsNone(self.check(first))

    def test_incomplete_page_with_future_boundary_keeps_current_admission_only(self):
        future=event(id="tomorrow",start=when(NOW+7000),end=when(NOW+9000))
        self.poll(event())
        self.assertTrue(self.offers())
        live=self.poll(event(),future,nextPageToken="more")
        self.assertFalse(live)
        with self.db() as db:
            self.assertEqual(org_attendance.view(db,MEMBER,self.now)["state"],"offered")
        self.assertFalse(self.offers())
        with self.assertRaises(RuntimeError):
            self.poll(event(),nextPageToken="more")
        self.assertFalse(self.offers())
        self.assertEqual(len(self.requests),3)

    def test_extended_lookahead_does_not_admit_overfull_or_suppress_valid_current_page(self):
        others=[event(id=f"item-{n}",attendees=[guest("guest")]) for n in range(100)]
        upcoming=event(id="later",start=when(NOW+7000),end=when(NOW+7500))
        with self.assertRaises(RuntimeError):
            self.poll(event(),*others)
        self.assertFalse(self.offers())
        self.assertFalse(self.poll(event(),*others[:-1],upcoming,nextPageToken="more"))
        with self.db() as db:
            self.assertEqual(org_attendance.view(db,MEMBER,self.now)["state"],"offered")
        self.assertFalse(self.offers())
        self.assertFalse(self.poll(event(),dict(upcoming,organizer=None)))
        with self.db() as db:
            self.assertEqual(org_attendance.view(db,MEMBER,self.now)["state"],"offered")
        self.assertEqual(len(self.offers()),1)

    def test_duration_edits_beyond_the_meet_limit_still_refresh_the_scope(self):
        self.poll(event(end=when(NOW+90000)))
        old,=self.offers()
        self.assertEqual(old["ends"],NOW-10+86400)
        self.poll(event(end=when(NOW+88000)))
        new,=self.offers()
        self.assertEqual((old["ends"],old["origin"]),(new["ends"],new["origin"]))
        self.assertIsNone(self.check(old))

    def test_explicit_collector_is_replaced_on_each_read_including_failures(self):
        self.response=(dict(items=[event()]),200,None)
        targets=[]
        self.calendar.poll(self.now,replies=targets)
        self.assertEqual(len(targets),1)
        self.assertNotIn(LINK,str(targets))
        self.response=(dict(items=[]),200,None)
        self.calendar.poll(self.now,replies=targets)
        self.assertFalse(targets)
        self.response=(dict(items=[event()]),200,None)
        self.calendar.poll(self.now,replies=targets)
        self.response=({},503,None)
        with self.assertRaises(RuntimeError):
            self.calendar.poll(self.now,replies=targets)
        self.assertFalse(targets)
        self.response=(dict(items=[event()]),200,None)
        self.assertEqual(list(self.calendar.poll(self.now)),[MEMBER])
        old=self.requests[-1][1]["params"]
        self.assertNotIn("summary",old["fields"])
        self.assertNotIn("orderBy",old)
        self.assertEqual(old["timeMax"],when(self.now+1)["dateTime"])
