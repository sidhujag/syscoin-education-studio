"""TLS for Attendee's private audio network. SSH owns the Unix listener."""
import asyncio
import ssl


async def stream(reader, writer):
    while block := await reader.read(65536):
        writer.write(block)
        await writer.drain()


async def relay(incoming, client):
    tasks = []
    upstream = None
    try:
        source, upstream = await asyncio.wait_for(
            asyncio.open_unix_connection("/studio/run/voice.sock"), 3)
        tasks = [asyncio.create_task(stream(incoming, upstream)),
                 asyncio.create_task(stream(source, client))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except OSError:
        pass
    finally:
        for task in tasks:
            task.cancel()
        if upstream:
            upstream.close()
        client.close()
        await asyncio.gather(*tasks, return_exceptions=True)


async def main():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain("/studio/leaf.pem", "/studio/leaf.key")
    async with await asyncio.start_server(relay, "0.0.0.0", 8443, ssl=ctx,
                                          ssl_handshake_timeout=6) as server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
