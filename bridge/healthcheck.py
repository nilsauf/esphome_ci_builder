"""Check the dashboard event loop over the bridge's private Unix socket."""
import asyncio

if __package__:
    from . import common as c, transfer as t
else:
    import common as c
    import transfer as t


async def healthy():
    try:
        async with asyncio.timeout(3):
            reader, writer = await asyncio.open_unix_connection(t.SOCK)
            try:
                await c.send(writer, {"command": "ping"})
                return await c.receive(reader) == {"event": "pong"}
            finally:
                writer.close()
                await writer.wait_closed()
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(healthy()) else 1)
