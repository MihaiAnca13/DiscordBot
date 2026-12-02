"""Panel images: keep the picture only while the rendered bytes stay the same."""
import asyncio

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from webui.render import panel_hash
from webui.server import WebApp
from webui.store import FeedStore


def test_equal_pictures_share_one_hash_across_save_states(tmp_path):
    first = tmp_path / "1.market.webp"
    second = tmp_path / "2.market.webp"
    other = tmp_path / "3.market.webp"
    first.write_bytes(b"same picture")
    second.write_bytes(b"same picture")
    other.write_bytes(b"another picture")

    assert panel_hash(str(first)) == panel_hash(str(second))
    assert panel_hash(str(first)) != panel_hash(str(other))


def test_panel_meta_offers_the_hash_and_only_that_picture_is_served(tmp_path, monkeypatch):
    picture = tmp_path / "panel.webp"
    picture.write_bytes(b"picture")
    monkeypatch.setattr("webui.server.render_panel", lambda *args: str(picture))
    digest = panel_hash(str(picture))
    app = WebApp(FeedStore(str(tmp_path / "feed.sqlite3")), games_path=str(tmp_path),
                 data_dir=str(tmp_path))

    async def check():
        routes = web.Application()
        routes.router.add_get("/api/games/{game_id}/{panel}.webp", app.api_panel)
        async with TestClient(TestServer(routes)) as client:
            meta = await client.get("/api/games/aeb1/market.webp?meta=1")
            assert await meta.json() == {"hash": digest}
            fresh = await client.get(f"/api/games/aeb1/market.webp?h={digest}")
            assert fresh.status == 200
            assert await fresh.read() == b"picture"
            assert (await client.get("/api/games/aeb1/market.webp?h=older")).status == 404
    asyncio.run(check())
    app.store.close()
