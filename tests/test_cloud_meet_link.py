"""Synthetic SSH, WSS and Calendar. No remote processes or participant requests."""
import asyncio
from contextlib import nullcontext
import json
import logging
import threading
from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from studio import cloud_calendar, cloud_invitation_reader, cloud_meet, cloud_meet_link as link
from tests.borrowed_fixture import drain_fixture_executor
from tests import test_org_invited as fixtures
from tests.meet_fixtures import preload_sdk, signed_workspace
from studio import agent_arrival, org_store as store

INFO=dict(username="studio",host="8.8.8.8",private="test-private",host_key="pinned",
          fingerprint="test-fingerprint")
PATH="/home/studio/.local/share/syscoin-studio-meet/run/voice.sock"


class Host(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No network")))
        self.engine=Mock()
        self.enterContext(patch.object(link.cloud_ssh,"_library",return_value=self.engine))
        self.engine.import_public_key.return_value.get_fingerprint.return_value=INFO["fingerprint"]
        self.grant=dict(socket=PATH,capacity=2,token="synthetic-token-only")
        self.ack=True
        self.pending=False
        self.commands=[]
        self.probes=[]
        self.signals=[]
        self.ready=[]
        self.closed=[]
        self.calls=[]
        self.page={"next":None,"results":[]}
        self.enterContext(patch.object(link,"Attendee",side_effect=self.participant))

        def serve(accept,*args,**kwargs):
            self.accept=accept
            self.server_args=(args,kwargs)
            return nullcontext(Obj(sockets=[Obj(getsockname=lambda:(link._LOCAL,9001))]))
        self.enterContext(patch("websockets.asyncio.server.serve",serve))
        self.conn=Mock()
        self.engine.connect.return_value=nullcontext(self.conn)
        self.conn.forward_local_port.return_value=nullcontext(Obj(get_port=lambda:12345))
        self.conn.forward_remote_path_to_port.return_value=nullcontext(Obj())
        self.conn.create_process.return_value=nullcontext(
            Obj(stdin=Obj(write=self.write,drain=AsyncMock()),stdout=Obj(read=self.read)))

    async def read(self,limit):
        obj={"ok":self.ack} if self.pending else self.grant
        self.pending=False
        return (json.dumps(obj)+"\n").encode()[:limit]

    def write(self,raw):
        self.assertFalse(self.pending)
        self.pending=True
        message=json.loads(raw)
        self.signals.append(message)
        if message=={"alive":True}:
            return
        path=message["probe"]
        self.probes.append(path)
        done=asyncio.Event()
        async def close(**kwargs):
            self.closed.append(path)
            done.set()
        async def send(msg):
            self.ready.append(msg)
        peer=Obj(request=Obj(path=path),recv=AsyncMock(return_value="studio-probe"),
                 send=send,close=close,wait_closed=done.wait)
        self.commands.append(asyncio.create_task(self.accept(peer)))

    def participant(self,port,token):
        self.assertEqual((port,token),(12345,self.grant["token"]))
        def request(path):
            self.calls.append(path)
            return self.page
        return request

    async def test_pinned_host_and_two_reusable_exclusive_probes(self):
        self.conn.create_process.side_effect=lambda *a,**kw: self._launch(*a,**kw)
        with self.assertNoLogs("asyncssh",level="INFO"):
            async with link._host(INFO) as (proc,lobby,api,cap):
                self.assertEqual(cap,2)
                self.assertFalse(lobby.slots)
                await link._probe(proc,lobby)
                self.assertFalse(lobby.slots)
        await asyncio.gather(*self.commands)
        self.assertEqual(self.closed,self.probes)
        self.assertEqual(len(set(self.probes)),2)
        self.assertEqual(self.ready,["studio-ready"]*2)
        for path in self.probes:
            self.assertRegex(path,r"^/studio-audio/[a-zA-Z0-9_-]{43}$")
        args,options=self.engine.connect.call_args
        self.assertEqual(args,(INFO["host"],22))
        self.assertEqual(options["known_hosts"],([self.engine.import_public_key.return_value],[],[]))
        self.assertEqual(options["client_keys"],[self.engine.import_private_key.return_value])
        self.assertIsNone(options["config"])
        self.assertIsNone(options["agent_path"])
        for opt in ("agent_forwarding","password_auth","kbdint_auth","gss_kex","gss_auth"):
            self.assertIs(options[opt],False)
        self.assertEqual(self.server_args[0],("127.0.0.1",0))
        self.assertEqual(self.server_args[1]["origins"],[None])
        self.conn.forward_local_port.assert_called_once_with("127.0.0.1",0,"127.0.0.1",18765)
        self.conn.forward_remote_path_to_port.assert_called_once_with(PATH,"127.0.0.1",9001)
        self.conn.create_process.assert_called_once_with(
            "python3 -ISB .local/share/syscoin-studio-meet/lease.py",
            request_pty=False,stderr=self.engine.DEVNULL)
        self.assertEqual(len(self.calls),1)
        self.assertRegex(self.calls[0],r"^\?deduplication_key=studio-readiness-[0-9a-f]{32}$")

    def _launch(self,command,**options):
        logging.getLogger("asyncssh").info("Command: %s",command)
        return self.conn.create_process.return_value

    async def test_busy_means_no_attachment(self):
        self.grant={"busy":True}
        self.assertEqual(await link.check_host(INFO),{"state":"busy","capacity":0})
        self.conn.forward_local_port.assert_not_called()
        self.conn.forward_remote_path_to_port.assert_not_called()

    async def test_no_other_path_token_or_capacity(self):
        original=self.grant
        for change in ({"socket":"/tmp/voice.sock"},{"socket":PATH+"/other"},
                       {"socket":PATH.replace("studio/","other/")},{"capacity":0},
                       {"capacity":True},{"capacity":43},{"token":"invalid\r\nvalue"},
                       {"token":False},{"command":"not permitted"}):
            with self.subTest(change=change):
                self.grant={**original,**change}
                self.assertEqual((await link.check_host(INFO))["state"],"transport")
        self.conn.forward_remote_path_to_port.assert_not_called()

    async def test_incorrect_pin_or_user_never_connect(self):
        for change in ({"username":"root"},{"host":"127.0.0.1"},{"fingerprint":"changed"}):
            self.assertEqual((await link.check_host({**INFO,**change}))["state"],"transport")
        self.engine.connect.assert_not_called()

    async def test_no_false_healthy_http_or_wss(self):
        for page in ([{}],{"results":[],"next":"more"},{"results":[{"id":"existing"}]},{}):
            self.page=page
            self.assertEqual((await link.check_host(INFO))["state"],"participant")
        self.assertFalse(self.probes)
        self.page={"results":[]}
        self.ack=False
        self.assertEqual((await link.check_host(INFO))["state"],"audio")
        self.ack=True
        self.assertEqual(await link.check_host(INFO),{"state":"connected","capacity":2})
        await asyncio.gather(*self.commands)

    async def test_accepted_call_stops_idle_challenges_but_keeps_lease_alive(self):
        with patch.object(link,"_ALIVE",.02), patch.object(link,"_PROBE",0):
            async with link._host(INFO) as (proc,lobby,_,_):
                async with lobby.slot() as (address,ready):
                    done=asyncio.Event()
                    def peer():
                        return Obj(request=Obj(path=address.removeprefix(link._ORIGIN)),
                                   close=AsyncMock(side_effect=lambda **_: done.set()),
                                   wait_closed=done.wait)
                    first,again=peer(),peer()
                    attached=asyncio.create_task(lobby.accept(first))
                    self.assertIs(await asyncio.wait_for(ready,1),first)
                    again.close=AsyncMock()
                    await lobby.accept(again)
                    again.close.assert_awaited_once_with(code=1008)
                    self.assertFalse(done.is_set())
                    task=asyncio.create_task(link._keepalive(proc,lobby))
                    try:
                        async with asyncio.timeout(2):
                            while len(self.signals)<4:
                                await asyncio.sleep(.005)
                        self.assertEqual(len(self.probes),1)
                        self.assertTrue(all(m=={"alive":True} for m in self.signals[1:]))
                    finally:
                        task.cancel()
                        await asyncio.gather(task,return_exceptions=True)
                await asyncio.wait_for(attached,1)
                self.assertFalse(lobby.slots)
        await asyncio.gather(*self.commands)

    async def test_liveness_serialized_and_private_probe_only_when_idle(self):
        with patch.object(link,"_ALIVE",.025),patch.object(link,"_PROBE",0):
            async with link._host(INFO) as (proc,lobby,_,_):
                async with lobby.slot():
                    task=asyncio.create_task(link._keepalive(proc,lobby))
                    async with asyncio.timeout(2):
                        while len(self.signals)<3:
                            await asyncio.sleep(.005)
                    self.assertEqual(self.signals[1:],[{"alive":True},{"alive":True}])
                    self.assertEqual(len(self.probes),1)
                async with asyncio.timeout(2):
                    while len(self.probes)<2 or self.pending:
                        await asyncio.sleep(.005)
                    self.ack=False
                    with self.assertRaisesRegex(link._Unavailable,"transport"):
                        await task
        self.assertEqual(self.signals[-1],{"alive":True})
        self.assertEqual(self.closed,self.probes)
        await asyncio.gather(*self.commands)


class Linked(IsolatedAsyncioTestCase):
    capacity=1

    def setUp(self):
        team,self.member=signed_workspace(self,child=True)
        preload_sdk()
        team.now=fixtures.NOW
        self.enterContext(patch("time.time",side_effect=lambda:team.now))
        third=team.submit("Romi Tejada")
        team.call(team.decision(operation="third"))
        self.third=agent_arrival.call(third,"status",{},team.exchange)["member"]
        self.assertTrue(agent_arrival.voice(third,team.exchange,enabled=True,approver=team.agent)["enabled"])
        self.member,self.third=sorted((self.member,self.third))
        self.other="coordinator"
        self.f=Obj(path=team.path,now=team.now,db=lambda write=False:store.database(team.path,write=write))
        self.service=team.service
        self.service.calendar_reader=Obj(owner=fixtures.OWNER,reader="only-reader",provider="wif")
        self.service.config.owner=fixtures.OWNER
        with self.f.db(True) as db:
            db.executemany("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
              VALUES(%s,'email','agentmail',%s,%s,'fake',%s)""",[(actor,actor,fixtures.guest(actor)["email"],team.now)
                for actor in (self.member,self.other)])
        self.status=[]
        self.service.calendar_checked=Mock()
        self.addCleanup(self.service.calendar_checked.assert_not_called)
        self.lease=asyncio.Event()
        self.stop=threading.Event()
        self.grant="revision-1"
        self.page=dict(kind="calendar#events",accessRole="reader",items=[
            fixtures.event(attendees=[fixtures.guest(self.member),fixtures.guest(self.other)])])
        self.session=Mock()
        self.session.get.side_effect=lambda *a,**k:Obj(status_code=200,json=lambda:self.page)
        self.issue=self.enterContext(patch.object(cloud_invitation_reader,"_session",return_value=self.session))
        self.enterContext(patch.object(link,"_RECHECK",.04))
        self.calls=[]
        self.leaves=[]
        self.enterContext(patch.object(cloud_meet.cloud_voice,"credential",
                                      side_effect=AssertionError("No model when not admitted")))
        self.enterContext(patch.object(cloud_meet,"watch",side_effect=self.watch))
        self.lobby=cloud_meet.Lobby(link._ORIGIN)
        # A linked watcher may cancel an asyncio wrapper before its native
        # database executor thread has returned. Worker cleanup is registered
        # later and runs first; drain before restoring patches or dropping schemas.
        self.addAsyncCleanup(drain_fixture_executor)

    def event(self):
        return fixtures.event(attendees=[fixtures.guest(self.member),fixtures.guest("guest")])

    real_watch=staticmethod(cloud_meet.watch)

    async def watch(self,*args,**kwargs):
        await self.real_watch(*args,interval=.03,**kwargs)

    def observe(self,key,state,**guard):
        self.status.append((key,state))

    def api(self,path,body=None,**options):
        if path.startswith("?"):
            return dict(results=[])
        if not path:
            self.calls.append(body)
            return dict(id="bot_"+str(len(self.calls)))
        if path.endswith("/leave"):
            self.leaves.append(path)
            return dict(state="ended")
        return dict(state="waiting_room")

    def current(self):
        return (self.grant,INFO) if self.grant else None

    def linked(self):
        return link._linked(self.service,self.stop,self.current,self.observe,"revision-1",
                            Obj(wait_closed=self.lease.wait),self.lobby,self.api,self.capacity)

    async def wait(self,check):
        async with asyncio.timeout(4):
            while not check():
                await asyncio.sleep(.01)

    async def worker(self):
        task=asyncio.create_task(self.linked())
        self.addAsyncCleanup(self.cleanup,task)
        return task

    async def choose_offers(self,*actors):
        from studio import org_attendance
        def offered():
            with self.f.db() as db:
                return all((v:=org_attendance.view(db,a,self.f.now)) and v["state"]=="offered" for a in actors)
        await self.wait(offered)
        with self.f.db(True) as db:
            for actor in actors:
                v=org_attendance.view(db,actor,self.f.now)
                self.assertTrue(org_attendance.request(db,actor,self.f.now,v["reference"],"join")["accepted"])

    async def cleanup(self,task):
        self.stop.set()
        await asyncio.wait_for(asyncio.gather(task,return_exceptions=True),3)
        self.assertFalse(self.lobby.slots)

    def test_separate_read_only_identity_and_owner_scope(self):
        calendar=cloud_calendar.Calendar(fixtures.OWNER,self.f.path,reader=self.service.calendar_reader)
        self.issue.assert_called_once_with("only-reader","wif")
        self.assertEqual(set(calendar.poll(self.f.now)),{self.member,self.other})
        _,kwargs=self.session.get.call_args
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue({"accessRole","kind","hangoutLink"}.issubset(
            set(kwargs["params"]["fields"].split(","))))
        for item in (fixtures.event(organizer={"email":"other@example.invalid"}),
                     fixtures.event(attendees=[fixtures.guest(self.member,status="declined")]),
                     fixtures.event(attendeesOmitted=True),fixtures.event(status="cancelled")):
            self.page["items"]=[item]
            self.assertEqual(calendar.poll(self.f.now),{})
        for role in ("writer","owner","freeBusyReader",None):
            self.page.update(accessRole=role)
            with self.assertRaises(RuntimeError):
                calendar.poll(self.f.now)
        self.service.calendar_reader.owner="changed@example.invalid"
        with self.assertRaises(ValueError):
            cloud_calendar.Calendar(fixtures.OWNER,self.f.path,reader=self.service.calendar_reader)
        self.issue.assert_called_once()

    async def test_recovery_without_reacquiring_host(self):
        self.page.update(accessRole="writer",items=[])
        task=await self.worker()
        await self.wait(lambda:("revision-1","calendar") in self.status)
        self.assertFalse(task.done())
        self.page.update(accessRole="reader")
        await self.wait(lambda:("revision-1","connected") in self.status)
        self.assertFalse(self.calls)
        self.issue.assert_called_once()

    async def test_stopped_team_capacity_and_vacancy(self):
        task=await self.worker()
        await self.choose_offers(self.member,self.other)
        await self.wait(lambda:len(self.calls)==1)
        with self.f.db() as db:
            self.assertNotIn("enabled",db.execute("SELECT * FROM org_control").fetchone().keys())
            rows=db.execute("SELECT actor,state FROM org_attendance ORDER BY actor").fetchall()
            self.assertEqual([tuple(r) for r in rows],sorted([(self.other,"active"),(self.member,"ready")]))
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],1)
        self.page["items"]=[self.event()]
        await self.wait(lambda:len(self.calls)==2)
        self.assertEqual(self.leaves,["/bot_1/leave"])
        self.assertNotEqual(self.calls[0]["bot_name"],self.calls[1]["bot_name"])
        self.stop.set()
        with self.assertRaisesRegex(link._Unavailable,"stopped"):
            await task
        self.assertEqual(self.leaves,["/bot_1/leave","/bot_2/leave"])
        with self.f.db() as db:
            self.assertNotIn("enabled",db.execute("SELECT * FROM org_control").fetchone().keys())
            self.assertFalse(db.execute("SELECT 1 FROM org_calls WHERE status IN ('opening','live')").fetchone())

    async def test_two_workers_wait_for_terminal_departure_before_claiming_third_guest(self):
        from urllib.parse import parse_qs
        self.capacity=2
        with self.f.db(True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                        VALUES(%s,'email','agentmail',%s,%s,'fake',%s)""",
                       (self.third,self.third,fixtures.guest(self.third)["email"],self.f.now))
        self.page["items"][0]["attendees"].append(fixtures.guest(self.third))
        bots={}
        checks=[]
        api=self.api
        def participant(path,body=None):
            if path.startswith("?states="):
                states=parse_qs(path[1:])["states"]
                rows=[r.copy() for r in bots.values() if r["state"] in states]
                checks.append((self.session.get.call_count,[r["state"] for r in rows]))
                return dict(results=rows,next=None,previous=None)
            if path.startswith("?"):
                return api(path)
            if not path:
                ident=api(path,body)["id"]
                bots[ident]=dict(id=ident,state="waiting_room",deduplication_key=body["deduplication_key"])
                return bots[ident]
            row=bots[path.split("/")[1]]
            if path.endswith("/leave"):
                self.leaves.append(path)
                row["state"]="leaving"
            return row.copy()
        self.api=participant
        await self.worker()
        await self.choose_offers(self.member,self.other,self.third)
        await self.wait(lambda:len(bots)==2)
        await self.wait(lambda:self.session.get.call_count>=3)
        self.assertEqual(len(checks),1)
        self.page["items"]=[fixtures.event(attendees=[fixtures.guest(self.member),fixtures.guest(self.third)])]
        await self.wait(lambda:len(checks)>=3)
        self.assertIn("leaving",checks[-1][1])
        self.assertEqual(len(self.leaves),1)
        prior=bots[self.leaves[0].split("/")[1]]
        prior["state"]="post_processing"
        await self.wait(lambda:"post_processing" in checks[-1][1])
        self.assertEqual(len(self.calls),2)
        with self.f.db() as db:
            self.assertEqual(tuple(db.execute("""SELECT state,bot FROM org_attendance
                                                WHERE actor=%s""",(self.third,)).fetchone()),("ready",""))
            self.assertFalse(db.execute("SELECT 1 FROM org_calls WHERE actor=%s",(self.third,)).fetchone())
        prior["state"]="ended"
        await self.wait(lambda:len(self.calls)==3)
        with self.f.db() as db:
            self.assertEqual(self.calls[-1]["bot_name"],store.member(db,self.third)["name"])
        self.assertEqual(len({call["deduplication_key"] for call in self.calls}),3)
        self.assertEqual(len(checks),len({poll for poll,_ in checks}))

    async def test_prior_lease_occupant_and_later_invitation_withdrawal(self):
        polls=[]
        api=self.api
        def occupied(path,body=None):
            if path.startswith("?states="):
                polls.append(self.session.get.call_count)
                return dict(results=[dict(id="bot_prior",state="leaving",deduplication_key=None)])
            return api(path,body)
        self.api=occupied
        await self.worker()
        await self.choose_offers(self.member,self.other)
        await self.wait(lambda:len(polls)>=3)
        self.page["items"]=[]
        await self.wait(lambda:self.session.get.call_count>=polls[-1]+3)
        self.assertEqual(len(polls),len(set(polls)))
        self.assertFalse(self.calls)
        self.assertFalse(self.leaves)

    def test_remote_slots_count_each_inflight_create_once_and_fail_closed(self):
        page={}
        def free():
            return link._openings(lambda _:page,2,("held",))
        page.update(results=[])
        self.assertEqual(free(),1)
        row={"state":"joining","deduplication_key":"studio-held"}
        page.update(results=[row])
        self.assertEqual(free(),1)
        row["deduplication_key"]="studio-other"
        self.assertEqual(free(),0)
        page.update(next="another page",results=[])
        self.assertEqual(free(),0)
        page.update(next=None,results=[{}])
        with self.assertRaisesRegex(link._Unavailable,"participant"):
            free()

    async def test_revocation_during_lobby_leaves(self):
        task=await self.worker()
        await self.choose_offers(self.member,self.other)
        await self.wait(lambda:len(self.calls)==1)
        self.grant="revision-2"
        with self.assertRaisesRegex(link._Unavailable,"stopped"):
            await task
        self.assertEqual(self.leaves,["/bot_1/leave"])
        self.assertEqual(len(self.calls),1)
        self.session.close.assert_called_once()

    async def test_revocation_while_reserving_never_posts(self):
        reserve=cloud_meet.cloud_voice.reserve
        def changed(*a,**kw):
            result=reserve(*a,**kw)
            self.grant=None
            return result
        with patch.object(cloud_meet.cloud_voice,"reserve",changed):
            task=await self.worker()
            await self.choose_offers(self.member,self.other)
            with self.assertRaisesRegex(link._Unavailable,"stopped"):
                await task
        self.assertFalse(self.calls)
        with self.f.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_attendance WHERE bot<>''").fetchone())

    async def test_loss_of_lease_cancels_pending_visit(self):
        task=await self.worker()
        await self.choose_offers(self.member,self.other)
        await self.wait(lambda:len(self.calls)==1)
        self.lease.set()
        with self.assertRaisesRegex(link._Unavailable,"transport"):
            await task
        self.assertEqual(self.leaves,["/bot_1/leave"])

    async def test_no_binding_no_ssh(self):
        self.grant=None
        def stop_after(seconds):
            self.assertEqual(seconds,25)
            self.stop.set()
        with patch.object(link,"_host") as host,patch.object(self.stop,"wait",side_effect=stop_after):
            await link.run(self.service,self.stop,self.current,self.observe)
        host.assert_not_called()
        self.assertFalse(self.status)

    async def test_no_reader_no_fallback_to_other_identity(self):
        self.service.calendar_reader=None
        with self.assertRaisesRegex(link._Unavailable,"calendar"):
            await self.linked()
        self.issue.assert_not_called()
        self.assertFalse(self.calls)

    async def test_damaged_participant_api_fails_before_reservation(self):
        self.api=Mock(return_value={"next":"unexpected"})
        task=await self.worker()
        # This health check is part of an actual requested admission, not
        # merely an invitation. Exercise the actor's explicit current choice.
        await self.choose_offers(self.member,self.other)
        with self.assertRaisesRegex(link._Unavailable,"participant"):
            await task
        self.assertTrue(self.api.call_count)
        self.assertTrue(all(args[0].startswith("?") for args,_ in self.api.call_args_list))
        with self.f.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_attendance WHERE state<>'ready'").fetchone())

    async def test_actor_leave_during_last_host_check(self):
        from studio import org_attendance
        self.page["items"]=[self.event()]
        requested=threading.Event()
        binding=self.current
        def current():
            with self.f.db(True) as db:
                if org_attendance.installed(db):
                    row=db.execute("SELECT ticket FROM org_attendance WHERE state='active'").fetchone()
                    if row:
                        visit=org_attendance.view(db,self.member,self.f.now)
                        self.assertTrue(org_attendance.request(db,self.member,self.f.now,visit["reference"],"leave")["accepted"])
                        requested.set()
            return binding()
        self.current=current
        task=await self.worker()
        await self.choose_offers(self.member)
        await self.wait(requested.is_set)
        await self.wait(lambda: len(self.status)>=2)
        self.stop.set()
        with self.assertRaisesRegex(link._Unavailable,"stopped"):
            await task
        self.assertFalse(self.calls)
        with self.f.db() as db:
            self.assertEqual(tuple(db.execute("SELECT state,bot FROM org_attendance").fetchone()),("held",""))

    async def test_dropped_liveness_receipt_closes_visits(self):
        async def lost(*args):
            await self.wait(lambda:len(self.calls)==1)
            raise link._Unavailable("transport")
        with patch.object(link,"_keepalive",lost):
            task=await self.worker()
            await self.choose_offers(self.member,self.other)
            with self.assertRaisesRegex(link._Unavailable,"transport"):
                await task
        self.assertEqual(self.leaves,["/bot_1/leave"])

    async def test_service_stop_releases_the_lease_and_marks_offline(self):
        from contextlib import asynccontextmanager
        closed=[]
        @asynccontextmanager
        async def host(info):
            self.assertIs(info,INFO)
            try:
                yield Obj(wait_closed=self.lease.wait),self.lobby,self.api,1
            finally:
                closed.append(list(self.leaves))
        with patch.object(link,"_host",host):
            task=asyncio.create_task(link.run(self.service,self.stop,self.current,self.observe))
            try:
                await self.choose_offers(self.member,self.other)
                await self.wait(lambda:self.calls and ("revision-1","connected") in self.status)
            finally:
                self.stop.set()
                await asyncio.wait_for(task,3)
        self.assertEqual(closed,[["/bot_1/leave"]])
        self.assertEqual(self.status[0],("revision-1","connecting"))
        self.assertEqual(self.status[-1],("revision-1","stopped"))
