"""Meet operator receipts over in-memory streams. No accounts or database."""
import asyncio
from contextlib import asynccontextmanager
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import cloud_calendar, cloud_meet as meet, cloud_operator_live as operator, cloud_voice


class Delivery(IsolatedAsyncioTestCase):
    async def visit(self, reason, *, interrupted=False, eof=False):
        now = int(time.time())
        invite = cloud_calendar.Invitation("guest", "room", "https://meet.google.com/aaa-bbbb-ccc",
                                           now, now+120, "guest@example.invalid")
        binding = operator.Binding(None, invite.ticket, invite.actor, "Meet", "local", ())
        closing, ready = asyncio.Event(), asyncio.Event()
        commands, recorded = [], []

        class Peer:
            async def __aiter__(self):
                await ready.wait()
                return
                yield

        class Live:
            async def recv(self):
                return operator._event(dict(type="session.started", session=dict(id="test")))

            async def send(self, event):
                commands.append(event["type"])
                if event["type"]=="session.close":
                    closing.set()

            async def __aiter__(self):
                yield operator._event(dict(type="session.usage.updated", usage=dict(seconds=2)))
                if eof:
                    ready.set()
                    await closing.wait()
                terminal = dict(type="session.closed", reason=reason, usage=dict(seconds=9))
                if interrupted:
                    terminal["status"] = "interrupted"
                yield operator._event(terminal)
                raise AssertionError("No second read after the receipt.")

        @asynccontextmanager
        async def stream(*args, **kwargs):
            yield Live()

        @asynccontextmanager
        async def slot():
            incoming = asyncio.get_running_loop().create_future()
            incoming.set_result(Peer())
            yield "local", incoming

        def api(path, body=None):
            if not path:
                return {"id":"bot_local"}
            return {"state":"ended" if path.endswith("/leave") else "joined_not_recording"}

        def record(service, ticket, batch, *, meeting, terminal):
            recorded.append((batch["seconds"],terminal))
            return {"events":[]}

        with (patch.object(meet,"_name",return_value="Guest"), patch.object(meet,"_bot"),
              patch.object(meet,"_access",return_value=(True,False)), patch.object(operator,"meeting",stream),
              patch.object(cloud_voice,"reserve"), patch.object(cloud_voice,"credential",return_value=binding),
              patch.object(cloud_voice,"preflight",side_effect=[binding,{}]), patch.object(cloud_voice,"mark_live"),
              patch.object(cloud_voice,"process",record), patch.object(cloud_voice,"end") as finish):
            async with asyncio.timeout(3):
                call = meet.visit(None,api,SimpleNamespace(slot=slot),invite,meet.Floor())
                if interrupted:
                    with self.assertRaisesRegex(RuntimeError,"Live could not continue"):
                        await call
                else:
                    await call
        self.assertEqual(recorded, [(2,False),(9,True)])
        self.assertEqual(commands, ["session.start"]+(["session.close"] if eof else []))
        lost = reason=="connection_lost"
        finish.assert_called_once_with(None,invite.ticket,failed=interrupted or lost,
                                       disrupted=not interrupted and (lost or eof),departed=True)

    async def test_interruption_blocks_return_even_if_participant_left_first(self):
        for eof in (False,True):
            for reason in ("close_requested","connection_lost"):
                with self.subTest(eof=eof,reason=reason):
                    await self.visit(reason,interrupted=True,eof=eof)

    async def test_ordinary_leave_and_transport_loss_keep_their_original_policy(self):
        await self.visit("close_requested")
        await self.visit("connection_lost")
