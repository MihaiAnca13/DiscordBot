"""The live AI seat through the real button handlers. Needs the built engine (ECLIPSE_CXX)."""
import asyncio

import pytest

import config
from ai import bridge, seat, seat_games
from helpers.GamestateHelper import GamestateHelper
from listeners.ButtonListener import ButtonListener
from tests.fakes import FakeGuild, FakeInteraction, FakeMessage

pytestmark = pytest.mark.skipif(not (bridge.CXX / "az/build/serve").exists(), reason="engine not built")

FACTIONS = ["ter1", "ter2", "ter3", "ter4"]  # seat i is player 101 + i


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "gamestate_path", str(tmp_path))
    monkeypatch.setattr(config, "game_number", 1)
    monkeypatch.setattr(seat, "SIMS", 2)
    seat_games.parity.quiet_rendering()
    game_id, channel = seat_games.new_game(str(tmp_path), 1, FACTIONS)
    guild = FakeGuild([game_id])
    guild.channels = [channel]
    return game_id, channel, guild


def state(game_id):
    return GamestateHelper(None, game_id).gamestate


def play_ai(game_id, channel, guild, seat_id):
    async def run():
        assert seat.add(GamestateHelper(None, game_id), seat_id) is None
        await seat.wake(channel, guild)
    asyncio.run(run())


def offer(game_id, channel, guild):
    """The human on turn offers relations to the AI's colour, as the menu's button does."""
    gamestate = state(game_id)
    active = gamestate["activePlayerColor"][0]
    human = next(s for s, p in gamestate["players"].items() if p["color"] == active)
    ai = next(s for s in gamestate["players"] if s != human)
    custom_id = f"FCID{active}_offerRelationsTo_{gamestate['players'][ai]['color']}"

    async def run():
        interaction = FakeInteraction(channel, custom_id, int(human), [game_id], FakeMessage(channel=channel))
        await ButtonListener(None).resolveButton(interaction)
    asyncio.run(run())
    return human, ai


def relations(game_id, human, ai):
    players = state(game_id)["players"]
    return any(players[ai]["color"] in str(slot) for slot in players[human]["reputation_track"])


def choosing(monkeypatch, preferred):
    """Make the search prefer one action name."""
    def search(self, actions):
        return next((a for a in actions if a[1].startswith(preferred)), actions[0])
    monkeypatch.setattr(seat.Brain, "search", search)


def test_accepts_an_offer_outside_its_turn_and_picks_its_cube(game, monkeypatch):
    game_id, channel, guild = game
    choosing(monkeypatch, "DIPLOMACY_ACCEPT")
    human, ai = offer(game_id, channel, guild)
    before = state(game_id)["players"][ai]
    play_ai(game_id, channel, guild, ai)
    assert not state(game_id).get("ai_stopped")
    assert relations(game_id, human, ai)
    after = state(game_id)["players"][ai]
    cubes = ("money_pop_cubes", "science_pop_cubes", "material_pop_cubes")
    assert sum(after[c] for c in cubes) == sum(before[c] for c in cubes) - 1


def test_declines_what_the_rulebook_forbids(game, monkeypatch):
    game_id, channel, guild = game
    choosing(monkeypatch, "DIPLOMACY_ACCEPT")  # the engine is never asked: the rule decides
    human, ai = offer(game_id, channel, guild)
    saved = GamestateHelper(None, game_id)
    saved.gamestate["players"][ai]["traitor"] = True
    saved.update()
    play_ai(game_id, channel, guild, ai)
    assert not state(game_id).get("ai_stopped")
    assert not relations(game_id, human, ai)
    assert any("refused" in (content or "") for content, _ in channel.sent)


def test_an_engine_failure_posts_one_message_and_stops(game, monkeypatch):
    game_id, channel, guild = game
    ask = bridge.Engine.ask

    def broken(self, cmd, **fields):
        if cmd == "search":
            raise RuntimeError("engine died on purpose")
        return ask(self, cmd, **fields)
    monkeypatch.setattr(bridge.Engine, "ask", broken)
    active = state(game_id)["activePlayerColor"][0]
    ai = next(s for s, p in state(game_id)["players"].items() if p["color"] == active)
    play_ai(game_id, channel, guild, ai)

    async def again():
        await seat.wake(channel, guild)
    asyncio.run(again())
    messages = [c for c, _ in channel.sent if c and "has stopped" in c]
    assert len(messages) == 1 and "engine died on purpose" in messages[0]
    assert "engine died on purpose" in state(game_id)["ai_stopped"]
    assert state(game_id)["activePlayerColor"][0] == active


class Killed(BaseException):
    """The bot process dying: nothing may catch it."""


def test_resumes_its_action_after_a_restart(game, monkeypatch):
    game_id, channel, guild = game
    choosing(monkeypatch, "EXPLORE")
    press, search = seat.LiveTable.press, seat.Brain.search
    pressed = []

    def counting(self, *args):
        pressed.append(args)
        return press(self, *args)

    def dies(self, actions):
        if pressed:
            raise Killed
        return search(self, actions)
    monkeypatch.setattr(seat.LiveTable, "press", counting)
    monkeypatch.setattr(seat.Brain, "search", dies)
    active = state(game_id)["activePlayerColor"][0]
    ai = next(s for s, p in state(game_id)["players"].items() if p["color"] == active)
    with pytest.raises(Killed):
        play_ai(game_id, channel, guild, ai)
    assert seat.Brain(seat.LiveTable(game_id, channel, guild, None, None)).load()["progress"]

    monkeypatch.setattr(seat.Brain, "search", search)  # the bot is back

    async def wake():
        await seat.wake(channel, guild)
    asyncio.run(wake())
    assert not state(game_id).get("ai_stopped"), state(game_id)["ai_stopped"]
    assert state(game_id)["activePlayerColor"][0] != active
