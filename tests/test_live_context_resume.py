"""In-memory native context continuation with the ordinary provider and source boundaries."""
from types import MethodType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from studio import agent_arrival, agent_live, agent_live_sdk, client_live


class Continuation(IsolatedAsyncioTestCase):
    async def check(self, obstacle, *, recovery=None):
        key="studio_chat:1:original"
        previous="personal_mail:2:previous"
        prefix="A"*client_live.HINT_BYTES
        suffix="A correction. "+("文"*client_live.HINT_BYTES)
        frames=[]
        attempted=[]
        proof_calls=[]
        phase="opening"
        authorized=True

        def context(query,seen):
            if key not in seen:
                seen[key]="original"
                return prefix+suffix
            if phase=="next":
                if recovery=="changed":
                    seen[key]="different"
                if recovery=="lost_scope":
                    seen.pop(previous)
                if recovery=="new":
                    seen["studio_chat:3:new"]="next"
                    return "Newer correction."
            return ""

        def access(sources,*,pins):
            return phase!="next" or recovery!="local"

        def proof(pins,native):
            nonlocal authorized
            self.assertFalse(native)
            proof_calls.append(dict(pins))
            if frames and (phase=="opening" or phase=="next" and recovery=="outage"):
                if obstacle=="refused":
                    raise agent_arrival.ResponseRejected()
                if obstacle=="malformed":
                    raise ValueError()
                if obstacle=="withheld":
                    return {},set()
                if obstacle=="outage":
                    raise OSError()
            if phase=="next" and recovery=="revoke":
                authorized=False
            return pins,set()

        async def send(event):
            attempted.append(event["content"])
            if frames and obstacle=="dispatch":
                raise OSError()
            frames.append(event)

        grant=SimpleNamespace(context="private",current=lambda:authorized,context_access=access,
            live_context=context,source_snapshot=proof)
        grant.context_fresh=MethodType(agent_live.Grant.context_fresh,grant)
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=send),None,set(),"session",worker=object())
        relay.context_seen[previous]="earlier"
        if obstacle=="dispatch":
            with self.assertRaises(OSError):
                await relay.refresh_context()
        else:
            await relay.refresh_context()
        self.assertEqual([f["content"] for f in frames],[prefix])
        phase="next"
        await relay.refresh_context()
        phase="later"
        authorized=True
        await relay.refresh_context()
        expected=prefix
        if recovery=="new":
            expected+="Newer correction."
        if obstacle=="outage" and recovery is None:
            expected+=suffix
            self.assertEqual(proof_calls,[{key:"original"}]*(len(frames)+3))
        if recovery=="outage":
            # Both proof reads exhausted their normal three attempts.
            # A later healthy wake must not revive this partial update.
            self.assertEqual(proof_calls,[{key:"original"}]*7)
        self.assertEqual("".join(f["content"] for f in frames),expected)
        self.assertEqual(len({f["event_id"] for f in frames}),len(frames))
        self.assertEqual(len(attempted),len(frames)+(obstacle=="dispatch"))

    async def test_temporary_proof_loss_resumes_only_the_unsent_bytes(self):
        await self.check("outage")

    async def test_second_interruption_discards_the_remainder(self):
        await self.check("outage",recovery="outage")

    async def test_explicit_denial_malformed_proof_and_ambiguous_send_never_retry(self):
        for obstacle in ("refused","malformed","withheld","dispatch"):
            with self.subTest(obstacle=obstacle):
                await self.check(obstacle)

    async def test_resume_requires_original_pins_and_current_authority(self):
        for recovery in ("changed","lost_scope","local","revoke","new"):
            with self.subTest(recovery=recovery):
                await self.check("outage",recovery=recovery)
