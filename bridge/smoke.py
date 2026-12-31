"""Isolated image test. Run only on a fresh add-on container with --network none."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import sys
import tempfile

import app
import common as c
import receiver
import transfer as t


async def health_status():
    check = await asyncio.create_subprocess_exec(sys.executable, "/app/healthcheck.py")
    return await asyncio.wait_for(check.wait(), 5)


async def fake_runner(reader, writer):
    try:
        request = await c.receive(reader)
        if request == {"command": "ping"}:  # Docker can probe during this fixture.
            await c.send(writer, {"event": "pong"})
            return
        assert request == {"command": "compile", "path": "sample/device/test.yaml",
                           "skip_bootloader": False}
        await c.send(writer, {"event": "send"})
        job = await c.receive(reader)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t.extract(await t.read_blob(reader, job["size"]), root / "in")
            assert (root / "in/test.yaml").read_text() == "test"
            out = root / "out/build/fixture"
            out.mkdir(parents=True)
            (out / "firmware.bin").write_bytes(b"test only")
            (out / "idedata.json").write_text("{}")
            body = t.pack(root / "out", outputs=True)
            await c.send(writer, {"event": "result", "rc": 0, "size": len(body)})
            writer.write(body)
            await writer.drain()
            assert await c.receive(reader) == {"event": "published"}
    finally:
        writer.close()


async def test_image():
    assert not app.RECEIVER.exists() and not Path(t.SOCK).exists()
    assert not app.IDENTITY.exists() and not (app.DATA / "options.json").exists()
    b = app.Bridge({})
    assert not b.listen_lan
    app.DATA.mkdir(mode=0o700, exist_ok=True)
    assert await health_status() == 1
    async with asynccontextmanager(b.lifetime)(None):
        assert await health_status() == 0
        assert not b.builds.busy and not b.history.completed()
        print("Verified the Docker health check before pairing or GitHub setup.")
        async with asyncio.timeout(90):
            while not b.banner:
                if b.receiver_task.done():
                    raise RuntimeError(b.receiver_state)
                await asyncio.sleep(.2)
            assert (app.RECEIVER / c.NAMES[0]).stat().st_size == 32
            assert b"dashboard_id" in (app.RECEIVER / c.NAMES[1]).read_bytes()
            r,w = await asyncio.open_connection("127.0.0.1", b.settings.build_port)
            w.write(b"GET /remote-build/peer-link HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            await w.drain()
            assert (await r.readline()).startswith(b"HTTP/")
            w.close()
            await w.wait_closed()
            print("Verified the ESPHome receiver, port, local key and pairing banner.")

    # Exercise the same atomic hard link used on the first successful pairing.
    (app.RECEIVER / c.NAMES[2]).write_text('{"pin_sha256":"' + "a" * 64 + '"}')
    c.save_new(c.snapshot(app.RECEIVER), app.IDENTITY)
    assert app.IDENTITY.is_file()
    path, source, data = t.project("sample/device/test.yaml")
    (t.ROOT / source).mkdir(parents=True, exist_ok=True)
    (t.ROOT / path).write_text("test")
    for p in app.RECEIVER.rglob("*"):
        os.chown(p, app.UID, app.UID)
    receiver.install()
    async with await asyncio.start_unix_server(fake_runner, t.SOCK):
        os.chmod(t.SOCK, 0o600)
        os.chown(t.SOCK, app.UID, app.UID)
        for command in [("esphome",), (sys.executable, "-m", "esphome")]:
            proc = await asyncio.create_subprocess_exec(
                *command, "--dashboard", "compile", str(t.ROOT / path),
                env={**os.environ, "ESPHOME_DATA_DIR": str(t.ROOT / data)},
                user=app.UID, group=app.UID, extra_groups=[])
            assert await asyncio.wait_for(proc.wait(), 10) == 0
            assert (t.ROOT / data / "build/fixture/firmware.bin").read_bytes() == b"test only"
        print("Verified CLI forwarding and firmware delivery with test data.")


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(test_image())
