"""Optional private call handler for one authenticated worker connection."""
import asyncio
from contextlib import ExitStack

from . import agent_cloud, agent_hiring, agent_inference, agent_live_command, agent_models
from . import agent_store, client_stream


def receiver(host=None, route=""):
    """Return the stock handler. Other workers can implement the same WebRTC exchange."""
    if host is not None and route:
        raise ValueError("Choose the team's voice settings or a personal Live route.")
    if host is not None:
        if not host.voice_socket:
            return None
        if not host.voice or not host.live_route:
            raise ValueError("Select a voice account for the team.")
    elif not route:
        return None
    else:
        if agent_models.capabilities(route)["provider"] != "openai":
            raise ValueError("Choose an approved OpenAI route for this Live adapter.")
        agent_inference._id(route.partition(":")[2])

    async def receive_call(name, snapshot, receive, send):
        # A sweep's database pool is short-lived. Open our own off the shared
        # connection loop and close it even on a hangup during setup.
        resources = ExitStack()
        opening = None
        try:
            try:
                agent_store.identifier(name)
                if not isinstance(snapshot, client_stream.Snapshot):
                    raise ValueError()
                cfg = host or agent_hiring.Settings(parent=name, origin=snapshot.origin, max_agents=1,
                    mode="private", voice=True, voice_socket=True, live_route=route)
                opening = asyncio.create_task(asyncio.to_thread(resources.enter_context, agent_cloud.deployment()))
                fleet = await asyncio.shield(opening)
            except Exception:
                await send(dict(type="error", status="refused"))
                return
            # Only the session handler can distinguish a refusal from a lost
            # acknowledgement after an attempt. Never retry a ring here.
            await agent_live_command.session(fleet, cfg, receive, send, binding=(name, snapshot))
        finally:
            async def close():
                if opening is not None and not opening.done():
                    await asyncio.gather(opening, return_exceptions=True)
                await asyncio.to_thread(resources.close)
            await agent_live_command._finish(close())

    return receive_call
