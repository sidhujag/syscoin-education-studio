"""Keep an explicitly configured private peer alive after returning its SDP.

A worker using the outbound ring already owns a persistent connection. Local
peers and the paired operator command need a long-running Studio API host.
"""
import asyncio
from concurrent.futures import Future
from threading import Thread
import time
import os
from types import SimpleNamespace

from . import client_live, cloud_operator_live, cloud_voice, org_store


def persistent(service):
    """Only the explicit persistent API entrypoint can keep a local call peer."""
    return getattr(service,"persistent_voice",False) is True and os.getenv("VERCEL")!="1"


def private(service, ticket, key, media, config, offer):
    operator = cloud_voice.operator_binding(key)
    if operator and key.route == cloud_operator_live.WORKER:
        return cloud_operator_live.private(key, config, offer)
    if not persistent(service):
        raise cloud_operator_live.Refused("The persistent media connection is unavailable.")

    result = Future()

    def current():
        revision = service.vault.metadata()["revision"]
        with org_store.database(service.swarm.db_path) as db:
            now = int(time.time())
            call, _ = cloud_voice.current(db, service, ticket, now, revision=revision)
            from . import org_appearance
            return (call["last_ping"] >= now-120 and org_appearance.persona(db,call["actor"]) == media)

    async def serve():
        if operator:
            await cloud_operator_live._private(key, config, offer, connected=result.set_result)
            return
        from . import agent_anam, agent_camera, agent_live_sdk
        # Hosted calls already record usage and tool receipts via cloud_voice.process.
        grant = SimpleNamespace(api_key=key, context="private", current=current,
                                settle=lambda *args, **kwargs: None)
        names = {item["name"] for item in config["delegation"]["responses"]["tools"] if "name" in item}
        async with agent_camera.answer(offer) as (peer, sdp), agent_anam.connect(key, media, speaker=peer) as live:
            async with asyncio.timeout(10):
                await asyncio.to_thread(cloud_voice.preflight,service,ticket)
                await live.send(dict(type="session.start",session=config))
                first = await live.recv()
            if first.type != "session.started":
                raise RuntimeError()
            relay = agent_live_sdk._Relay(grant, live, peer.send, names, first.session.id)
            result.set_result(SimpleNamespace(session=first.session,
                                               transport=SimpleNamespace(type="webrtc",sdp=sdp)))
            await peer.run(live, relay)

    def run():
        try:
            asyncio.run(asyncio.wait_for(serve(),client_live.LENGTH))
        except Exception as exc:
            if not result.done():
                result.set_exception(cloud_operator_live.Refused() if isinstance(exc, cloud_operator_live.Refused)
                                     else RuntimeError("Call could not connect."))

    Thread(target=run, name="studio-call", daemon=True).start()
    try:
        return result.result(timeout=19)
    finally:
        result.cancel()
