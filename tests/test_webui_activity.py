import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

import config
from webui.server import build


class FakeAttachment:
    def __init__(self, id):
        self.id = id
        self.content_type = "image/png"

    async def read(self):
        return f"png-{self.id}".encode()


def test_activity_serves_latest_map_of_the_game(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "data", {})
    monkeypatch.setattr(config, "guild_id", 0)
    bot = SimpleNamespace(user="bot")
    messages = [SimpleNamespace(author="bot", attachments=[FakeAttachment(7)]),
                SimpleNamespace(author="bot", attachments=[FakeAttachment(3)])]

    async def history(limit):
        for message in messages:
            yield message
    thread = SimpleNamespace(name="aeb5-bot-map-updates", history=history)
    guild = SimpleNamespace(id=1, threads=[thread])
    channels = {10: SimpleNamespace(name="aeb5-actions", guild=guild),
                11: SimpleNamespace(name="general", guild=guild)}
    bot.get_channel = channels.get

    async def check():
        surface = build(games_path=str(tmp_path), mirror=SimpleNamespace(bot=bot), data_dir=str(tmp_path))
        async with TestClient(TestServer(surface.create_app())) as client:
            assert (await (await client.get("/activity/latest?channel=10")).json()) == {"id": "7"}
            assert await (await client.get("/activity/map?channel=10")).read() == b"png-7"
            assert (await client.get("/activity/latest?channel=11")).status == 404
            assert (await client.get("/activity/latest?channel=abc")).status == 404
            assert "frame_id" in await (await client.get("/activity/")).text()
    asyncio.run(check())
