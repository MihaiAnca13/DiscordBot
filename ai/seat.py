"""An AI seat in a live game: gamestate["ai_seats"] lists the seat ids (keys of "players") the AI plays.

The C++ engine (az/serve) only proposes; every move goes through ButtonListener.resolveButton under the
game lock. The engine state is rebuilt from the bot's JSON at each decision and kept in lockstep only
through one Action of the AI, which is saved to aebN_ai.json so that a restart can finish it.
Anything unexpected stops the AI with one message in the game channel.

Settings (environment): ECLIPSE_CXX (engine), ECLIPSE_AI_NET ('none' or a net file), ECLIPSE_AI_SIMS.
"""
import asyncio
import itertools
import json
import logging
import os
import random
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import config
import listeners.ButtonListener as listener
from ai import bridge, parity
from Buttons.DiplomaticRelations import DiplomaticRelationsButtons
from Buttons.PreGame import PreGameButtons
from helpers.CombatHelper import Combat
from helpers.GameLock import game_lock
from helpers.GamestateHelper import GamestateHelper
from helpers.PlayerHelper import PlayerHelper

NET = os.environ.get("ECLIPSE_AI_NET", "none")
SIMS = int(os.environ.get("ECLIPSE_AI_SIMS", "200"))
MAX_STEPS = 2000  # decisions in one wake-up; a 4-AI game takes a few hundred
HISTORY = 100  # shortcut: prompts older than this many messages of a channel or thread are not seen
TRACKS = ("money", "science", "material")  # the order of the C++ pick-track actions
# C++ phase names and shapes used to place one combat decision on the board
NO_PLAYER, NPC = 254, 255

_tasks, _again = {}, set()
_threads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="eclipse-ai")  # thinking, off the event loop


class NothingLegal(parity.Stop):
    def __init__(self, names):
        super().__init__("error", "no legal action the bot can carry out", names)


class Handoff(Exception):
    """The AI's chain of engine actions ends early: someone else has to answer."""


def refusal(gamestate):
    """Why the AI cannot play this game, or None."""
    players = len(gamestate.get("players", {}))
    if not 2 <= players <= 6 or players != gamestate.get("player_count"):
        return "the AI plays games of 2 to 6 players"
    if gamestate.get("setup_finished") != 1:
        return "finish the game setup first"
    for option, text in (("community_factions", "community factions"), ("alliances_enabled", "alliances"),
                         ("warped", "the warped universe"), ("communityMode", "community mode")):
        if gamestate.get(option):
            return f"the AI does not play with {text}"
    for player in gamestate["players"].values():
        if player.get("name") not in bridge.SPECIES:
            return f"the AI does not know the faction {player.get('name')}"
    return None


def add(game: GamestateHelper, seat_id: str):
    """Mark a seat as the AI's. Returns why not, or None. Call under the game lock."""
    if reason := refusal(game.gamestate):
        return reason
    try:  # the engine must start and understand this game
        engine, template = start_engine(renamed(game.gamestate))
        try:
            engine.ask("load", state=bridge.export_state(renamed(game.gamestate), template))
        finally:
            engine.close()
    except Exception as error:
        logging.exception("AI seat refused")
        return f"the engine cannot take this game: {type(error).__name__}: {str(error)[:200]}"
    seats = game.gamestate.setdefault("ai_seats", [])
    if seat_id not in seats:
        seats.append(seat_id)
    game.gamestate.pop("ai_stopped", None)
    game.update()
    _sidecar(game.game_id).unlink(missing_ok=True)
    return None


def remove(game: GamestateHelper, seat_id: str):
    if seat_id in game.gamestate.get("ai_seats", []):
        game.gamestate["ai_seats"].remove(seat_id)
    game.gamestate.pop("ai_stopped", None)
    game.update()
    _sidecar(game.game_id).unlink(missing_ok=True)


def wake(channel, guild, client=None):
    """Let the AI seats of this game do whatever they owe. One task per game, so nothing happens twice."""
    game_id = channel.name.split("-")[0]
    _again.add(game_id)
    if game_id not in _tasks or _tasks[game_id].done():
        _tasks[game_id] = asyncio.get_running_loop().create_task(_drive(game_id, guild, client))
    return _tasks[game_id]


async def _drive(game_id, guild, client):
    loop = asyncio.get_running_loop()
    while game_id in _again:
        _again.discard(game_id)
        channel = next(c for c in guild.channels if c.name == f"{game_id}-actions")
        table = LiveTable(game_id, channel, guild, client, loop)
        await loop.run_in_executor(_threads, Brain(table).run)


def _sidecar(game_id):
    return Path(config.gamestate_path) / f"{game_id}_ai.json"


def renamed(gamestate):
    """The bridge calls the seats "1".."4"; a live game keys them by Discord user id."""
    return {**gamestate, "players": {str(i): p for i, p in enumerate(gamestate["players"].values(), 1)}}


def start_engine(gamestate):
    engine = bridge.Engine()
    try:
        engine.ask("new", seed=0, species=[bridge.SPECIES[gamestate["players"][str(i)]["name"]]
                                           for i in range(1, len(gamestate["players"]) + 1)])
        return engine, engine.ask("dump")
    except Exception:
        engine.close()
        raise


