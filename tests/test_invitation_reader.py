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

    def test_invalid_identity_never_dispatches(self):
        with patch.dict(os.environ,{"VERCEL_OIDC_TOKEN_FILE":"/fixture/dummy"}):
            for user,provider in (("test@example.org",PROVIDER),(SERVICE,"https://example.org"),
                                  (SERVICE,PROVIDER+"/other"),(SERVICE+"/x",PROVIDER)):
                with self.subTest(user=user),self.assertRaisesRegex(reader.ReaderError,"identity"):
                    reader._session(user,provider)

    def test_sanitized_future_and_in_progress(self):
        for label in ("Someone@example.com","https://example.org", "abc-defg-hij"):
            self.assertEqual(self.matches(event(summary=label)),[[NOW,NOW+3600,"Invitation"]])
        self.assertEqual(self.matches(event(start=NOW-2400)),[[NOW-2400,NOW+3600,"Design review"]])
        self.assertEqual(self.matches(event(start=NOW+86400,end=NOW+86500)),[])
        self.assertEqual(self.matches(event(start=NOW-10,end=NOW)),[])
        self.assertEqual(self.matches(event(id="one"),event(id="one")),[])
        self.assertEqual(self.matches(event(organizer={"email":"someone@example.org"})),[])
        self.assertEqual(self.matches(event(status="cancelled")),[])
        self.assertEqual(self.matches(event(**{"attendees":[]})),[])
        self.assertEqual(self.matches({**event(),"start":{"date":"2027-01-01"}}),[])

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
