"""Synthetic Calendar and identity-provider responses. No live account or socket."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from studio import cloud_invitation_reader as reader


OWNER="owner+test@example.org"
EMAIL="member@example.org"
PROVIDER="//iam.googleapis.com/projects/123456789/locations/global/workloadIdentityPools/team/providers/vercel"
SERVICE="studio-reader@team-test.iam.gserviceaccount.com"
NOW=1800000000


def event(start=NOW,end=NOW+3600,**changes):
    def stamp(t):
        return dict(dateTime=datetime.fromtimestamp(t,timezone.utc).isoformat())
    e=dict(id="private-source-id",organizer={"email":OWNER.upper()},summary="Design review",
           status="confirmed",start=stamp(start),end=stamp(end),
           attendees=[{"email":EMAIL.upper(),"responseStatus":"needsAction"}])
    return {**e,**changes}


def page(status=200,**fields):
    r=Mock(status_code=status)
    r.json.return_value={"kind":"calendar#events","accessRole":"reader",**fields}
    return r


class ReadOnly(TestCase):
    def setUp(self):
        self.service=SimpleNamespace(config=SimpleNamespace(owner=OWNER,deployment="current"),pool=None)
        self.reader=reader.Reader(self.service,SERVICE,PROVIDER)
        self.session=self.reader.session=Mock()
        self.roster={"member":(EMAIL,"verified")}

    def matches(self,*events):
        return reader._matches(events,OWNER,self.roster,NOW)["verified"]

    def test_optional_and_no_login_on_web_request(self):
        self.assertIsNone(reader.configured(self.service,{}))
        partial=reader.configured(self.service,{"CLOUD_CALENDAR_READER":SERVICE})
        self.assertIsNone(partial.session)
        with patch.dict(os.environ,{},clear=True),self.assertRaisesRegex(reader.ReaderError,"identity"):
            partial._fetch(NOW)

    def test_rotating_oidc_file_and_only_read_scope(self):
        try:
            from google.auth.transport.requests import AuthorizedSession
            import requests
        except ImportError:
            self.skipTest("Requires the worker dependencies.")
        calls=[]
        def send(session, req, **kwargs):
            from requests import Response
            r=Response()
            r.status_code=200
            calls.append(req)
            if req.url=="https://sts.googleapis.com/v1/token":
                payload=dict(access_token="test-exchange",expires_in=1,token_type="Bearer")
            elif req.url==("https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                           +SERVICE+":generateAccessToken"):
                payload=dict(accessToken="test-calendar",expireTime="2099-01-01T00:00:00Z")
            elif req.url.startswith("https://www.googleapis.com/calendar/v3/calendars/owner%2Btest%40example.org/events?"):
                payload=page().json()
            else:
                raise AssertionError("Unapproved request destination")
            r._content=json.dumps(payload).encode()
            r.request=req
            return r
        self.reader.session=None
        with TemporaryDirectory() as root,patch.object(requests.Session,"send",send):
            path=Path(root)/"oidc"
            with patch.dict(os.environ,{"VERCEL_OIDC_TOKEN_FILE":str(path)}):
                for value in ("signed-one","signed-two"):
                    path.write_text(value)
                    self.assertEqual(self.reader._fetch(NOW),[])
                    self.assertIsInstance(self.reader.session,AuthorizedSession)
                    self.assertEqual([c.method for c in calls[-3:]],["POST","POST","GET"])
                    form=parse_qs(calls[-3].body.decode())
                    self.assertEqual(form["subject_token"],[value])
                    self.assertEqual(form["audience"],[PROVIDER])
                    self.assertEqual(json.loads(calls[-2].body)["scope"],[reader.SCOPE])
                    self.assertEqual(calls[-1].headers["Authorization"],"Bearer test-calendar")
                    self.reader.session.credentials.token=None
                self.reader.session.close()

    def calendar_item(self,zone,start,end):
        item=event()
        item.update(start=dict(dateTime=start),end=dict(dateTime=end))
        self.session.get.return_value=page(timeZone=zone,items=[item])
        now=int(datetime.fromisoformat(start).timestamp())-60
        events=self.reader._fetch(now)
        matches=reader._matches(events,OWNER,self.roster,now)
        with patch.object(reader,"_roster",return_value=self.roster),patch.object(
                self.reader,"_read",return_value=({"state":"checked"},matches)):
            self.assertEqual(self.reader.status(None,now)["matched"],1)
            return self.reader.member(None,"member",now)["invitations"][0]

    def test_calendar_offsets_come_from_google_for_the_same_utc_hour(self):
        for zone,hour,offset in (("America/Vancouver",20,7),("America/Los_Angeles",19,8)):
            start=f"2026-12-17T{hour}:00:00-0{offset}:00"
            end=f"2026-12-17T{hour+1}:00:00-0{offset}:00"
            self.assertEqual(self.calendar_item(zone,start,end),dict(
                title="Design review",time_zone=zone,local_start=start,local_end=end,
                start="2026-12-18T03:00:00+00:00",end="2026-12-18T04:00:00+00:00"))
        self.assertEqual(self.session.get.call_count,2)
        params=self.session.get.call_args.kwargs["params"]
        self.assertIn(",timeZone,",params["fields"])
        self.assertNotIn("timeZone",params)

    def test_repeated_hour_and_midnight_keep_both_offsets_and_dates(self):
        for start,end in (("2026-11-01T01:30:00-07:00","2026-11-01T01:30:00-08:00"),
                          ("2026-12-17T23:30:00-08:00","2026-12-18T00:30:00-08:00")):
            item=self.calendar_item("America/Los_Angeles",start,end)
            self.assertEqual((item["local_start"],item["local_end"]),(start,end))
            self.assertEqual((datetime.fromisoformat(item["end"])-
                              datetime.fromisoformat(item["start"])).total_seconds(),3600)

    def test_missing_invalid_or_inconsistent_zone_never_invents_local_time(self):
        start,end="2026-12-17T20:00:00-07:00","2026-12-17T21:00:00-07:00"
        for zone in (None,42,{},[],"Not/AZone","America/Vancouver email me","../UTC"):
            self.assertEqual(set(self.calendar_item(zone,start,end)),{"title","start","end"})
        for bad in ("-00:00","+01:60","+15:00"):
            item=self.calendar_item("America/Vancouver",start[:-6]+bad,"2026-12-19T21:00:00-07:00")
            self.assertEqual(set(item),{"title","start","end"})
        self.session.get.side_effect=[page(items=[event()],timeZone="America/Vancouver",nextPageToken="2"),
                                      page(timeZone="America/Los_Angeles")]
        self.assertEqual(reader._matches(self.reader._fetch(NOW),OWNER,self.roster,NOW),
                         {"verified":[[NOW,NOW+3600,"Design review",{}]]})

    def test_equal_intervals_keep_individual_offsets_and_stable_follow_evidence(self):
        def read(events):
            series=reader._Events(events)
            series.zone="UTC"
            matches=reader._matches(series,OWNER,self.roster,NOW,track=True)
            return self.reader._member(self.roster["member"],NOW,{"state":"checked"},matches,following=True)
        certain=event(id="first")
        unknown=event(id="second")
        unknown["start"]["dateTime"]=unknown["start"]["dateTime"][:-6]+"-00:00"
        # Identical display titles and UTC intervals must still be distinct.
        shown=read([certain,unknown])
        self.assertEqual(shown,read([unknown,certain]))
        self.assertEqual(len(shown["invitations"]),2)
        self.assertEqual(sum("time_zone" in row for row in shown["invitations"]),1)
        earlier=[event(id=str(i),start=NOW-200+i,end=NOW+110+i) for i in range(6)]
        first=read(earlier+[certain,unknown])
        self.assertEqual(first,read(earlier+[unknown,certain]))
        changed=read(earlier+[certain,dict(certain,id="third")])
        self.assertEqual(first["invitations"],changed["invitations"])
        self.assertNotEqual(first["remaining"],changed["remaining"])

    def test_invalid_identity_never_dispatches(self):
        with patch.dict(os.environ,{"VERCEL_OIDC_TOKEN_FILE":"/fixture/dummy"}):
            for user,provider in (("test@example.org",PROVIDER),(SERVICE,"https://example.org"),
                                  (SERVICE,PROVIDER+"/other"),(SERVICE+"/x",PROVIDER)):
                with self.subTest(user=user),self.assertRaisesRegex(reader.ReaderError,"identity"):
                    reader._session(user,provider)

    def test_sanitized_future_and_in_progress(self):
        for label in ("Someone@example.com","https://example.org", "abc-defg-hij"):
            self.assertEqual(self.matches(event(summary=label)),[[NOW,NOW+3600,"Invitation",{}]])
        self.assertEqual(self.matches(event(start=NOW-2400)),[[NOW-2400,NOW+3600,"Design review",{}]])
        self.assertEqual(self.matches(event(start=NOW+86400,end=NOW+86500)),[])
        self.assertEqual(self.matches(event(start=NOW-10,end=NOW)),[])
        self.assertEqual(self.matches(event(id="one"),event(id="one")),[])
        self.assertEqual(self.matches(event(organizer={"email":"someone@example.org"})),[])
        self.assertEqual(self.matches(event(status="cancelled")),[])
        self.assertEqual(self.matches(event(**{"attendees":[]})),[])
        self.assertEqual(self.matches({**event(),"start":{"date":"2027-01-01"}}),[])

    def test_group_occurrence_projects_time_and_title_once(self):
        roster = {f"member-{i}": (f"m{i}@example.org", f"verified-{i}") for i in range(12)}
        attendees = [dict(email=email, responseStatus="accepted") for email, _ in roster.values()]
        first = event(id="group-one", attendees=attendees)
        second = event(id="group-two", start=NOW+3600, end=NOW+7200, attendees=attendees, summary="https://hidden.example")
        second["start"]["dateTime"] = second["start"]["dateTime"][:-6]+"-00:00"
        events = reader._Events([first, second, event(id="unrelated", attendees=[])])
        events.zone = "UTC"
        with patch.object(reader, "_local", wraps=reader._local) as local, patch.object(
                reader.org_invited, "display_title", wraps=reader.org_invited.display_title) as title:
            found = reader._matches(events, OWNER, roster, NOW, track=True)
        self.assertEqual((local.call_count, title.call_count), (2, 2))
        metadata = []
        for _, key in roster.values():
            first,second=found[key]
            self.assertEqual(first[:3], [NOW, NOW+3600, "Design review"])
            self.assertEqual(second, [NOW+3600, NOW+7200, "Invitation", {}])
            value=first[3]
            self.assertEqual(value, dict(time_zone="UTC", local_start=reader._stamp(NOW), local_end=reader._stamp(NOW+3600)))
            self.assertEqual(len(found["_watch"][key]), 2)
            metadata.append(value)
        self.assertEqual(len({id(value) for value in metadata}), len(roster))

    def test_group_projection_preserves_tag_and_email_labels(self):
        tag = "[Studio:Agent-"+"a"*20+"]"
        token = "tag:"+"b"*64
        roster = reader.tags._Roster(dict(self.roster, tagged=(token, "tagged")), OWNER)
        roster.tags[tag] = token
        ident = "0abcde1"
        code = "abc-defg-hij"
        owner = dict(email=OWNER, self=True)
        item = event(id=ident, iCalUID=ident+"@google.com", eventType="default", creator=owner,
                     organizer=owner, summary="Confidential meeting "+tag, hangoutLink="https://meet.google.com/"+code,
                     conferenceData=dict(conferenceId=code, conferenceSolution=dict(key=dict(type="hangoutsMeet"))))
        for attendees, calls in ((item["attendees"], 1), ([], 0)):
            events = reader._Events([dict(item, attendees=attendees)])
            events.zone = "UTC"
            with patch.object(reader, "_local", wraps=reader._local) as local, patch.object(
                    reader.org_invited, "display_title", wraps=reader.org_invited.display_title) as title:
                found = reader._matches(events, OWNER, roster, NOW, track=True)
            self.assertEqual((local.call_count, title.call_count), (1, calls))
            expected=dict(time_zone="UTC", local_start=reader._stamp(NOW), local_end=reader._stamp(NOW+3600))
            self.assertEqual(found["tagged"], [[NOW, NOW+3600, "Google Meet", expected]])
            self.assertEqual(found["verified"], [[NOW, NOW+3600, "Invitation", expected]] if calls else [])
            if calls:
                self.assertIsNot(found["tagged"][0][3], found["verified"][0][3])

    def test_confirmed_unique_invitation(self):
        for state in ("accepted","tentative","needsAction","declined","unknown"):
            guest=dict(email=EMAIL,responseStatus=state)
            self.assertEqual(bool(self.matches(event(attendees=[guest]))),state in ("accepted","tentative","needsAction"))
            self.assertFalse(self.matches(event(attendees=[guest,guest])))
            self.assertFalse(self.matches(event(attendees=[{**guest,"email":"member+two@example.org"}])))
        with self.assertRaisesRegex(reader.ReaderError,"limited"):
            self.matches(event(attendeesOmitted=True))

    def test_complete_pages_only(self):
        self.session.get.side_effect=[page(nextPageToken="two"),page(items=[event()])]
        events=self.reader._fetch(NOW)
        self.assertEqual(events,[event()])
        for call in self.session.get.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertEqual(call.args[0],"https://www.googleapis.com/calendar/v3/calendars/owner%2Btest%40example.org/events")
            params=call.kwargs["params"]
            self.assertTrue(params["singleEvents"]=="true" and params["orderBy"]=="startTime")
            for field in ("description","hangoutLink","location","attachments","conferenceData"):
                self.assertNotIn(field,params["fields"])
        self.assertEqual(params["pageToken"],"two")
        self.session.get.side_effect=[page(items=[event()],nextPageToken="more"),page(status=403)]
        with self.assertRaisesRegex(reader.ReaderError,"denied"):
            self.reader._fetch(NOW)
        self.session.get.side_effect=[page(nextPageToken=str(i)) for i in range(4)]
        with self.assertRaisesRegex(reader.ReaderError,"limited"):
            self.reader._fetch(NOW)

    def test_reject_bad_or_unauthorized_results(self):
        for reply,reason in ((page(401),"identity"),(page(403),"denied"),(page(404),"denied"),
                             (page(302),"failed"),(page(429),"limited"),(page(503),"failed"),
                             (page(accessRole="freeBusyReader"),"denied"),(page(accessRole="writer"),"denied"),
                             (page(kind="other"),"failed"),(page(items=[None]),"failed"),
                             (page(items={}),"failed"),(page(nextPageToken=1),"limited")):
            self.session.get.return_value=reply
            with self.assertRaisesRegex(reader.ReaderError,reason):
                self.reader._fetch(NOW)


class Changes(TestCase):
    roster={"member":(EMAIL,"verified")}
    gone=dict(id=event()["id"],status="cancelled")

    def poll(self,previous,*events,after=30,changed=False):
        now=NOW+after
        found=reader._matches(events,OWNER,self.roster,now,track=True)
        self.assertEqual(reader._changes(events,previous,found,now),{"verified"} if changed else set())
        # Reopen the saved JSON on each poll. The evidence used to exclude
        # ambiguous changes must not persist in the hosted reader.
        raw=json.dumps(found)
        for hidden in (self.gone["id"],OWNER,EMAIL):
            self.assertNotIn(hidden,raw.lower())
        return json.loads(raw)

    def setUp(self):
        self.initial=self.poll({},event(),after=0)

    def test_removed_then_confirmed_once(self):
        missing=self.poll(self.initial,changed=True)
        token,=missing["_changes"]["verified"]
        self.assertEqual(missing["_changes"]["verified"][token]["change"],"no longer listed")
        another=self.poll(missing,dict(self.gone,id="other"),after=60)
        self.assertEqual(another,missing)
        confirmed=self.poll(another,self.gone,after=90,changed=True)
        notice=confirmed["_changes"]["verified"][token]
        self.assertEqual((notice["change"],notice["observed"]),("cancelled",reader._stamp(NOW+90)))
        self.assertEqual(self.poll(confirmed,self.gone,after=120),confirmed)
        self.assertEqual(self.poll(confirmed,after=120),confirmed)
        self.assertNotIn("_changes",self.poll(confirmed,self.gone,after=90+3600))

    def test_conflict_across_pages_and_changed_organizer(self):
        service=SimpleNamespace(config=SimpleNamespace(owner=OWNER,deployment="current"),pool=None)
        feed=reader.Reader(service,SERVICE,PROVIDER)
        for a,b in ((event(),self.gone),(self.gone,event()),(self.gone,self.gone)):
            feed.session=Mock()
            feed.session.get.side_effect=[page(items=[a],nextPageToken="two"),page(items=[b])]
            result=self.poll(self.initial,*feed._fetch(NOW+30))
            self.assertNotIn("_changes",result)
            self.assertFalse(result["verified"])
        for item in (event(),self.gone):
            foreign=dict(item,organizer={"email":"someone@example.org"})
            self.assertNotIn("_changes",self.poll(self.initial,foreign))
        self.poll(self.initial,dict(self.gone,organizer={"email":OWNER.upper()}),changed=True)

    def test_absent_guest_is_different_from_filtered_guest_or_event(self):
        for guest in ([],[dict(email="other@example.org",responseStatus="accepted")]):
            removed=self.poll(self.initial,event(attendees=guest),changed=True)
            notice,=removed["_changes"]["verified"].values()
            self.assertEqual(notice["change"],"no longer listed")
        for item in (event(status="tentative"),event(status="unknown"),
                     event(end=NOW+30),event(start=NOW+86460,end=NOW+87500),
                     dict(event(),start={"date":"2027-01-15"}),
                     event(attendees=[dict(email=EMAIL,responseStatus="declined")]),
                     event(attendees=event()["attendees"]*2),event(attendees=[{}])):
            with self.subTest(item=item):
                self.assertNotIn("_changes",self.poll(self.initial,item))

    def test_replaced_rescheduled_restored_and_ended(self):
        cancelled=self.poll(self.initial,self.gone,changed=True)
        replacement=event(id="replacement",summary="Updated title")
        for previous in (self.initial,cancelled):
            for rows in ((replacement,self.gone),(event(start=NOW+900),),(event(),)):
                result=self.poll(previous,*rows,after=60)
                self.assertTrue(result["verified"])
                self.assertNotIn("_changes",result)
        ended=self.poll({},event(end=NOW+30),after=0)
        self.assertNotIn("_changes",self.poll(ended,self.gone))

    def test_skip_token_work_for_expired_ended_or_reissued_visits(self):
        noise = tuple(event(id=f"unrelated-{i}", end=NOW+8000, attendees=[]) for i in range(50))
        missing = self.poll(self.initial, changed=True)
        ended = self.poll({}, event(end=NOW+30), after=0)
        cases = ((missing, noise, NOW+3630), (ended, noise, NOW+30),
                 (self.initial, (*noise, event(id="replacement")), NOW+30))
        for previous, rows, now in cases:
            with self.subTest(now=now, count=len(rows)):
                current = reader._matches(rows, OWNER, self.roster, now, track=True)
                with patch.object(reader, "_token", wraps=reader._token) as token:
                    self.assertEqual(reader._changes(rows, previous, current, now), set())
                token.assert_not_called()
                self.assertNotIn("_changes", current)
        for row, change in ((self.gone, "cancelled"), (event(attendees=[]), "no longer listed")):
            with self.subTest(change=change):
                rows = (*noise, row)
                current = reader._matches(rows, OWNER, self.roster, NOW+30, track=True)
                with patch.object(reader, "_token", wraps=reader._token) as token:
                    self.assertEqual(reader._changes(rows, self.initial, current, NOW+30), {"verified"})
                self.assertEqual(token.call_count, len(rows))
                notice, = current["_changes"]["verified"].values()
                self.assertEqual(notice["change"], change)

    def test_existing_parallel_meeting_is_not_a_replacement(self):
        other=event(id="other",summary="Support handover")
        previous=self.poll({},event(),other,after=0)
        result=self.poll(previous,other,self.gone,changed=True)
        notice,=result["_changes"]["verified"].values()
        self.assertEqual((notice["title"],notice["change"]),("Design review","cancelled"))
        self.assertEqual(self.poll(result,other,self.gone,after=60),result)

    def test_same_title_and_time_distinct_recurring_occurrence_remains_separate(self):
        start, end = NOW + 600, NOW + 4200
        original = event(id="series-one_20270115T081000Z", recurringEventId="series-one", start=start, end=end)
        other = event(id="series-two_20270115T081000Z", recurringEventId="series-two", start=start, end=end)
        gone = dict(id=original["id"], status="cancelled")
        all_day = dict(event(id="all-day"), start={"date":"2027-01-15"}, end={"date":"2027-01-16"})
        previous = self.poll({}, original, other, all_day, after=0)
        self.assertEqual(len(previous["_watch"]["verified"]), 2)
        self.assertEqual(len(previous["verified"]), 2)
        for rows in ((gone, other, all_day), (other, all_day)):
            result = self.poll(previous, *rows, changed=True)
            self.assertEqual(result["verified"], [[start,end,"Design review",{}]])
            notice, = result["_changes"]["verified"].values()
            self.assertEqual((notice["title"],notice["change"]),
                             ("Design review","cancelled" if gone in rows else "no longer listed"))
            self.assertEqual(self.poll(result, *rows, after=60), result)
            self.assertNotIn("series-one", json.dumps(result))
            self.assertNotIn("series-two", json.dumps(result))
        # A true new replacement or contradictory copies of the exact original
        # do not confirm a cancellation merely because their titles match.
        new = dict(original, id="series-three_20270115T081000Z", recurringEventId="series-three")
        self.assertNotIn("_changes", self.poll(previous, gone, other, new))
        for copies in ((gone,original),(original,gone)):
            result = self.poll(previous, other, *copies)
            self.assertEqual(result["verified"], [[start,end,"Design review",{}]])
            self.assertNotIn("_changes", result)

    def test_replacement_mailbox_cannot_receive_the_old_change(self):
        missing=self.poll(self.initial,changed=True)
        self.roster={"member":(EMAIL,"replacement")}
        for previous in (self.initial,missing):
            self.assertEqual(self.poll(previous,self.gone,after=60),{"replacement":[]})