class Followup:
    """Replies to the AI's own presses. Private ones (with their buttons) stay private."""

    def __init__(self, table, channel):
        self.table, self.channel = table, channel

    async def send(self, content=None, **kwargs):
        if not kwargs.pop("ephemeral", False):
            return await self.channel.send(content, **kwargs)
        logging.info("AI private reply in %s: %s", self.table.game_id, content)
        view = kwargs.get("view")
        if view is not None and view.children:
            message = self.table.stub(next(self.table.private_ids), self.channel)
            message.components = [view]
            self.table.private.append(message)

    send_message = send

    async def defer(self, **kwargs):
        pass


class LiveTable(parity.Table):
    """parity.Table over a real channel: the buttons come from its history."""

    def __init__(self, game_id, channel, guild, client, loop):
        self.game_id, self.channel, self.guild, self.client, self.loop = game_id, channel, guild, client, loop
        self.log, self.tolerated, self.private = [], Counter(), []
        self.private_ids = itertools.count(1 << 70)  # newer than any Discord id
        self.last = None  # the button and message of the last press
        self.snapshot = None

    def call(self, coro):
        """Run on the bot's event loop from the thinking thread."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def raw(self):
        return GamestateHelper(None, self.game_id).gamestate

    def gamestate(self):
        return renamed(self.raw())

    def write(self, change):
        """Change the saved game under its lock."""
        async def locked():
            async with game_lock(self.game_id):
                game = GamestateHelper(None, self.game_id)
                change(game.gamestate)
                game.update()
        self.call(locked())

    def stub(self, message_id, channel):
        async def nothing(**kwargs):
            pass

        async def delete():
            self.private[:] = [m for m in self.private if m.id != message_id]

        return SimpleNamespace(id=message_id, channel=channel, components=[], delete=delete, edit=nothing,
                               flags=SimpleNamespace(ephemeral=True), jump_url="")

    async def read_buttons(self):
        messages = list(self.private)
        for channel in [self.channel, *self.channel.threads]:
            messages += [message async for message in channel.history(limit=HISTORY)]
        found = []
        for message in sorted(messages, key=lambda m: -m.id):
            for row in message.components:
                for item in getattr(row, "children", []):
                    if options := getattr(item, "options", None):
                        found += [(option.value, message) for option in options]
                    elif item.custom_id and not item.disabled:
                        found.append((item.custom_id, message))
        return found

    async def read_texts(self):
        return [(message.content, message) async for message in self.channel.history(limit=20)]

    def recent(self):
        return self.call(self.read_texts())

    def offered(self):
        if self.snapshot is None:
            self.snapshot = self.call(self.read_buttons())
        return iter(self.snapshot)

    def press(self, pattern, seat):
        optional = pattern.startswith("?")
        pattern = pattern.removeprefix("?")
        color = self.gamestate()["players"][str(seat + 1)]["color"]
        if pattern.startswith("!"):  # a button the bot accepts but does not always post
            found = (f"FCID{color}_{pattern[1:]}", None)
        else:
            found = self.find(pattern, color)
        if not found:
            if optional:
                return False
            raise parity.Stop("diff", "the bot does not offer " + pattern,
                              sorted({c.split("_", 1)[-1] for c, _ in self.offered()})[:12], pattern)
        self.log.append(found[0])
        self.last = (found[0], found[1] and found[1].id)
        self.call(self.resolve(seat, *found))
        self.snapshot = None
        return True

    async def resolve(self, seat, custom_id, message):
        user_id = list(self.raw()["players"])[seat]
        name = self.raw()["players"][user_id]["player_name"]
        message = message or self.stub(0, self.channel)
        channel = message.channel or self.channel
        while True:
            async with game_lock(self.game_id):
                if not self.still_playing(user_id):  # removed or stopped while it was thinking
                    raise Handoff
                wait = self.cooldown(custom_id, message)
                if not wait:
                    followup = Followup(self, channel)
                    interaction = SimpleNamespace(
                        channel=channel, guild=self.guild, message=message, client=self.client,
                        user=SimpleNamespace(id=int(user_id), mention=name, name="AI", display_name="AI"),
                        data={"custom_id": custom_id}, created_at=datetime.now(timezone.utc),
                        response=followup, followup=followup)
                    before = asyncio.all_tasks()
                    await listener.ButtonListener(None).resolveButton(interaction)
                    new = asyncio.all_tasks() - before
                    break
            await asyncio.sleep(wait)
        if new:  # handlers post some prompts from background tasks
            done, _ = await asyncio.wait(new, timeout=60)
            for task in done:
                task.result()

    def still_playing(self, user_id):
        gamestate = self.raw()
        return user_id in gamestate.get("ai_seats", []) and not gamestate.get("ai_stopped")

    def cooldown(self, custom_id, message):
        """Seconds until the double-press guard would accept this press."""
        gamestate = self.raw()
        last = gamestate.get("lastButton", "")
        left = listener.DOUBLE_PRESS_WINDOW - (time.time() - gamestate.get("lastButtonTime", 0))
        repeated = last == custom_id or (gamestate.get("lastButtonMessage") == message.id
                                         and any(b in last for b in listener.ANSWER_BUTTONS))
        return left + 0.05 if left > 0 and repeated else 0


class LiveGame(parity.Game):
    """parity's driver of one Action, with the search choosing and only this seat's view compared."""

    def __init__(self, brain, seat):
        self.brain, self.table, self.engine, self.template = brain, brain.table, brain.engine, brain.template
        self.seat = seat
        self.allowed, self.script, self.dropped = set(parity.FAMILIES), [], 0
        self.counts, self.kinds, self.moves = Counter(), Counter(), []

    def pick(self, actions, context, done):
        legal = self.engine.ask("legal")
        if legal["player"] != self.seat:
            raise Handoff
        self.brain.save(progress={"seat": self.seat, "state": self.engine.ask("dump"), "context": context,
                                  "done": done})
        gamestate = self.table.gamestate()
        asked = self.brain.asked(gamestate, self.seat)
        saved = GamestateHelper(None, self.table.game_id)  # the bot decides whom it will let us ask
        open_to = [bridge.seat_of(gamestate, saved.gamestate["players"][p]["color"])
                   for p in DiplomaticRelationsButtons.getPlayersWithWhichDiplomatcRelationsCanBeFormed(
                       saved, saved.getPlayerObjectFromColor(gamestate["players"][str(self.seat + 1)]["color"]))]
        allow = []
        for action, name in actions:
            # the bot trades outside a payment only to stave off bankruptcy
            if "WARP" in name or (name.startswith("TRADE_") and not re.fullmatch("TRADE_(SCIENCE|MATERIALS)_TO_GOLD", name)):
                continue
            if name.startswith("DIPLOMACY_PROPOSE") and (done or context.get("verb") or (
                    partner := int(name.rsplit("_", 1)[1])) in asked or partner not in open_to):
                continue
            allow.append((action, name))
        action, name = self.brain.search(allow)
        if name.startswith("DIPLOMACY_PROPOSE"):
            self.brain.remember_asked(gamestate, self.seat, int(name.rsplit("_", 1)[1]))
        return action, name

    def select_tile(self):
        legal = [(a, n) for a, n in self.engine.ask("legal")["actions"] if n.startswith("EXPLORE_SELECT_TILE_")]
        return int(self.brain.search(legal)[1].rsplit("_", 1)[1])

    def upkeep(self):
        pass  # the round's end is answered prompt by prompt

    def black_hole_die(self, seat):
        return next(int(found[1]) for content, _ in self.table.recent()
                    if (found := re.search(r"black hole tile, and the ship rolled a (\d)", content)))

    def compare(self, ignore=()):
        dump = self.engine.ask("dump")
        if dump["state"]["current_phase"] != "action":
            return  # the last pass: the engine is already into a round end the bot plays prompt by prompt
        gamestate = self.table.gamestate()
        bot = bridge.view(bridge.export_state(gamestate, self.template))
        cxx = bridge.view(dump)
        mine = f"players.seat{self.seat + 1}."
        # shortcut: a human's out-of-turn colony drop during the AI's Action also reads as a difference in
        # "sectors." and stops the AI; compare only the tiles the Action touched if that happens in play
        for field, ours, theirs in bridge.differences(bot, cxx):
            if field.startswith((mine, "sectors.", "ships.")):
                raise parity.Stop("diff", field, ours, theirs)


class Brain:
    """One wake-up: answer everything the AI seats owe, one decision at a time. Runs in a thread."""

    def __init__(self, table):
        self.table, self.engine, self.template = table, None, None

    # ------------------------------------------------------------ the loop and its failures

    def run(self):
        try:
            seen = set()
            for _ in range(MAX_STEPS):
                before = self.fingerprint()
                if not self.step():
                    return
                if self.fingerprint() == before:  # a miss changes nothing; the same button again is a loop
                    if (before, self.table.last) in seen:
                        raise parity.Stop("error", "the AI's press changed nothing", self.table.log[-3:])
                    seen.add((before, self.table.last))
            raise parity.Stop("error", "the AI did not finish", self.table.log[-3:])
        except Handoff:
            pass
        except Exception as error:
            logging.exception("AI seat stopped in %s", self.table.game_id)
            self.fail(f"{type(error).__name__}: {str(error)[:600]}")
        finally:
            if self.engine:
                self.engine.close()
                self.engine = None

    def fingerprint(self):
        gamestate = self.table.raw()
        return json.dumps({k: v for k, v in gamestate.items() if not k.startswith("lastButton")}, sort_keys=True)

    def fail(self, reason):
        if self.table.raw().get("ai_stopped"):
            return
        self.table.write(lambda gamestate: gamestate.__setitem__("ai_stopped", reason))
        players = self.table.raw()["players"]
        names = ", ".join(players[s]["player_name"] for s in self.table.raw().get("ai_seats", []) if s in players)
        self.table.call(self.table.channel.send(
            f"**The AI playing {names} has stopped** and will not press anything else. "
            "A human can take the seat over: `/game remove_ai`, then answer the open buttons for that seat "
            f"(`/player` commands can fix what is left over).\nReason: {reason}"))

    def step(self):
        gamestate = self.table.raw()
        if not gamestate.get("ai_seats") or gamestate.get("ai_stopped") or gamestate.get("winner"):
            return False
        seats = self.seats(gamestate)
        if gamestate.get("roundNum", 1) > 8:  # the game is over: leftover cube prompts score nothing
            return self.no_humans(gamestate) and self.shared(seats)
        if self.engine is None:
            if reason := refusal(gamestate):
                raise parity.Stop("error", reason)
            self.engine, self.template = start_engine(renamed(gamestate))
        self.table.snapshot = None
        progress = self.load().get("progress")
        if progress and progress["seat"] in seats:
            return self.act(progress["seat"], progress)
        if any(self.answer(seat) for seat in seats):
            return True
        gamestate = self.table.gamestate()
        game = GamestateHelper(None, self.table.game_id)
        active = gamestate.get("activePlayerColor") or [None]
        for seat in seats:
            player = gamestate["players"][str(seat + 1)]
            if (active[0] == player["color"] and not game.is_everyone_passed() and not player.get("eliminated")
                    and (gamestate.get("pre_game") or {}).get("started", True)
                    and not self.waiting_for_answer(player["color"])):
                return self.act(seat)
        if self.no_humans(gamestate) and self.shared(seats):
            return True
        colors = {gamestate["players"][str(s + 1)]["color"] for s in seats}
        if owed := colors & set(gamestate.get("pendingDiscoveryResolutions", {}).values()):
            raise parity.Stop("error", "the AI cannot resolve its Discovery Tile", sorted(owed))
        return False

    def seats(self, gamestate):
        """The seats this brain plays, as indices."""
        ids = list(gamestate["players"])
        return [ids.index(s) for s in gamestate.get("ai_seats", []) if s in ids]

    def no_humans(self, gamestate):
        ids = list(self.table.raw()["ai_seats"])
        return all(p.get("eliminated") or seat_id in ids for seat_id, p in self.table.raw()["players"].items())

    # ------------------------------------------------------------ engine and memory

    def load(self):
        path = _sidecar(self.table.game_id)
        return json.loads(path.read_text()) if path.exists() else {}

    def save(self, **change):
        data = {**self.load(), **change}
        path = _sidecar(self.table.game_id)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        os.replace(temporary, path)

    def asked(self, gamestate, seat):
        return self.load().get("asked", {}).get(f"{gamestate.get('roundNum', 1)}:{seat}", [])

    def remember_asked(self, gamestate, seat, partner):
        asked = self.load().get("asked", {})
        asked.setdefault(f"{gamestate.get('roundNum', 1)}:{seat}", []).append(partner)
        self.save(asked=asked)

    def search(self, actions):
        """The search's choice among these (id, name) pairs of the loaded state."""
        if not actions:
            raise NothingLegal([n for _, n in self.engine.ask("legal")["actions"]][:12])
        action = self.engine.ask("search", allow=[a for a, _ in actions], net=NET, sims=SIMS,
                                 seed=random.getrandbits(32))["action"]
        return action, dict(actions)[action]

    def decide(self, patch, names):
        """Put the bot's position into the engine, let `patch` set the pending decision, and choose
        among the legal actions whose name `names` accepts."""
        state = bridge.export_state(self.table.gamestate(), self.template)
        patch(state["state"])
        self.engine.ask("load", state=state)
        legal = self.engine.ask("legal")["actions"]
        return self.search([(a, n) for a, n in legal if names(n)])

    # ------------------------------------------------------------ the AI's turn

    def act(self, seat, progress=None):
        game = LiveGame(self, seat)
        if progress:
            self.engine.ask("load", state=progress["state"])
        else:
            self.engine.ask("load", state=bridge.export_state(self.table.gamestate(), self.template))
        self.table.log.clear()
        try:
            game.full_action(*((progress["context"], progress["done"]) if progress else ()))
        except Handoff:
            pass
        self.save(progress=None)
        return True

    def waiting_for_answer(self, color):
        """Whether the AI's relation offer is still unanswered."""
        return any(re.fullmatch(rf"FCID[a-z]+_acceptRelationsWith_{color}", c) for c, _ in self.table.offered())

    # ------------------------------------------------------------ prompts outside the turn

    def answer(self, seat):
        """Answer one thing this seat owes. True if a button was pressed."""
        gamestate = self.table.gamestate()
        player = gamestate["players"][str(seat + 1)]
        color = player["color"]
        mine = {}  # body without the owner prefix, newest first
        for custom_id, _ in self.table.offered():
            if custom_id.startswith(f"FCID{color}_"):
                mine.setdefault(custom_id.split("_", 1)[1], None)
        bodies = list(mine)

        def first(pattern):
            return next((b for b in bodies if re.fullmatch(pattern, b)), None)

        def press(body):
            return self.table.press(re.escape(body), seat)

        phase = gamestate.get("pre_game")
        if phase and not phase.get("started"):
            game = GamestateHelper(None, self.table.game_id)
            tasks = [t for s, t in game.preGameTasks() if s == list(self.table.raw()["players"])[seat]]
            if not tasks or phase.get("offering"):
                return False
            cubes = [b for b in bodies if b.startswith("preGameOrbital_")]
            if not cubes:
                raise parity.Stop("error", f"the AI has no answer for the pre-game task {tasks}")
            name = self.decide(lambda s: s["players"][seat].__setitem__("orbital_pending", True),
                               lambda n: any(n.endswith(f"_{c.split('_')[1].upper()}") for c in cubes))[1]
            return press(f"preGameOrbital_{name.rsplit('_', 1)[1].lower()}")
        if player.get("eliminated"):
            return False
        if gains := [b for b in bodies if re.fullmatch(r"gain3resource_[a-z]+_\d+[bc]?", b)]:
            return press(self.gain(seat, gains))
        # the bot offers this on losing the last sector, ships or not; pressed on one's own turn, the turn stays
        on_turn = gamestate.get("activePlayerColor") == [color] and not GamestateHelper(
            None, self.table.game_id).is_everyone_passed()
        if (body := first("eliminatePlayer")) and not on_turn and not player.get("owned_tiles") and not any(
                ship.startswith(color + "-") for tile in gamestate["board"].values()
                for ship in tile.get("player_ships", [])):
            return press(body)
        if body := first(r"acceptRelationsWith_[a-z]+"):
            return self.relation(seat, body.split("_")[1], press)
        for prefix in ("reducePopFor", "addCubeToTrack"):
            if tracks := [t for t in TRACKS if first(f"{prefix}_{t}")]:
                return press(f"{prefix}_{self.cube(seat, tracks, prefix == 'addCubeToTrack')}")
        return (self.combat(seat, color, bodies, first, press)
                or self.upkeep(seat, color, player, press))

    def relation(self, seat, other, press):
        gamestate = self.table.gamestate()
        game = GamestateHelper(None, self.table.game_id)
        proposer = bridge.seat_of(gamestate, other)
        me, them = (game.getPlayerObjectFromColor(gamestate["players"][str(s + 1)]["color"]) for s in (seat, proposer))
        answer = "decline"
        if (not me.get("traitor") and not them.get("traitor")
                and game.canFormMoreRelations(me) and game.canFormMoreRelations(them)
                and not DiplomaticRelationsButtons.shipsForbidRelations(game, me["color"], them["color"])):
            def patch(s):
                s["current_player"] = proposer
                s["diplomacy_state"].update(phase="choose_accept", player_id=proposer, partner_id=seat)
            if self.decide(patch, lambda n: n in ("DIPLOMACY_ACCEPT", "DIPLOMACY_DECLINE"))[1] == "DIPLOMACY_ACCEPT":
                answer = "accept"
        return press(f"{answer}RelationsWith_{other}")

    def cube(self, seat, tracks, returned):
        """The track a cube leaves (an ambassador's) or returns to (broken relations, graveyard)."""
        words = {"money": ("GOLD", "MONEY"), "science": ("SCIENCE",), "material": ("MATERIALS",)}

        def patch(s):
            s["current_player"] = seat
            if returned:
                slots = s["players"][seat]["reputation_track"]  # any slot can carry the engine's marker
                slot = next((r for r in slots if not r["holds_ambassador"]), slots[0])
                slot.update(holds_ambassador=False, pending_track_choice=True)
                s["diplomacy_state"].update(phase="choose_return_track", player_id=seat, partner_id=255, return_side=0)
            else:
                s["diplomacy_state"].update(phase="choose_pop_track", player_id=seat, partner_id=(seat + 1) % len(s["players"]),
                                            pop_track_side=0)
        wanted = [w for t in tracks for w in words[t]]
        name = self.decide(patch, lambda n: any(n.endswith(f"_{w}") for w in wanted))[1]
        return next(t for t in tracks if name.rsplit("_", 1)[1] in words[t])

    # ------------------------------------------------------------ the end of a round

    def upkeep(self, seat, color, player, press):
        game = GamestateHelper(None, self.table.game_id)
        gamestate = self.table.gamestate()
        if not game.is_everyone_passed() or Combat.findTilesInConflict(game):
            return False
        if PlayerHelper(str(seat + 1), player).checkBankrupt():
            def patch(s):
                s["current_phase"] = "upkeep"
                s["upkeep_state"] = {"step": "bankruptcy", "player_id": seat, "pending_returns": []}
            def money(n):
                return n.startswith("RECLAIM_FROM_") or re.fullmatch("TRADE_(SCIENCE|MATERIALS)_TO_GOLD", n)
            try:
                name = self.decide(patch, money)[1]
            except NothingLegal:  # nothing left to sell or abandon
                return self.table.press("!eliminatePlayer", seat)
            for pattern in bridge.to_presses(name, gamestate, {"seat": seat}):
                # the bot posts the bankruptcy menu for one player at a time
                self.table.press("!" + pattern if pattern == "removeInfluenceStart" else pattern, seat)
            return True
        if color in gamestate.get("peopleToCheckWith", []) and not any(
                color in offer["colors"] for offer in gamestate.get("influenceOffers", {}).values()):
            return press("readyForUpkeep") if self.table.find("readyForUpkeep", color) else \
                self.table.press("!readyForUpkeep", seat)
        return False

    def shared(self, seats):
        """The buttons any player may press, when no human is left to press them."""
        if not seats:
            return False
        gamestate = self.table.gamestate()
        game = GamestateHelper(None, self.table.game_id)
        if gamestate.get("roundNum", 1) > 8:
            if self.load().get("declared") or not self.table.find("declareWinner", ""):
                return False
            self.save(declared=True)  # the bot keeps no mark of it
            return self.table.press("declareWinner", seats[0])
        if not game.is_everyone_passed():
            return False
        if (Combat.findTilesInConflict(game) or gamestate.get("peopleToCheckWith")
                or gamestate.get("influenceOffers") or not self.table.find("runUpkeep", "")):
            # nobody is left to move it on, so say so rather than sit silent
            raise parity.Stop("error", "the round cannot end: no button the AI knows settles what is still open")
        # it may only post what is still owed; pressing again with nothing answered trips the loop guard
        return self.table.press("runUpkeep", seats[0])

    # ------------------------------------------------------------ combat

    def combat(self, seat, color, bodies, first, press):
        gamestate = self.table.gamestate()
        board = gamestate["board"]
        if body := first(r"drawReputation_\d+_\d+[bc]?_\d+_[a-z]+"):  # the draw is free; the bot keeps the best
            return press(body)
        if hits := [b for b in bodies if re.fullmatch(r"assignHitTo_.*", b) and self.alive(board, b)]:
            return self.target(seat, color, hits, press)
        if kills := [b for b in bodies if re.fullmatch(rf"killPop_\d+[bc]?_[a-z]+(_\d+)?", b)
                     and board.get(b.split("_")[1], {}).get("owner") not in (0, None, color)]:
            return self.bomb(seat, kills, press)
        for body in bodies:
            if found := re.fullmatch(r"removeInfluenceFinish_(\d+[bc]?)_graveYard", body):
                if board[found[1]].get("owner") not in (0, None, color):
                    return press(body)
        for position, offer in gamestate.get("influenceOffers", {}).items():
            if color in offer["colors"]:
                return self.influence(seat, position, press)
        if body := first(r"keepDiscForPoints_\d+[bc]?"):
            return self.discovery(seat, body.split("_")[1], bodies, press)
        for body in bodies:
            if re.fullmatch(r"exploreDiscoveryTile_\d+[bc]?(_deleteMsg)?", body) and \
                    board[body.split("_")[1]].get("disctile"):
                return press(body)
        pending = next((b for b in bodies if re.fullmatch(r"lyraReroll_.*", b)
                        and b.split("_")[2] in board.get(b.split("_")[1], {}).get("lyraRerollPending", {})), None)
        if body := pending or first(r"resolveLyraRiftRoll_\d+[bc]?_[a-z]+_[23456]_.*"):
            return self.reroll(seat, body, bodies, press)
        if body := first(r"finishRetreatingUnits_.*"):
            return self.retreat_to(seat, color, body, bodies, press)
        return self.roll(seat, color, bodies, press)

    def alive(self, board, body):
        """Whether an assignHitTo button's ship is still there."""
        parts = body.split("_")
        ship = parts[3].partition(":")[0]
        # no pending hit: a button left over from an earlier salvo
        return (parts[1] in board and board[parts[1]].get("unresolvedHits", 0) > 0 and any(s.startswith(ship) for s in board[parts[1]].get("player_ships", []))
                and parity.Fight.alive(board[parts[1]], parts[3]))

    def roll(self, seat, color, bodies, press):
        """Roll, or retreat, when the bot's combat state says these ships are next."""
        game = GamestateHelper(None, self.table.game_id)
        colors = {self.table.gamestate()["players"][str(s + 1)]["color"] for s in self.seats(self.table.raw())}
        if not game.is_everyone_passed():  # a tile keeps the last battle's roller; nothing fights before this
            return False
        for position, tile in self.table.gamestate()["board"].items():
            if (f"rollDice_{position}_{color}_1000_deleteMsg" in bodies and tile.get("owner") not in (0, None, color)
                    and len(Combat.currentPairing(game, position)) != 2):
                return press(f"rollDice_{position}_{color}_1000_deleteMsg")
            roller, speed = tile.get("currentRoller"), tile.get("currentSpeed")
            if (not roller or speed is None or len(Combat.currentPairing(game, position)) != 2
                    or tile.get("unresolvedHits") or tile.get("lyraRerollPending")
                    or not Combat.pairingStillPresent(game, position)):  # that battle is over
                continue
            sides = {c for side in Combat.currentPairing(game, position) for c in side}
            if roller == "ai":  # NPC dice: the AI rolls when no human is in the battle
                if color not in sides or not sides - {"ai"} <= colors:
                    continue
            elif roller != color or color not in sides:
                continue
            pattern = rf"(FCID[a-z]+_)?rollDice_{position}_{roller}_{speed}(_(?!spine)[a-zA-Z]+)*(_spinehit)?"
            button = next((c for c, _ in self.table.offered() if re.fullmatch(pattern, c)), None)
            if not button:
                continue
            body = re.sub(r"^FCID[a-z]+_", "", button)
            retreat = f"startToRetreatUnits_{position}_{color}_{speed}"
            if roller == color and retreat in bodies and self.retreats(seat, color, position, speed):
                return press(retreat)
            return press(body)
        for body in bodies:
            if found := re.fullmatch(r"resolveStalemate_(\d+[bc]?)_[a-z]+", body):
                if Combat.canResolveStalemate(game, found[1]):
                    return press(body)
        return False

    def battle(self, s, position, **decision):
        """Make the engine's combat state the bot's battle on this tile, waiting for `decision`.

        shortcut: ships already destroyed and retreats already announced are not carried over, so the
        search undervalues this battle's Reputation.
        """
        gamestate = self.table.gamestate()
        game = GamestateHelper(None, self.table.game_id)
        tile = gamestate["board"][position]
        sector = int(tile["sector"])

        def number(color):
            return NPC if color == "ai" else bridge.seat_of(gamestate, color)

        pairing = Combat.currentPairing(game, position)
        colors = [side[0] if isinstance(side, list) else side for side in pairing]
        # the tile's "defender" can outlive its battle, so it only orders the pairing
        if len(colors) == 2 and (Combat.sideOf(tile.get("defender")) or [None])[0] == colors[1]:
            colors.reverse()
        if not colors:
            raise parity.Stop("error", f"no ships to answer for on tile {position}")
        defender, attacker = (colors * 2)[:2]  # a bombing has one side
        units = [u for u in s["unit_registry"] if u["sector_id"] == sector]
        groups = []
        for color in (defender, attacker):
            for speed, kind, _ in Combat.getCombatantShipsBySpeed(game, color, tile["player_ships"], position):
                kind = kind.split("-")[-1].removesuffix("adv")  # NPCs are listed as "ai-anc"
                kind = bridge.UNIT_TYPES["sb" if kind == "orb" else kind]
                alive = sum(u["player_id"] == number(color) and u["type"] == kind for u in units)
                groups.append((-speed, color != defender, number(color), kind, int(speed), alive))
        groups.sort()
        cs = s["combat_state"]
        entry = sorted({u["player_id"] for u in units},
                       key=lambda p: min(u["arrival_order"] for u in units if u["player_id"] == p))
        cs["battle_queue"][0].update(
            sector_id=sector, participant_count=len(entry), participant_ids=(entry + [0] * 6)[:6],
            entry_order=[*range(1, len(entry) + 1), *[0] * (6 - len(entry))],
            defender_idx=entry.index(number(defender)) if number(defender) in entry else 0)
        for slot, (_, _, player, kind, speed, alive) in zip(cs["initiative_timeline"], groups):
            slot.update(player_id=player, type=kind, initiative=speed, is_npc=player == NPC, alive_count=alive,
                        destroyed=not alive, retreating=False, destroyed_count=0)
        cs.update(active_sector_id=sector, battle_queue_size=1, current_battle_idx=0, initiative_size=len(groups),
                  current_attacker_id=number(attacker), current_defender_id=number(defender),
                  engagement_round=tile.get("engagementRound", 1), **decision)
        s["current_phase"] = "combat"
        return groups

    def target(self, seat, color, hits, press):
        """One die to aim: the oldest prompt."""
        parts = hits[-1].split("_")  # newest first, so the last is the oldest
        position, face_shown, damage = parts[1], parts[4], int(re.match(r"\d+", parts[5])[0])
        options = [h for h in hits if h.split("_")[1] == position and h.split("_")[4] == face_shown
                   and h.split("_")[5:] == parts[5:]]
        kinds = {}  # C++ ship type -> the button that hits one
        for body in options:
            owner, kind = body.split("_")[3].partition(":")[0].split("-")
            kind = kind.removesuffix("adv")
            kinds.setdefault((owner, bridge.UNIT_TYPES["sb" if kind == "orb" else kind]), body)
        gamestate = self.table.gamestate()

        def patch(s):
            groups = self.battle(s, position)
            index = next((i for i, g in enumerate(groups) if g[2] == seat), 0)
            cs = s["combat_state"]
            cs.update(phase="engagement_firing", initiative_idx=index, pending_target_group_player=seat,
                      pending_target_group_type=groups[index][3], pending_die_count=1, pending_die_index=0)
            cs["pending_die_values"][0] = 6  # every enemy is legal; the buttons restrict them below
            cs["pending_die_colors"][0] = min(max(damage, 1), 4) - 1

        state = bridge.export_state(gamestate, self.template)
        patch(state["state"])
        units = state["state"]["unit_registry"]
        self.engine.ask("load", state=state)
        legal = {}
        for action, name in self.engine.ask("legal")["actions"]:
            if name.startswith("COMBAT_TARGET_UNIT_"):
                unit = units[int(name.rsplit("_", 1)[1])]
                owner = "ai" if unit["player_id"] == NPC else \
                    gamestate["players"][str(unit["player_id"] + 1)]["color"]
                if (owner, unit["type"]) in kinds:
                    legal[action] = (name, kinds[owner, unit["type"]])
        action, _ = self.search([(a, name) for a, (name, _) in legal.items()])
        return press(legal[action][1])

    def bomb(self, seat, kills, press):
        position = kills[0].split("_")[1]
        kills = [k for k in kills if k.split("_")[1] == position]
        tile = self.table.gamestate()["board"][position]
        planets = bridge.SECTORS[int(tile["sector"])][2] + ["ORBITAL"]
        cubes = {}
        for body in kills:
            cubes.setdefault(body.split("_")[2].removesuffix("adv"), body)

        def cube_of(name):
            return parity.CUBES[planets[int(name.rsplit("_", 1)[1])].removeprefix("ADV_")]

        def patch(s):
            self.battle(s, position, phase="attack_population", pop_attack_sector_id=int(tile["sector"]),
                        pop_attack_player=seat, pop_attack_damage_remaining=1,
                        pop_attack_owner=bridge.seat_of(self.table.gamestate(), tile["owner"]))

        name = self.decide(patch, lambda n: n.startswith("COMBAT_POP_TARGET_") and cube_of(n) in cubes)[1]
        return press(cubes[cube_of(name)])

    def influence(self, seat, position, press):
        gamestate = self.table.gamestate()
        tile = gamestate["board"][position]
        sector = int(tile["sector"])
        # the bot refuses these and leaves the offer open, so only declining is possible
        if (tile.get("owner") != 0 or tile.get("type") == "nebula"
                or gamestate["players"][str(seat + 1)]["influence_discs"] < 1):
            return press(f"declineInfluence_{position}")

        def patch(s):
            cs = s["combat_state"]
            cs.update(phase="influence_sectors", influence_decision_player=seat, influence_decision_sector=sector,
                      influence_uncontrolled_size=1)
            cs["influence_uncontrolled_sectors"][0] = sector
            s["current_phase"] = "combat"

        yes = self.decide(patch, lambda n: n.startswith("COMBAT_INFLUENCE_"))[1] == "COMBAT_INFLUENCE_YES"
        return press(f"{'addInfluenceFinish' if yes else 'declineInfluence'}_{position}")

    def discovery(self, seat, position, bodies, press):
        """A Discovery Tile won outside exploring: take its reward or keep it for points."""
        reward = next((b for b in bodies if re.fullmatch(rf"usedDiscForAbility_[a-z]+_{position}", b)), None)
        tile = self.table.gamestate()["board"][position]
        color = self.table.gamestate()["players"][str(seat + 1)]["color"]
        # an Ancient Cruiser among enemy ships starts a battle the bot never opens, and the round cannot end
        if not reward or reward.split("_")[1] == "cru" and any(
                not ship.startswith(color + "-") for ship in tile.get("player_ships", [])):
            return press(f"keepDiscForPoints_{position}")
        found = 1 << bridge.DISCOVERY[reward.split("_")[1]]
        sector = int(tile["sector"])

        def patch(s):
            s["current_revealed_discovery"] = found
            s["combat_state"].update(phase="discovery_award", discovery_decision_player=seat,
                                     discovery_decision_sector=sector)
            s["current_phase"] = "combat"

        action, name = self.decide(patch, lambda n: n.startswith("COMBAT_DISCOVERY_"))
        if name == "COMBAT_DISCOVERY_VP":
            return press(f"keepDiscForPoints_{position}")
        press(reward)
        self.engine.ask("apply", id=action)
        LiveGame(self, seat).take_granted_tech(seat)  # Ancient Tech: press what the engine took
        self.table.press("?saveDiscoveryPart", seat)  # shortcut: a part is stored, not installed at once
        return True

    def gain(self, seat, buttons):
        """The 'any 3 resources' half of a Discovery Tile."""
        name = self.decide(lambda s: s["players"][seat].__setitem__("pending_wild", 1),
                           lambda n: n.startswith("GAIN_3_"))[1]
        kind = name.removeprefix("GAIN_3_").lower()
        return next(b for b in buttons if b.split("_")[1] == kind)

    def reroll(self, seat, body, bodies, press):
        """Lyra: pay a colony ship to reroll a miss, or keep it."""
        rift = body.startswith("resolveLyraRiftRoll")
        position = body.split("_")[1]
        tile = self.table.gamestate()["board"][position]
        if rift:
            colour = 4
            keep = body
            again = next((b for b in bodies if b.startswith(f"rerollDie_{position}_")), None)
        else:
            token = body.split("_")[2]
            entry = tile["lyraRerollPending"][token]
            keep, again = f"lyraDecline_{position}_{token}", body
            colour = parity.DIE_COLOURS.get(entry["dieColor"], 0)
        if rift and body.split("_")[3] not in "23":
            return press(keep)  # a Rift die that hits or backfires cannot be rerolled
        if not again or self.table.gamestate()["players"][str(seat + 1)]["colony_ships"] < 1:
            return press(keep)  # nothing to pay with: no choice to make

        def patch(s):
            groups = self.battle(s, position)
            index = next((i for i, g in enumerate(groups) if g[2] == seat), 0)
            cs = s["combat_state"]
            cs.update(phase="engagement_firing", initiative_idx=index, pending_target_group_player=seat,
                      pending_target_group_type=groups[index][3], pending_die_count=1, pending_die_index=0)
            cs["pending_die_values"][0] = 2 if rift else 1  # a miss
            cs["pending_die_colors"][0] = colour

        try:
            name = self.decide(patch, lambda n: n in ("COMBAT_REROLL_DIE", "COMBAT_KEEP_DIE"))[1]
        except NothingLegal:  # the engine sees nothing left to hit: the optional reroll is not bought
            return press(keep)
        return press(again if name == "COMBAT_REROLL_DIE" else keep)

    def retreat_choice(self, seat, position, speed):
        """'COMBAT_ATTACK' or 'COMBAT_RETREAT_TO_q_r' for these ships."""
        def patch(s):
            groups = self.battle(s, position)
            index = next((i for i, g in enumerate(groups) if g[2] == seat and g[4] == int(speed)), None)
            if index is None:
                raise parity.Stop("error", f"no ships at initiative {speed} on tile {position}")
            game = GamestateHelper(None, self.table.game_id)
            color = self.table.gamestate()["players"][str(seat + 1)]["color"]
            homes = [int(self.table.gamestate()["board"][p]["sector"])
                     for p in dict.fromkeys(Combat.getRetreatTiles(game, position, color))][:6]
            s["combat_state"].update(
                phase="choose_engagement_action", initiative_idx=index, pending_player=seat,
                active_ship_type=groups[index][3], retreat_destinations=(homes + [0] * 6)[:6],
                retreat_destinations_size=len(homes))

        return self.decide(patch, lambda n: n == "COMBAT_ATTACK" or n.startswith("COMBAT_RETREAT_TO_"))[1]

    def retreats(self, seat, color, position, speed):
        """Whether to announce a retreat; the destination is remembered for when the bot asks."""
        name = self.retreat_choice(seat, position, speed)
        if name == "COMBAT_ATTACK":
            return False
        self.save(**{f"retreat {position} {color} {speed}": bridge.position_of(*name.split("_")[3:])})
        return True

    def retreat_to(self, seat, color, body, bodies, press):
        position, _, speed = body.split("_")[1:4]
        prefix = f"finishRetreatingUnits_{position}_{color}_{speed}_"
        offered = [b for b in bodies if b.startswith(prefix)]
        destination = self.load().get(f"retreat {position} {color} {speed}")
        if prefix + str(destination) not in offered:
            destination = offered[0].rsplit("_", 1)[1]  # shortcut: the announced way out closed; take the first left
        return press(prefix + destination)
