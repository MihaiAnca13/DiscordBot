"""Play the same random games on the C++ engine and the bot and report the first difference in each.

    python -m ai.parity --games 20 --seed 1 --jobs 8 --actions explore,research,build,upgrade,influence,move

`pass` (with upkeep) is a family like the others; trade and colony are the bonus actions.
"""
import contextlib
import argparse
import asyncio
import copy
import json
import multiprocessing
import random
import re
import sys
import tempfile
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone

import discord

import Buttons.Move
import Buttons.Reputation
import config
import helpers.CombatHelper
import helpers.DrawHelper
import helpers.GamestateHelper
import setup.GameInit
from ai import bridge
from Buttons.Draft import DraftButtons
from Buttons.Explore import ExploreButtons
from Buttons.Influence import InfluenceButtons
from Buttons.PreGame import PreGameButtons
from helpers.CombatHelper import Combat
from helpers.DrawHelper import DrawHelper
from helpers.GamestateHelper import GamestateHelper
from Buttons.DiplomaticRelations import DiplomaticRelationsButtons
from Buttons.DiscoveryTile import DiscoveryTileButtons
from Buttons.Turn import TurnButtons
from helpers.DrawHelper import load_properties
from jproperties import Properties
from helpers import FactionData
from helpers.PlayerHelper import PlayerHelper
from helpers.ShipHelper import ship_damage_slots
from listeners.ButtonListener import ButtonListener
from setup.GameInit import GameInit
from tests.fakes import FakeChannel, FakeImage, FakeInteraction

DIE_COLOURS = {"orange": 1, "blue": 2, "red": 3, "pink": 4}  # anything else is an ion die (0)
CUBES = {"MONEY": "money", "SCIENCE": "science", "MATERIALS": "material", "ANY": "neutral", "ORBITAL": "orbital"}
STAGE_PARTS = ("ioc", "plc", "anc", "socan", "rican", "elc", "poc", "glc", "gas", "phs", "hul", "imh", "flm", "plm",
               "iom", "som", "anm")
FAMILIES = ("explore", "research", "build", "upgrade", "influence", "move", "pass", "trade", "colony", "diplomacy", "events")

class Stop(Exception):
    """Ends one game: kind is 'diff', 'uncovered' or 'error'."""

    def __init__(self, kind, field, bot=None, cxx=None):
        super().__init__(f"{kind} {field}: bot={bot!r} c++={cxx!r}")
        self.kind, self.field, self.bot, self.cxx = kind, field, bot, cxx


def quiet_rendering():
    """Image composing is slow and irrelevant here; nothing but pictures is patched out."""
    for name in list(vars(DrawHelper)):
        if name.startswith(("show_", "display_", "board_tile", "base_tile", "availableParts", "mergeLocations",
                            "faction_portrait", "player_area")):
            setattr(DrawHelper, name, staticmethod(lambda *a, **k: None))
    DrawHelper.base_tile_image_with_rotation_in_context = lambda *a, **k: FakeImage()
    helpers.DrawHelper.Image = type("Images", (), {"new": staticmethod(lambda *a, **k: FakeImage())})

    async def nothing(*args, **kwargs):
        return None
    GamestateHelper.showUpdate = nothing
    discord.ui.View.from_message = lambda message, **k: message.view  # fake messages carry no components
    GamestateHelper.saveEndRound = lambda *a, **k: None  # writes into the repo
    record_luck()


class Luck:
    """The bot's dice and reputation draws, so that C++ can be given the same ones."""
    face = None
    dice = {}  # C++ die colour -> faces in roll order
    bag = []  # the shuffled reputation bag of the latest draw
    events = []  # Black Hole and Supernova dice, in roll order


def record_luck():
    def randint(low, high):
        Luck.face = random.randint(low, high)
        return Luck.face

    def shuffle(items):
        random.shuffle(items)
        Luck.bag = items[:]

    def proxy(**replaced):
        return type("Random", (), {"__getattr__": lambda self, name: getattr(random, name),
                                   **{k: staticmethod(v) for k, v in replaced.items()}})()

    def event_die(low, high):
        Luck.events.append(random.randint(low, high))
        return Luck.events[-1]

    Buttons.Move.random = proxy(randint=event_die)
    helpers.GamestateHelper.random = proxy(randint=event_die)
    colour_name = Combat.translateColorToName

    def name_and_record(die):  # called once, right after each die is rolled
        if Luck.face is not None:
            Luck.dice.setdefault(DIE_COLOURS.get(die, 0), []).append(Luck.face)
            Luck.face = None
        return colour_name(die)

    helpers.CombatHelper.random = proxy(randint=randint)
    Buttons.Reputation.random = proxy(shuffle=shuffle)
    Combat.translateColorToName = staticmethod(name_and_record)


async def settle(coro):
    result = await coro
    while tasks := asyncio.all_tasks() - {asyncio.current_task()}:
        await asyncio.gather(*tasks)
    return result


class Table:
    """One headless bot game."""

    def __init__(self, folder, number, factions, options):
        config.gamestate_path, config.game_number = folder, number
        setup.GameInit.update_game_number = lambda: None
        ai = next((o.removeprefix("ai_") for o in options if o.startswith("ai_")), "def")
        GameInit("Parity", [[i, f"<@{i}>"] for i in range(1, 5)], ai, "rift_off" not in options,
                 "no_pass_order" not in options, "community_parts" in options, "community_rep_mod" in options,
                 community_factions=False).create_game()
        self.game_id = f"aeb{number}"
        self.channel = FakeChannel(f"{self.game_id}-actions")
        self.clock = datetime.now(timezone.utc)
        self.loop = asyncio.new_event_loop()
        self.log = []
        self.tolerated = Counter()  # bot UI gaps worked around so the game can go on
        game = GamestateHelper(None, self.game_id)
        game.setup_techs_and_outer_rim(4, "galactic_events" in options, "hyperlanes" in options)
        self.run(DraftButtons.generalSetup(self.interaction(1), game, [1, 2, 3, 4], factions))
        self.run(GamestateHelper(None, self.game_id).updateNamesAndOutRimTiles(self.interaction(1)))
        self.pre_game()

    def pre_game(self):
        """Some factions choose something before turn one: take the first option each time."""
        if "activePlayerColor" in self.gamestate():
            return
        self.run(PreGameButtons.startPreGame(GamestateHelper(None, self.game_id), self.interaction(1), [1, 2, 3, 4]))
        for _ in range(20):
            if "activePlayerColor" in self.gamestate():
                return
            custom_id, message = next((c, m) for c, m in self.offered() if c.startswith("FCID"))
            color = custom_id[4:].split("_")[0]
            seat = bridge.seat_of(self.gamestate(), color)
            self.log.append(custom_id)
            self.run(ButtonListener(None).resolveButton(self.interaction(seat + 1, custom_id, message)))
        raise Stop("uncovered", "pre-game choices did not finish", self.log[-4:])

    def run(self, coro):
        return self.loop.run_until_complete(settle(coro))

    def interaction(self, seat, custom_id=None, message=None):
        inter = FakeInteraction(self.channel, custom_id, seat, [self.game_id], message)
        inter.followup = self.channel  # followups carry buttons too
        self.clock += timedelta(seconds=10)  # the double-press guard looks at the click time
        inter.created_at = self.clock
        return inter

    def gamestate(self):
        return GamestateHelper(None, self.game_id).gamestate

    def offered(self):
        """(custom_id, message) of every live button, newest message first."""
        posts = [(message, kwargs, channel) for channel in [self.channel, *self.channel.threads]
                 for (_, kwargs), message in zip(channel.sent, channel.messages)]
        for message, kwargs, channel in sorted(posts, key=lambda post: -post[0].id):
            if message.id in channel.deleted:
                continue
            view = getattr(message, "edited", {}).get("view", kwargs.get("view"))
            message.view = view
            for button in getattr(view, "children", []):
                if not button.disabled and button.custom_id:
                    yield button.custom_id, message

    def find(self, pattern, color):
        for custom_id, message in self.offered():
            owner = re.match(r"FCID([a-z]+)_", custom_id)
            if owner and owner[1] != color:
                continue
            if re.fullmatch(pattern, custom_id[owner.end() if owner else 0:]):
                return custom_id, message
        return None

    def press(self, pattern, seat):
        optional = pattern.startswith("?")
        pattern = pattern.removeprefix("?")
        color = self.gamestate()["players"][str(seat + 1)]["color"]
        if pattern.startswith("!"):
            found = (f"FCID{color}_{pattern[1:]}", None)
        else:
            found = self.find(pattern, color)
        if not found and pattern == "addInfluenceStart":
            # the button is only shown if a sector was eligible when the action began
            self.tolerated["no Add Influence button after removing a disc"] += 1
            found = (f"FCID{color}_{pattern}", self.channel.messages[-1])
        if not found and pattern == "startExplore" and any("_blackHoleFinish_" in c for c in self.log):
            # bot bug: the turn's buttons are not posted again when a ship comes back (BlackHole.py:112)
            self.tolerated["no Explore button after a Black Hole return"] += 1
            found = (f"FCID{color}_{pattern}", self.channel.messages[-1])
        if not found and pattern.startswith(r"upgradeShip_\d+_") and self.gamestate()["players"][str(seat + 1)].get("passed"):
            # Upgrade.py:464 shows a passed player no ship buttons, even after a free removal
            self.tolerated["no ship button after a free removal in a reaction"] += 1
            ship = pattern.split("_")[2]
            found = (f"FCID{color}_upgradeShip_1_{ship}_dummy", self.channel.messages[-1])
        if not found:
            if optional:
                return False
            offered = sorted({c.split("_", 1)[-1] for c, _ in list(self.offered())[:25]})
            raise Stop("diff", "bot does not offer " + re.sub(r"\d+", "#", pattern), offered[:12], pattern)
        custom_id, message = found
        self.log.append(custom_id)
        inter = self.interaction(seat + 1, custom_id, message)
        if message is not None and message.channel is not None:
            inter.channel = inter.followup = message.channel
        self.run(ButtonListener(None).resolveButton(inter))
        return True


def patch_bot_bugs():
    """In memory only: match the bot-fix branch, and let the bot do C++'s free-standing trades."""
    async def trade_at_ratio(game, player, player_helper, interaction, button_id):
        _, source, target = button_id.split("_")[:3]
        price = FactionData.trade_value(player, source)
        # The bot trades money only while paying for a Build or Research (at money_trade_ratio), never
        # on its own, so C++'s money trades are emulated here with the rate those paths use.
        if price > player[source]:
            return
        player_helper.adjust_resource(source, -price)
        player_helper.adjust_resource(
            target, FactionData.of(player).get("money_trade_ratio", 1) if source == "money" else 1)
        game.update_player(player_helper)

    def fast_dump(value, file, **kwargs):
        """json.dump encodes in pure Python; json.dumps does the same in C. Half of a game's time."""
        file.write(json.dumps(value, **kwargs))

    parsed = {}  # the bot parses the same map files hundreds of times per game

    def load(self, file, *args, **kwargs):
        if file.name in parsed:
            self.properties = dict(parsed[file.name])
            return
        original(self, file, *args, **kwargs)
        if "tileAdjacencies_" in file.name:  # the 4p/5p tables drop neighbours of 616-622, shifting the edges
            full = Properties()
            with open("data/tileAdjacencies.properties", "rb") as complete:
                original(full, complete)
            for position in ("513", *map(str, range(616, 623))):  # "x" is an off-map edge
                self[position] = ",".join(n if n in self else "x" for n in full[position].data.split(","))
        parsed[file.name] = dict(self.properties)

    def next_initiative(game, pos, repeat=False):
        """Bot bug: once the current ships have retreated, the other side's same initiative is skipped."""
        tile = game.gamestate["board"][pos]
        speed, roller = tile.get("currentSpeed"), tile.get("currentRoller")
        attacker, defender = (Combat.sideOf(tile.get(side)) for side in ("attacker", "defender"))
        pairs = Combat.getBothCombatantShipsBySpeed(game, defender, attacker, tile["player_ships"], pos)
        tied = [pair for pair in pairs if pair[0] == speed and pair[1] in attacker]
        if not repeat and tile.get("firstShotPhase") is None and roller in defender and tied \
                and (speed, roller) not in pairs:
            return (*tied[0], False)
        return ordered(game, pos, repeat)

    async def eliminate(game, player, interaction, player_helper, delete):
        """Bot bug: an eliminated player keeps the first-player marker, and so takes the next round's turn."""
        await eliminate_player(game, player, interaction, player_helper, delete)
        heir = next(iter(game.gamestate.get("pass_order") or []), None)
        if player.get("firstPlayer") and heir:
            for seat in game.gamestate["players"].values():
                seat["firstPlayer"] = seat["player_name"] == heir
            game.update()

    def partners(game, player):
        """Bot bug (fixed in PR 425): Relations are offered while the two have Ships in each other's Sectors."""
        def forbidden(ours, theirs):
            return any(ours in (present := Combat.findPlayersInTile(game, pos))
                       and (theirs in present or tile.get("owner") == theirs)
                       for pos, tile in game.gamestate["board"].items())
        return [seat for seat in can_form(game, player)
                if not forbidden(player["color"], color := game.gamestate["players"][seat]["color"])
                and not forbidden(color, player["color"])]

    can_form = DiplomaticRelationsButtons.getPlayersWithWhichDiplomatcRelationsCanBeFormed
    DiplomaticRelationsButtons.getPlayersWithWhichDiplomatcRelationsCanBeFormed = staticmethod(partners)

    async def start_retreat(game, button_id, interaction):
        """Bot bug: the retreat penalty waits for the last group to leave, and ignores what stays behind at the
        same initiative. Attempting to retreat every Ship incurs it (rulebook.md:1475); Starbases and the
        Exiles' Orbital cannot."""
        _, pos, color, speed = button_id.split("_")[:4]
        if FactionData.has(game.getPlayerObjectFromColor(color), "honour_victorious"):
            return await announce(game, button_id, interaction)
        game.setRetreatingPenalty = lambda *a: None  # the bot's own rule
        try:
            await announce(game, button_id, interaction)
        finally:
            del game.setRetreatingPenalty
        leaving = {int(speed)} | {group for group, owner in game.getRetreatingUnits(pos) if owner == color}
        ships = Combat.getCombatantShipsBySpeed(game, color, game.gamestate["board"][pos]["player_ships"], pos)
        if all(ship[0] in leaving and ship[1] not in ("sb", "orb") for ship in ships if ship[0] < 99):
            game.setRetreatingPenalty(color, pos)

    async def check_end(game, interaction, pos, old_length):
        """Bot bug: a roll's backfire can end the battle, and repair everyone, before its hits are aimed."""
        if sys._getframe(1).f_code.co_name == "rollDice" and game.gamestate["board"][pos].get("unresolvedHits"):
            return True
        return await combat_end(game, interaction, pos, old_length)

    combat_end, Combat.checkCombatEnd = Combat.checkCombatEnd, staticmethod(check_end)

    async def assign_hit(game, button_id, interaction, button, *rest, **more):
        """Bot bug: dropping the last hit, aimed at a destroyed ship, never ends a decided battle."""
        parts = button_id.split("_")
        stale = button and not Combat.hitTargetPresent(game, parts[1], parts[3])
        await assign(game, button_id, interaction, button, *rest, **more)
        position = parts[1]
        if (stale and not game.gamestate["board"][position].get("unresolvedHits")
                and len(Combat.findSidesInTile(game, position)) < 2):
            await combat_end(game, interaction, position, len(Combat.findPlayersInTile(game, position)))

    assign, Combat.assignHitTo = Combat.assignHitTo, staticmethod(assign_hit)

    async def after_reroll(game, interaction, pos, old_length):
        """Bot bug: with rerolls still pending when the last enemy dies, declining them never ends the battle
        (the decline counts the players after the death, CombatHelper.py:2389)."""
        await lyra_next(game, interaction, pos, -1 if len(Combat.findSidesInTile(game, pos)) < 2 else old_length)

    lyra_next, Combat.continueAfterLyraReroll = Combat.continueAfterLyraReroll, staticmethod(after_reroll)

    async def declare_once(game, interaction, pos):
        """Bot bug: a roll that wins the battle checks for its end twice and offers the reputation draws again."""
        offers = game.gamestate.get("reputationOffers", {}).values()
        if not any(offer["position"] == pos and not offer["answered"] for offer in offers):
            await declare(game, interaction, pos)

    declare, Combat.declareAWinner = Combat.declareAWinner, staticmethod(declare_once)

    async def rift_backfire(game, color, interaction, pos, damage, deferEnd=False):
        """Bot bug: while bombing, one roll backfires once however many Rift dice show a 6; each die does."""
        sixes = Luck.dice.get(DIE_COLOURS_PINK, []).count(6)
        if (sys._getframe(1).f_code.co_name == "rollDice" and sixes > 1
                and game.gamestate["board"][pos].get("currentSpeed") == 1000):
            damage += sixes - 1
        await backfire(game, color, interaction, pos, damage, deferEnd=deferEnd)

    backfire, Combat.applyRiftBackfire = Combat.applyRiftBackfire, staticmethod(rift_backfire)
    announce, Combat.startToRetreatUnits = Combat.startToRetreatUnits, staticmethod(start_retreat)

    async def offer_disc(game, channel, pos, colors, message):
        """Bot bug: combat offers a disc on a Black Hole, which its Influence action excludes."""
        if "bh" not in game.gamestate["board"][pos].get("type", ""):
            await offer_influence(game, channel, pos, colors, message)

    def draws(game, position, color):
        """Bot bug: counting a battle's Reputation repairs its ships; damage stays until the Combat Phase ends,
        through bombing (rulebook.md:1508)."""
        tile = game.gamestate["board"][position]
        damage = tile.get("damage_tracker")
        count = reputation_draws(game, position, color)
        if damage:
            tile["damage_tracker"] = damage
        return count

    reputation_draws, GamestateHelper.getReputationTilesToDraw = GamestateHelper.getReputationTilesToDraw, draws

    def has_generator(player):
        shrines = player.get("shrine_in_storage")
        return "wog" in PlayerHelper(player["color"], player).getTechs() or bool(shrines) and not any(shrines[:3])

    @contextlib.contextmanager
    def every_edge(gamestate, player, positions):
        """Bot bug: Explore ignores the Wormhole Generator, which needs a wormhole on only one side of the
        shared edge (rulebook.md:591, 767). Give the player's tiles every edge while the bot works it out."""
        tiles = [gamestate["board"][t] for t in positions] if has_generator(player) else []
        edges = [tile["wormholes"] for tile in tiles]
        for tile in tiles:
            tile["wormholes"] = list(range(6))
        try:
            yield
        finally:
            for tile, own in zip(tiles, edges):
                tile["wormholes"] = own

    def explore_zones(game, player):
        with every_edge(game.gamestate, player, ExploreButtons.getListOfTilesPlayerIsIn(game, player)):
            return zones(game, player)

    def own_edge_faces(gamestate, position, player_tiles):
        """Whether one of the player's tiles has a wormhole on its edge towards the position."""
        table = "_4p" if gamestate.get("5playerhyperlane") else ""
        configs = load_properties(f"data/tileAdjacencies{table}.properties")
        return any(neighbour == position
                   and (edge + int(gamestate["board"][t]["orientation"]) // 60) % 6 in gamestate["board"][t].get("wormholes", [])
                   for t in player_tiles
                   for edge, neighbour in enumerate(gamestate["board"][t].get("adjacent") or configs.get(t)[0].split(",")))

    def orientations(drawer, tile_id, position, player_tiles, view, player):
        if not (has_generator(player) and own_edge_faces(drawer.gamestate, position, player_tiles)):
            with every_edge(drawer.gamestate, player, player_tiles):  # so only the new tile's edge decides
                return rotations(drawer, tile_id, position, player_tiles, view, player)
        # the player's own wormhole connects every rotation; one button per distinct set of edges, as the bot does
        with open("data/sectors.json") as f:
            tile = json.load(f)[tile_id]
        distinct = {}
        for turn in range(6):
            edges = frozenset((edge + turn) % 6 for edge in tile["wormholes"])
            distinct.setdefault((edges, turn if tile.get("type") == "nebula" else 0), 60 * turn)
        for rotation in distinct.values():
            view.add_item(discord.ui.Button(label=f"Rotate {rotation}",
                                 custom_id=f"FCID{player['color']}_placeTile_{position}_{tile_id}_{rotation}"))
        return view, None

    rotations, DrawHelper.draw_possible_oritentations = DrawHelper.draw_possible_oritentations, orientations

    def finish_setup(game):
        """Bot bug: starting ships are never entered in the Sector's entry order (rulebook.md:1439)."""
        problem = setup_finished(game)
        for tile_position, tile in game.gamestate["board"].items():
            for color in {ship.split("-")[0] for ship in tile.get("player_ships", [])} - {"ai"}:
                game.noteUnitEntry(color, tile_position)
        game.update()
        return problem

    setup_finished, GamestateHelper.setup_finished = GamestateHelper.setup_finished, finish_setup
    zones, ExploreButtons.getTilesToExplore = ExploreButtons.getTilesToExplore, staticmethod(explore_zones)
    offer_influence, InfluenceButtons.offerInfluenceDisc = InfluenceButtons.offerInfluenceDisc, staticmethod(offer_disc)

    adjacent_influence = InfluenceButtons.areTwoTilesAdjacent

    def adjacent_tiles(game, tile1, tile2, configs, wormhole_gen):
        """Bot bug: Influence.py:22 reads an off-map position missing from the 4p/5p adjacency table."""
        class Rows:
            def get(self, position):
                return configs.get(position) or ("x,x,x,x,x,x",)
        return adjacent_influence(game, tile1, tile2, Rows(), wormhole_gen)

    InfluenceButtons.areTwoTilesAdjacent = staticmethod(adjacent_tiles)
    eliminate_player, InfluenceButtons.eliminatePlayer = InfluenceButtons.eliminatePlayer, staticmethod(eliminate)
    ordered, Combat.nextInitiative = Combat.nextInitiative, staticmethod(next_initiative)
    TurnButtons.tradeAtRatio = staticmethod(trade_at_ratio)

    def no_rare_tech(player, tech_details):
        """rulebook.md:751: the Ancient Tech tile cannot give a Rare Tech; the bot offers them."""
        return tech_details["track"] != "any" and gainable(player, tech_details)

    def by_arrival(game, pos):
        """rulebook.md:1439: the bot takes the ship list's order as arrival order, but removing a
        ship drops the colour's oldest entry, so a first comer can end up listed last (the attacker)."""
        order = game.getCombatEntryOrder(pos)
        return sorted(listed(game, pos),  # the NPCs were there first, whatever the bot's order says
                      key=lambda color: order.index(color) if color != "ai" and color in order else -1)

    listed, Combat.findPlayersInTile = Combat.findPlayersInTile, staticmethod(by_arrival)

    def pairing(game, pos):
        """rulebook.md:1304: the player controlling the Sector always defends and battles last."""
        sides = Combat.findSidesInTile(game, pos)
        owner = game.gamestate["board"][pos].get("owner")
        sides = sorted(sides, key=lambda side: 0 if "ai" in side else 1 if owner in side else 2)[-2:]
        if len(sides) == 2 and "anc" in Combat.findShipTypesInTile(game, pos):
            for ancients, other in ((0, 1), (1, 0)):
                if "ai" in sides[ancients]:
                    allies = [color for color in sides[other]
                              if not FactionData.has(game.getPlayerObjectFromColor(color), "may_not_fight_ancients")]
                    if allies:
                        sides[other] = allies
        return sides

    Combat.currentPairing = staticmethod(pairing)

    def one_of_each_guardian(game, position, orientation, sector, owner=None):
        """rulebook.md:197 one hex per Guardian Sector; DraftButtons' list holds 271 twice."""
        guardians = ["271", "272", "273", "274"]
        placed = {tile.get("sector") for tile in game.gamestate["board"].values()}
        if sector in guardians and sector in placed:
            sector = next(spare for spare in guardians if spare not in placed)
        add_tile(game, position, orientation, sector, owner)

    add_tile, GamestateHelper.add_tile = GamestateHelper.add_tile, one_of_each_guardian

    def is_structure(game, unit, position):
        color, kind = unit.split("-")[:2]
        return kind == "mon" or kind == "orb" and not (FactionData.has(
            game.getPlayerObjectFromColor(color), "orbital_pop_ships") and Combat.exile_orbital_exists(game, position))

    def add_ships(game, unit_list, position):
        """rulebook.md:1439: the bot also dates a player's entry from their Monolith or Orbital."""
        prune_to_ships(game, position)  # an Orbital that lost its cube no longer dates its owner
        order = list(game.gamestate["board"][position].get("entryOrder", []))
        add_units(game, unit_list, position)
        if all(is_structure(game, unit, position) for unit in unit_list):
            game.gamestate["board"][position]["entryOrder"] = order
            game.update()

    def prune_to_ships(game, position):
        prune(game, position)
        tile = game.gamestate["board"].get(position, {})
        if "entryOrder" in tile:
            ships = {unit.split("-")[0] for unit in tile.get("player_ships", []) if not is_structure(game, unit, position)}
            tile["entryOrder"] = [color for color in tile["entryOrder"] if color in ships]
            # an Exiles Orbital that got its cube back is a Ship again
            tile["entryOrder"] += sorted(ships - {"ai", *tile["entryOrder"]})

    add_units, GamestateHelper.add_units = GamestateHelper.add_units, add_ships
    prune, GamestateHelper.pruneEntryOrder = GamestateHelper.pruneEntryOrder, prune_to_ships

    def retreat_tiles(game, pos, color):
        """Bot bug: retreats ignore the shrines' Wormhole Generator (rulebook.md:767, 1381)."""
        player = game.getPlayerObjectFromColor(color)
        extra = has_generator(player) and "wog" not in PlayerHelper(color, player).getTechs()
        if extra:
            player["nano_tech"].append("wog")
        try:
            return ways_out(game, pos, color)
        finally:
            if extra:
                player["nano_tech"].remove("wog")

    def endless(game, pos):
        """The bot lets an unarmed ship and a foe too weak to beat its repairs fight for ever; C++ stops at 200 rounds."""
        return stalemate(game, pos) or game.gamestate["board"][pos].get("engagementRound", 0) > 200

    stalemate, Combat.canResolveStalemate = Combat.canResolveStalemate, staticmethod(endless)
    ways_out, Combat.getRetreatTiles = Combat.getRetreatTiles, staticmethod(retreat_tiles)

    def takeable(game):
        """Bot bug: int() of the Exploded Supernova's sector name breaks every pass once a Ship is there."""
        exploded = [t for t in game.gamestate["board"].values() if t.get("sector") == "supernovaExploded"]
        kinds = [t.get("type") for t in exploded]
        for tile in exploded:
            tile["type"] = "nebula"  # like a Nebula, it takes no disc
        try:
            return unowned(game)
        finally:
            for tile, kind in zip(exploded, kinds):
                tile["type"] = kind

    unowned, Combat.findUnownedTilesToTakeOver = Combat.findUnownedTilesToTakeOver, staticmethod(takeable)

    def population_gone(game, pos):
        """rulebook.md:1490: each Population Cube counts, including later planets of the same type."""
        tile = game.gamestate["board"][pos]
        return not any(any(cubes) for key, cubes in tile.items() if "pop" in key and isinstance(cubes, list))

    GamestateHelper.is_population_gone = population_gone

    def destroy(game, target, position, destroyer):
        """Bot bug: a Supernova destroying an Orbital that never held a cube raises a KeyError in upkeep."""
        if "orb" in target and "orbital_pop" not in game.gamestate["board"][position]:
            return 0
        gained = destroy_ship(game, target, position, destroyer)
        if "orb" in target:  # without its cube the Orbital is no Ship: a new cube arrives anew
            prune_to_ships(game, position)
            game.update()
        return gained

    destroy_ship, GamestateHelper.destroy_ship = GamestateHelper.destroy_ship, destroy

    gainable = DiscoveryTileButtons.can_gain_tech
    DiscoveryTileButtons.can_gain_tech = staticmethod(no_rare_tech)
    original, Properties.load = Properties.load, load
    json.dump = fast_dump


def draw_factions(rng):
    """Four official factions on four different boards."""
    official = [key for key, f in bridge.FACTIONS.items() if f["name"] in bridge.SPECIES]
    chosen = {}
    for key in rng.sample(official, len(official)):
        chosen.setdefault(bridge.BOARDS[bridge.SPECIES[bridge.FACTIONS[key]["name"]]], key)
    return rng.sample(list(chosen.values()), 4)


def score_sources(gamestate, seat):
    """The bot's total, and what each source adds to it."""
    def total(change=lambda player: None):
        copied = copy.deepcopy(gamestate)
        change(copied["players"][seat])
        return DrawHelper(copied).get_public_points(copied["players"][seat], True)

    def drop(kind):
        return lambda player: player.update(
            reputation_track=["mixed" if kind(tile) else tile for tile in player["reputation_track"]])

    bot, removed = {"total": total()}, []
    for source, change in (
            ("ambassadors", drop(lambda tile: "-" in str(tile))),
            ("reputation", drop(lambda tile: isinstance(tile, int))),
            ("tech", lambda player: player.update(military_tech=[], grid_tech=[], nano_tech=[])),
            ("discovery", lambda player: player.update(disc_tiles_for_points=0)),
            ("traitor", lambda player: player.update(traitor=False))):
        before = total(lambda player: [step(player) for step in removed])
        removed.append(change)
        bot[source] = before - total(lambda player: [step(player) for step in removed])
    bot["board"] = bot["total"] - sum(value for source, value in bot.items() if source != "total")
    return bot


def family(name):
    name = name.removeprefix("REACTION_")
    for key in ("EXPLORE", "RESEARCH", "BUILD", "UPGRADE", "INFLUENCE", "MOVE", "PASS", "TRADE", "COLONY"):
        if name.startswith(key):
            return key.lower()
    if name.startswith(("PULSAR_", "BLACK_HOLE")):
        return "events"
    if name.startswith(("RECLAIM", "RETURN_CUBE")):
        return "influence"
    if name.startswith(("SHRINE_", "ARTIFACT_KEY")):
        return "research"
    if name.startswith("GAIN_3"):
        return "explore"
    if name.startswith(("DIPLOMACY_PROPOSE", "DIPLOMACY_ACCEPT", "DIPLOMACY_DECLINE", "DIPLOMACY_PICK", "MINOR_")):
        return "diplomacy"
    return None


def choose(actions, allowed, rng):
    groups = {}
    for action, name in actions:
        key = family(name)
        if key in allowed and "WARP" not in name:
            groups.setdefault(key, []).append((action, name))
    if not groups:
        raise Stop("uncovered", "no legal action in the chosen families", None, [n for _, n in actions][:8])
    weights = {"pass": 0.5, "trade": 0.3}
    key = rng.choices(list(groups), [weights.get(k, 1) for k in groups])[0]
    return rng.choice(groups[key])


class Game:
    def __init__(self, seed, allowed, folder, engine, options=()):
        self.rng = random.Random(seed)
        random.seed(seed)  # all of the bot's luck
        factions = draw_factions(self.rng)
        self.table = Table(folder, seed, factions, options)
        self.engine, self.allowed = engine, allowed
        self.counts, self.kinds = Counter(), Counter()
        self.moves, self.script = [], []
        gamestate = self.table.gamestate()
        species = [bridge.SPECIES[gamestate["players"][str(i)]["name"]] for i in range(1, 5)]
        engine.ask("new", seed=seed, species=species)
        self.template = engine.ask("dump")
        self.factions = factions

    def setup_differences(self):
        """Printed starting values: C++'s own setup against the bot's."""
        bot = bridge.view(bridge.export_state(self.table.gamestate(), self.template))["players"]
        return bridge.differences(bot, bridge.view(self.template)["players"])

    def scripted(self, actions):
        """The first legal action matching the script's next entry: a regex, or ("to", position) for a move."""
        step = self.script.pop(0)
        for action, name in actions:
            if isinstance(step, str) and re.fullmatch(step, name):
                return action, name
            if not isinstance(step, str) and name.startswith("MOVE_UNIT"):
                saved = self.engine.ask("dump")
                self.engine.ask("apply", id=action)
                there = self.position(self.engine.ask("dump")["state"], int(name.split("_")[2]))
                self.engine.ask("load", state=saved)
                if there == step[1]:
                    return action, name
        raise Stop("diff", "scripted action not legal in C++", str(step), [n for _, n in actions][:12])

    def start(self):
        state = bridge.export_state(self.table.gamestate(), self.template)
        self.dropped = len(self.table.gamestate()["discTiles"]) - len(state["state"]["discovery_bag"])
        self.engine.ask("load", state=state)
        self.compare()

    def compare(self, ignore=()):
        gamestate = self.table.gamestate()
        bot = bridge.view(bridge.export_state(gamestate, self.template))
        dump = self.engine.ask("dump")
        if found := [d for d in bridge.differences(bot, bridge.view(dump)) if d[0] not in ignore]:
            raise Stop("diff", *found[0])
        # Order matters here: both draw from the back.
        tiles = [1 << bridge.DISCOVERY[d] for d in gamestate["discTiles"]]
        cxx = dump["state"]["discovery_bag"]
        if tiles[self.dropped:] != cxx:
            raise Stop("diff", "discovery_bag", len(tiles) - self.dropped, len(cxx))

    def apply(self, action, name):
        self.moves.append(name)
        self.kinds[re.sub(r"_?-?\d+", "", name)] += 1  # coverage, read from --json
        self.engine.ask("apply", id=action)

    def legal_set(self, what, bot, cxx):
        if bot != cxx:
            raise Stop("diff", f"legal {what}", sorted(bot - cxx), sorted(cxx - bot))

    def returning_ship(self, seat):
        """The kind of ship C++ is bringing back from a Black Hole."""
        state = self.engine.ask("dump")["state"]
        units = state["unit_registry"]
        at_once = state["black_hole_unit"]
        unit = units[at_once] if at_once != 255 else next(
            u for u in units if u["player_id"] == seat and u["return_round"] == state["current_round"]
            and u["sector_id"] in (997, 998))
        return bridge.SHIP_ABBREVIATIONS[unit["type"]]

    def full_action(self):
        legal = self.engine.ask("legal")
        seat = legal["player"]
        context = {"seat": seat,
                   "discs": self.table.gamestate()["players"][str(seat + 1)]["influence_discs"]}
        done = 0
        while True:
            # the bot offers no way to finish an Action before its first activation (Influence aside)
            actions = [a for a in legal["actions"]
                       if done or not a[1].endswith("_STOP") or a[1] == "INFLUENCE_STOP"]
            if context.get("verb") and not done:  # trading away the price would strand the Action
                actions = [a for a in actions if not a[1].startswith("TRADE_")]
            player = PlayerHelper(str(seat + 1), self.table.gamestate()["players"][str(seat + 1)])
            action, name = self.scripted(actions) if self.script else choose(actions, self.allowed, self.rng)
            if not self.script and (passing := next((a for a in actions if a[1] == "PASS"), None)):
                # Random players would go bankrupt in round one: pass while there is still money for upkeep.
                if player.stats["money"] + player.money_income() - player.upkeepCosts() < 3 and self.rng.random() < 0.9:
                    action, name = passing
            verbs = ("RESEARCH", "BUILD", "UPGRADE", "INFLUENCE", "EXPLORE", "MOVE")
            done += not name.startswith(("REACTION_", "TRADE_", "COLONY_", "DIPLOMACY_", "MINOR_", "PULSAR_",
                                         "BLACK_HOLE")) and name not in verbs
            context["free"] = name.startswith("PULSAR_") or (context.get("free") and name not in verbs)
            if name.startswith("EXPLORE_ZONE"):
                self.explore_draw(action, name, legal, context)
            elif name.startswith("EXPLORE_") and name != "EXPLORE_STOP" and context.get("sector"):
                self.explore_step(action, name, legal, context)
            elif name.startswith("MOVE_UNIT"):
                self.move_step(action, name, context)
            else:
                if name.startswith("BLACK_HOLE_RETURN"):
                    context["returning"] = self.returning_ship(seat)
                if name == "EXPLORE_DISCOVERY_VP":
                    self.count_lost_home_offer(seat)
                if name.startswith("DIPLOMACY_PROPOSE"):  # ends the ship's movement
                    self.finish_move(self.engine.ask("dump")["state"], context)
                if not name.endswith("_STOP"):
                    presser = legal["player"]  # in diplomacy the partner answers
                    for pattern in bridge.to_presses(name, self.table.gamestate(), context):
                        self.table.press(pattern, presser)
                self.apply(action, name)
                if name.startswith("COLONY_") and context.get("verb") == "Move" and "moving" not in context:
                    # a cube on an Exiles Orbital can free a pinned ship: list the movable ships again
                    self.table.press(f"!startMove_{8 if context['free'] else context.get('moves', 0) + 1}", seat)
                if name == "EXPLORE_DISCOVERY_REWARD":  # a shrine's, won outside exploring
                    self.take_granted_tech(seat)
            self.counts[family(name)] += 1
            after = self.engine.ask("dump")["state"]
            if name == "MOVE_STOP":
                self.finish_move(after, context)
            if name.startswith("UPGRADE_") and name != "UPGRADE_STOP":
                self.check_blueprints(seat)
            legal = self.engine.ask("legal")
            if (name.startswith(("TRADE", "COLONY")) and not context.get("verb")) or name.endswith("PASS"):
                break
            if legal["player"] == seat and any(n == "EXPLORE_DISCOVERY_VP" for _, n in legal["actions"]):
                continue  # a home tile is still open: the bot draws a second one once this is answered
            if after["current_player"] != seat or after["current_phase"] != "action":
                break
            # with everyone else eliminated the same player is next: the turn menu marks the end of the Action
            if done and any(n == "PASS" for _, n in legal["actions"]):
                break
        self.finish_action(seat, context)
        if self.engine.ask("dump")["state"]["current_phase"] != "action":
            self.upkeep()
        self.compare()

    @staticmethod
    def position(state, unit):
        sector_id = state["unit_registry"][unit]["sector_id"]
        return next(bridge.BY_COORD[(i - 7, j - 7)] for i, row in enumerate(state["galaxy"])
                    for j, s in enumerate(row) if s["sector_id"] == sector_id)

    def finish_move(self, state, context):
        """The bot moves a ship in one press, C++ one hex at a time: press when its activation ends."""
        if "moving" not in context:
            return
        unit, origin = context.pop("moving")
        destination = self.position(state, unit)
        if destination != origin:  # a there-and-back activation is no move to the bot
            context["moves"] = context.get("moves", 0) + 1
            # the bot numbers a Pulsar's move 8: it spends no activation
            for pattern in bridge.move_presses(8 if context.get("free") else context["moves"], origin, destination,
                                               state["unit_registry"][unit]["type"]):
                self.table.press(pattern, context["seat"])

    def move_step(self, action, name, context):
        unit = int(name.split("_")[2])
        before = self.engine.ask("dump")["state"]
        if context.get("moving", (unit,))[0] != unit:
            self.finish_move(before, context)
        context.setdefault("moving", (unit, self.position(before, unit)))
        Luck.events.clear()
        self.apply(action, name)
        after = self.engine.ask("dump")["state"]
        if self.engine.ask("legal")["chance"]:  # the ship entered a Black Hole
            self.finish_move(after, context)  # the bot rolls as the ship arrives
            self.apply(Luck.events.pop(0), "BLACK_HOLE_ROLL")
            return
        if after["move_state"]["active_unit_idx"] != unit or after["current_player"] != context["seat"]:
            self.finish_move(after, context)

    def check_blueprints(self, seat):
        """Upgrades show at once, so compare them before the Action ends."""
        ships = lambda state: bridge.view(state)["players"][f"seat{seat + 1}"]
        bot = ships(bridge.export_state(self.table.gamestate(), self.template))
        cxx = ships(self.engine.ask("dump"))
        if bot.get("eliminated"):
            return
        for ship in bridge.SHIPS:
            if found := bridge.differences(bot[ship], cxx[ship], f"players.seat{seat + 1}.{ship}"):
                raise Stop("diff", *found[0])

    def explore_draw(self, action, name, legal, context):
        seat = context["seat"]
        color = self.table.gamestate()["players"][str(seat + 1)]["color"]
        bot = {c.rsplit("_", 1)[1] for c, _ in self.table.offered() if c.startswith(f"FCID{color}_exploreTile_")}
        if context.get("explored"):
            self.table.press("startExplore2", seat)
        offered = self.table.find(r"exploreTile_\d+", color)
        if offered:
            newest = offered[1]
            bot = {c.rsplit("_", 1)[1] for c, m in self.table.offered() if m is newest and "_exploreTile_" in c}
        cxx = {bridge.position_of(*n.split("_")[2:]) for _, n in legal["actions"] if n.startswith("EXPLORE_ZONE")}
        self.legal_set("explore zones", bot, cxx)
        position = bridge.position_of(*name.split("_")[2:])
        self.table.press(f"exploreTile_{position}", seat)
        options = [c.split("_", 1)[1] for c, _ in self.table.offered()
                   if c.startswith(f"FCID{color}_exploreTile_{position}_")]  # Draco: two tiles to pick from
        discard = self.table.find(r"discardTile_\d+", color)
        if options:
            sectors = options[0].split("_")[2:]
        elif discard:
            sectors = [discard[0].rsplit("_", 1)[1]]
        else:
            raise Stop("uncovered", "explore draw without a tile", position)
        self.apply(action, name)
        for number, sector in enumerate(sectors):
            if number:
                self.apply(self.named_action("EXPLORE_DRAW_AGAIN"), "EXPLORE_DRAW_AGAIN")
            draw = f"EXPLORE_DRAW_SECTOR_{sector}"
            self.apply(self.named_action(draw), draw)
        if len(sectors) == 2:
            chosen = self.rng.randrange(2)
            sector = sectors[chosen]
            self.table.press(f"exploreTile_{position}_{sector}_{sectors[1 - chosen]}", seat)
            pick = f"EXPLORE_SELECT_TILE_{chosen}"
            self.apply(self.named_action(pick), pick)
        elif "EXPLORE_SKIP_SECOND" in {n for _, n in self.engine.ask("legal")["actions"]}:
            self.apply(self.named_action("EXPLORE_SKIP_SECOND"), "EXPLORE_SKIP_SECOND")
        context.update(sector=sector, position=position, explored=True)

    def named_action(self, name):
        legal = {n: a for a, n in self.engine.ask("legal")["actions"]}
        if name not in legal:
            raise Stop("diff", "legal explore draw", name, sorted(legal)[:12])
        return legal[name]

    def explore_step(self, action, name, legal, context):
        seat, sector, position = context["seat"], context["sector"], context["position"]
        color = self.table.gamestate()["players"][str(seat + 1)]["color"]
        if name == "EXPLORE_DISCARD":
            self.table.press(f"discardTile_{sector}", seat)
        elif name.startswith("EXPLORE_ROT_"):
            offered = {bridge.wormholes(int(sector), bridge.rotation_of(c.rsplit("_", 1)[1])): c.rsplit("_", 1)[1]
                       for c, _ in self.table.offered() if c.startswith(f"FCID{color}_placeTile_{position}_{sector}_")}
            cxx = {bridge.wormholes(int(sector), int(n.rsplit("_", 1)[1]))
                   for _, n in legal["actions"] if n.startswith("EXPLORE_ROT_")}
            self.legal_set("explore rotations (wormhole masks)", set(offered), cxx)
            rotation = int(name.rsplit("_", 1)[1])
            chosen = offered[bridge.wormholes(int(sector), rotation)]
            if sector in ("295", "395"):  # every rotation has the same edges, but the Subsectors turn with it
                chosen = bridge.orientation_of(rotation)
            self.table.press(f"placeTile_{position}_{sector}_{chosen}", seat)
        elif name == "EXPLORE_CLAIM_YES":
            self.table.press(f"addInfluenceFinish_{position}", seat)
        elif name == "EXPLORE_CLAIM_NO":
            self.table.press(f"?declineInfluence_{position}", seat)
        elif name == "EXPLORE_DISCOVERY_REWARD":
            context["discovery"] = True
            self.table.press(rf"usedDiscForAbility_[a-z]+_{position}", seat)
        elif name == "EXPLORE_DISCOVERY_VP":
            self.table.press(f"keepDiscForPoints_{position}", seat)
        elif name == "EXPLORE_DISCOVERY_UPGRADE_STORE":
            self.table.press("saveDiscoveryPart", seat)
        elif name != "EXPLORE_PLACE":
            raise Stop("uncovered", name)
        bag = self.engine.ask("dump")["state"]["discovery_bag"]
        self.apply(action, name)
        if name == "EXPLORE_DISCOVERY_REWARD":
            self.take_granted_tech(seat)
        if name.startswith("EXPLORE_ROT_"):
            self.face_down_tiles_back_to_bag(bag)

    def count_lost_home_offer(self, seat):
        """Bot bug: it still offers to use a home tile after the Starting Sector is lost."""
        game = GamestateHelper(None, self.table.game_id)
        player = game.gamestate["players"][str(seat + 1)]
        position = game.getLocationFromID(player["home_planet"])
        if (position not in player["owned_tiles"]
                and self.table.find(rf"usedDiscForAbility_(mon|orb|cru|wap)_{position}", player["color"])):
            self.table.tolerated["home discovery offered without the Starting Sector"] += 1

    def take_granted_tech(self, seat):
        """C++ picks the Ancient Tech itself; press the matching choice if the bot asks."""
        bot = bridge.view(bridge.export_state(self.table.gamestate(), self.template))["players"][f"seat{seat + 1}"]
        cxx = bridge.view(self.engine.ask("dump"))["players"][f"seat{seat + 1}"]
        for track in ("military", "grid", "nano"):
            for name in set(cxx[f"{track}_tech"]) - set(bot[f"{track}_tech"]):
                self.table.press(bridge.tech_button(name, track), seat)

    def face_down_tiles_back_to_bag(self, bag):
        """C++ picks a sector's Discovery Tile at placement, the bot when claimed: restore the bag."""
        state = self.engine.ask("dump")
        placed = [s for row in state["state"]["galaxy"] for s in row if s["sector_id"] and s["discovery_tile"]]
        for sector in placed:
            sector["discovery_tile"] = 0
        if placed:  # a Nebula takes two tiles, skipping some: putting them back one by one reorders the bag
            state["state"]["discovery_bag"] = bag
            self.engine.ask("load", state=state)

    def finish_action(self, seat, context):
        if "system" in context:
            for pattern in bridge.close_build(context):
                self.table.press(pattern, seat)
        if context.get("verb") == "Influence":
            self.table.press("finishInfluenceAction", seat)
        elif context.get("verb") == "Move" and not context.get("moves"):
            self.table.press("!finishAction", seat)  # the bot posts no button until a ship has moved
        elif context.get("verb"):
            self.table.press("finishAction", seat)
        if context.get("verb"):
            self.table.press("endTurn", seat)
        helper = GamestateHelper(None, self.table.game_id)
        player = PlayerHelper(str(seat + 1), helper.gamestate["players"][str(seat + 1)])
        if (context.get("verb") == "Upgrade" and not context["free"]
                and player.stats["influence_discs"] == context["discs"]):
            # bot bug: an Upgrade that only removes parts costs no disc (fixed in PR 425)
            self.table.tolerated["no disc for a removal-only upgrade"] += 1
            player.spend_influence_on_action(context["verb"].lower())
            helper.update_player(player)

    def combat(self):
        Fight(self).run()

    def upkeep(self):
        """Run the bot's upkeep first, so C++ can be told which techs it drew."""
        state = self.engine.ask("dump")
        legal = self.engine.ask("legal")
        if state["state"]["current_phase"] == "combat":
            self.combat()
            for seat, player in enumerate(self.engine.ask("dump")["state"]["players"]):
                if player["eliminated"] and not self.table.press("?eliminatePlayer", seat):
                    # bot bug: it only offers this as the last disc comes off, not when the last Ship dies (rulebook.md:1591)
                    if not self.table.gamestate()["players"][str(seat + 1)].get("eliminated"):
                        self.table.tolerated["no elimination offered after losing the last Ship"] += 1
                        self.table.press("!eliminatePlayer", seat)
            # the bot keeps the damage counters until runUpkeep wipes them; C++ repairs as the battle ends
            helper = GamestateHelper(None, self.table.game_id)
            for tile in helper.gamestate["board"].values():
                tile.pop("damage_tracker", None)
            helper.update()
            if (all(p["eliminated"] for p in self.engine.ask("dump")["state"]["players"])
                    and self.engine.ask("legal")["terminal"]):
                # C++ marks an all-eliminated game over as round 9 at once; run the bot's cleanup, then
                # take its random tech draw as the referee's, as normal upkeep does.
                self.table.press("runUpkeep", 0)
                dump = self.engine.ask("dump")
                bot_state = bridge.export_state(self.table.gamestate(), self.template)["state"]
                dump["state"]["tech_bag"] = bot_state["tech_bag"]
                dump["state"]["tech_tray"] = bot_state["tech_tray"]
                self.engine.ask("load", state=dump)
                self.compare(ignore=("phase", "current_player", "round"))
                self.compare_scores()
                raise Stop("end", "all players eliminated, equal scores")
            self.compare(ignore=("phase", "current_player"))
            state, legal = self.engine.ask("dump"), self.engine.ask("legal")
        for position, offer in list(self.table.gamestate().get("influenceOffers", {}).items()):
            for color in offer["colors"]:  # C++ asks nobody without a free disc, but bankruptcy can return one
                self.table.press(f"?declineInfluence_{position}", bridge.seat_of(self.table.gamestate(), color))
        for color in self.table.gamestate().get("peopleToCheckWith", []):
            self.table.press("?readyForUpkeep", bridge.seat_of(self.table.gamestate(), color))
        held = self.table.gamestate()["available_techs"]
        rounds = self.table.gamestate().get("roundNum", 1)
        # Walk C++ through upkeep first (bankruptcies are settled on both), then redo it with the bot's tech draws.
        applied, later = self.walk_upkeep()
        Luck.events.clear()
        # the bot checks Supernovas in board order, C++ by Sector number
        exploding = [t["sector"] for t in self.table.gamestate()["board"].values() if t.get("type") == "supernova"]
        self.table.press("runUpkeep", legal["player"])
        supernova = {sector: Luck.events[2 * i:2 * i + 2] for i, sector in enumerate(exploding)}
        if self.table.gamestate().get("roundNum", 1) == rounds:
            gamestate = self.table.gamestate()
            raise Stop("diff", "upkeep blocked by the bot",
                       {key: gamestate.get(key) for key in ("influenceOffers", "peopleToCheckWith")},
                       [content[:200] for content, _ in self.table.channel.sent if content][-2:])
        for name, seat in later:
            for pattern in bridge.to_presses(name, self.table.gamestate(), {"seat": seat}):
                self.table.press(pattern, seat)
        order = self.table.gamestate()["available_techs"][len(held):]
        bag = state["state"]["tech_bag"]
        bits = [bridge.tech_bit(t) for t in order]
        for bit in bits:
            bag.remove(bit)
        state["state"]["tech_bag"] = bag + bits[::-1]  # C++ draws from the back
        self.engine.ask("load", state=state)
        for action, name in applied:
            self.apply(action, name)
        self.supernovas(supernova)
        self.counts["upkeep"] += 1
        self.kinds["SUPERNOVA_EXPLODED"] += len(exploding) - sum(t.get("type") == "supernova"
                                                               for t in self.table.gamestate()["board"].values())
        if self.engine.ask("legal")["terminal"]:
            all_out = all(p["eliminated"] for p in self.engine.ask("dump")["state"]["players"])
            self.compare(ignore=("current_player", "phase", "round") if all_out else ("current_player", "phase"))
            self.compare_scores()
            raise Stop("end", "both games reached the end with equal scores")
        self.compare()
        self.compare_scores()

    def supernovas(self, dice):
        """C++ rolls Supernovas last: give it the bot's dice, then place the cubes of an exploded Sector."""
        while self.engine.ask("dump")["state"]["current_phase"] != "action":
            legal = self.engine.ask("legal")
            if legal["terminal"]:
                return
            if legal["chance"]:
                placed = {s["sector_id"] for row in self.engine.ask("dump")["state"]["galaxy"] for s in row}
                first, second = dice.pop(next(s for s in ("397", "398") if s in dice and int(s) in placed))
                self.apply(6 * (first - 1) + second - 1, "SUPERNOVA_ROLL")
                self.counts["events"] += 1
                continue
            action, name = self.rng.choice(legal["actions"])
            for pattern in bridge.to_presses(name, self.table.gamestate(), {"seat": legal["player"]}):
                self.table.press(pattern, legal["player"])
            self.apply(action, name)

    def compare_scores(self):
        gamestate = self.table.gamestate()
        for seat, cxx in enumerate(self.engine.ask("score")["scores"]):
            if gamestate["players"][str(seat + 1)].get("eliminated"):
                continue
            bot = score_sources(gamestate, str(seat + 1))
            # The engine files the two bonus Discovery tiles under discovery; the bot's score puts
            # "a VP per 3 reputation VP" with reputation and "a VP per artifact Sector" with the board.
            stats = gamestate["players"][str(seat + 1)]
            kept = 2 * stats.get("disc_tiles_for_points", 0)
            rep_third = cxx["reputation_vp"] // 3 if "rep" in stats.get("discoveryTileBonusPointTiles", []) else 0
            theirs = {"reputation": cxx["reputation_vp"] + rep_third,
                      "ambassadors": cxx["ambassador_vp"] + cxx["minor_species_vp"],
                      "tech": cxx["tech_track_vp"], "discovery": kept, "traitor": cxx["traitor_vp"],
                      "board": cxx["sector_vp"] + cxx["monolith_vp"] + cxx["species_vp"]
                      + cxx["discovery_vp"] - rep_third - kept,
                      "total": cxx["total_vp"]}
            for source in theirs:
                if bot[source] != theirs[source]:
                    raise Stop("diff", f"score {source}", bot, (theirs, gamestate["players"][str(seat + 1)]["name"]))
            self.counts["scores compared"] += 1

    def walk_upkeep(self):
        """The C++ upkeep actions, and the bot presses that must wait until its upkeep has run."""
        applied, later = [], []
        while self.engine.ask("dump")["state"]["current_phase"] != "action":
            legal = self.engine.ask("legal")
            if legal["terminal"]:
                break
            if legal["chance"]:  # the Supernovas come last and take the bot's dice
                break
            seat = legal["player"]
            names = {name: action for action, name in legal["actions"]}
            done = next((n for n in ("UPKEEP_COLONY_DONE", "UPKEEP_PAY_DONE") if n in names), None)
            stats = self.table.gamestate()["players"][str(seat + 1)]
            broke = PlayerHelper(str(seat + 1), stats).checkBankrupt()
            if done:
                if done == "UPKEEP_PAY_DONE" and broke:
                    raise Stop("diff", "solvency: C++ lets a player the bot calls bankrupt pay", stats["money"])
                name = done
            else:
                name = self.rng.choice(sorted(names))
                # the bot asks for a track at once when a disc comes off, but only after upkeep for graveyard cubes
                if name.startswith("RETURN_CUBE") and self.engine.ask("dump")["state"]["current_phase"] != "upkeep":
                    later.append((name, seat))
                else:
                    if not broke and not name.startswith("RETURN_CUBE"):
                        raise Stop("diff", "solvency: C++ calls a player bankrupt, the bot does not", stats["money"],
                                   sorted(names))
                    for pattern in bridge.to_presses(name, self.table.gamestate(), {"seat": seat}):
                        # the bot only posts this button for one bankrupt player at a time
                        self.table.press("!" + pattern if pattern == "removeInfluenceStart" else pattern, seat)
                    self.counts["bankruptcy " + family(name)] += 1
            applied.append((names[name], name))
            self.engine.ask("apply", id=names[name])
            for seat, after in enumerate(self.engine.ask("dump")["state"]["players"]):
                if after["eliminated"] and not self.table.gamestate()["players"][str(seat + 1)].get("eliminated"):
                    if not self.table.press("?eliminatePlayer", seat):
                        self.table.press("!eliminatePlayer", seat)
        return applied, later


# ------------------------------------------------------------------ combat

DIE_COLOURS_PINK = 4
NO_PLAYER = 254  # kNoPlayer in combat.h; 255 is the AI
RIFT_FACES = {1: 6, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5}  # bot face -> C++ face with the same effect
RIFT_DAMAGE = {3: 1, 4: 2, 5: 3}  # by C++ face


class Fight:
    """Drives one Combat Phase: C++ asks for dice and decisions, the bot's buttons supply and mirror them."""

    def __init__(self, game):
        self.game, self.table, self.engine = game, game.table, game.engine
        self.shooter, self.volley = "nobody", []
        self.retreats = {}  # (position, colour, bot speed) -> where those ships are heading
        self.rolled = set()  # positions where the bot was asked to roll
        self.popped = None  # sector of the latest bombing roll, whose spare dice C++ does not ask for
        self.sector = None
        self.pairing = None
        Luck.dice.clear()

    def run(self):
        for _ in range(2000):
            dump = self.engine.ask("dump")
            state = dump["state"]
            if state["current_phase"] != "combat":
                self.take_empty_discs()
                self.keep_rift_dice()
                self.complete_retreats()  # C++ has nothing left to fight; the bot may still hold a retreat
                left = {c: f for c, f in Luck.dice.items() if f and not self.popped}
                self.drop_spent_dice()
                if left and any(Luck.dice.values()):
                    raise Stop("diff", "combat: bot rolled dice C++ never asked for", left, None)
                return
            legal = self.engine.ask("legal")
            combat = state["combat_state"]
            pair = (combat["active_sector_id"], combat["current_attacker_id"], combat["current_defender_id"])
            if pair != self.pairing:
                self.pairing = pair
                if any(Luck.dice.values()):  # spare dice of a finished pairing, unless the bot scored with one
                    self.compare_ships()
                    self.table.tolerated["bot rolled for a ship with nothing left to shoot"] += 1
                    Luck.dice.clear()
            actions = {name: action for action, name in legal["actions"]}
            if legal["chance"]:
                first = next(iter(actions))
                if first.startswith("COMBAT_ROLL"):
                    self.roll(state, combat, actions)
                elif first.startswith("REP_DRAW"):
                    self.draw(combat, actions)
                else:
                    raise Stop("uncovered", "combat chance node", None, first)
            else:
                self.decide(state, combat, actions)
        raise Stop("uncovered", "combat does not end", None, list(actions))

    def apply(self, actions, name):
        self.game.apply(actions[name], name)
        self.game.counts["combat " + re.sub(r"_-?\d.*", "", name.removeprefix("COMBAT_")).lower()] += 1

    def color(self, seat):
        return "ai" if seat == 255 else self.table.gamestate()["players"][str(seat + 1)]["color"]

    def position(self, state, sector_id):
        for q, row in enumerate(state["galaxy"]):
            for r, sector in enumerate(row):
                if sector["sector_id"] == sector_id:
                    return bridge.position_of(q - 7, r - 7)

    def take_forced_hits(self):
        """The bot still asks when only one kind of ship is left to take a hit; C++ does not."""
        for _ in range(100):
            waiting = sorted(self.prompts(r"assignHitTo_.*"), key=lambda prompt: prompt[1].id)
            gamestate = self.table.gamestate()
            for body, message in waiting:
                tile = gamestate["board"][body.split("_")[1]]
                present = {s.removesuffix("adv") for s in tile["player_ships"]}
                targets = [b for b, m in waiting
                           if m is message and b.split("_")[3].split(":")[0].removesuffix("adv") in present]
                gone = not targets and tile.get("unresolvedHits")  # every ship it offers is already destroyed
                if gone:
                    targets = [body]
                if gone or len({b.split("_")[3].split(":")[0] for b in targets}) == 1:
                    self.press_as(re.escape(targets[0]), body.split("_")[2])
                    break
            else:
                return

    def take_empty_discs(self):
        """C++ removes the disc from an emptied Sector itself (rulebook p.21); the bot posts a button."""
        done = set()
        for custom_id, _ in list(self.table.offered()):
            button = re.fullmatch(r"FCID([a-z]+)_(removeInfluenceFinish_(\d+)_graveYard)", custom_id)
            if button and button[3] not in done and self.table.gamestate()["board"][button[3]].get("owner"):
                done.add(button[3])
                self.press_as(re.escape(button[2]), button[1])

    def drop_spent_dice(self):
        """The bot rolls every Ship of an initiative at once; C++ stops when a side has no target left."""
        if not self.popped and any(Luck.dice.values()) and all(map(self.one_sided, self.rolled)):
            self.table.tolerated["bot rolled for a ship with nothing left to shoot"] += 1
            Luck.dice.clear()

    def pair_beaten(self, state, combat):
        """Whether a side of the current battle has no ships left on the bot's board."""
        position = self.position(state, combat["active_sector_id"])
        present = {s.split("-")[0] for s in self.table.gamestate()["board"][position]["player_ships"]}
        pair = {combat["current_attacker_id"], combat["current_defender_id"]} - {NO_PLAYER}
        return len(present) < 2 or not {self.color(seat) for seat in pair} <= present

    def one_sided(self, position):
        """Whether a side of the bot's current battle there has no ships left; a third party may still wait."""
        tile = self.table.gamestate()["board"][position]
        present = {s.split("-")[0] for s in tile["player_ships"]}
        return len(present) < 2 or not all(present & set(tile.get(side, present)) for side in ("attacker", "defender"))

    def rift_buttons(self, faces):
        """Lyra's buttons for Rift dice still waiting on her; an answered die's button can stay on screen."""
        board = self.table.gamestate()["board"]
        return [body for body, _ in self.prompts(rf"resolveLyraRiftRoll_\d+[bc]?_[a-z]+_{faces}_.*")
                if body.split("_")[6] in board[body.split("_")[1]].get("pendingRiftDice", {})]

    def keep_rift_dice(self):
        """A Rift die that hits or backfires cannot be rerolled; the bot still asks Lyra to resolve it."""
        waiting = self.rift_buttons("[1456]")
        # Bot bug: bombing splits a 6 into three hits, and Lyra's path lets each of them backfire.
        splits = sorted((b for b in waiting if b.split("_")[3:5] == ["6", "1000"]), key=lambda b: int(b.split("_")[6]))
        if extra := [b for i, b in enumerate(splits) if i % 3]:
            helper = GamestateHelper(None, self.table.game_id)
            for body in extra:
                tile = helper.gamestate["board"][body.split("_")[1]]
                if tile.get("pendingRiftDice", {}).pop(body.split("_")[6], None):
                    tile["unresolvedHits"] = max(tile.get("unresolvedHits", 0) - 1, 0)
            helper.update()
            self.table.tolerated["a bombing Rift 6 backfiring three times for Lyra"] += 1
        for body in waiting:
            if body not in extra:
                self.press_as(body, body.split("_")[2])

    def complete_retreats(self):
        """The bot asks for the destination when the ships' turn comes round again; C++ took it up front."""
        for (origin, color, speed), destination in list(self.retreats.items()):
            for _ in range(8):
                prompt = next((p for p, _ in self.prompts(
                    rf"finishRetreatingUnits_{origin}_{color}_{speed}_{destination}")), None)
                if prompt:
                    self.press_as(prompt, color)
                    del self.retreats[origin, color, speed]
                    break
                ships = self.table.gamestate()["board"][origin]["player_ships"]
                # destroyed before it could leave, or the battle ended first
                if not any(s.startswith(f"{color}-") for s in ships) or len(Combat.findPlayersInTile(
                        GamestateHelper(None, self.table.game_id), origin)) < 2:
                    del self.retreats[origin, color, speed]
                    break
                # C++ has moved the ships: ships without weapons still stand between the bot and that turn
                combat = self.engine.ask("dump")["state"]["combat_state"]
                waiting = combat["retreating_players"][:combat["retreating_group_count"]]
                roll = next(self.prompts(rf"rollDice_{origin}_[a-z]+_(?!1000_)\d+_deleteMsg(_spine\w+)?"), None)
                if not roll or bridge.seat_of(self.table.gamestate(), color) in waiting:
                    break
                dice = sum(map(len, Luck.dice.values()))
                self.press_as(re.escape(roll[0]), roll[0].split("_")[2])
                if sum(map(len, Luck.dice.values())) != dice:
                    raise Stop("diff", "combat battle order", roll[0], f"{color} to leave {origin}")

    def resolve_stalemates(self):
        """C++ destroys the unarmed attacker after 20 idle rounds (rulebook.md:1429); the bot has a button."""
        units = self.engine.ask("dump")["state"]
        for custom_id, _ in list(self.table.offered()):
            button = re.fullmatch(r"FCID([a-z]+)_(resolveStalemate_(\d+)_[a-z]+)", custom_id)
            if not button:
                continue
            seat = bridge.seat_of(self.table.gamestate(), button[1])
            left = any(u["player_id"] == seat and self.position(units, u["sector_id"]) == button[3]
                       for u in units["unit_registry"] if u["sector_id"] != 999)
            if not left:
                if self.table.gamestate()["board"][button[3]].get("engagementRound", 0) > 200:
                    self.table.tolerated["no end to a battle of 200 rounds"] += 1
                self.press_as(re.escape(button[2]), button[1])

    def compare_ships(self):
        self.keep_rift_dice()
        self.decline_unpayable()
        self.take_forced_hits()
        self.keep_unpayable_rift()
        self.complete_retreats()
        self.resolve_stalemates()  # after the retreats: ships that left were not destroyed
        gamestate = self.table.gamestate()
        bot = bridge.view(bridge.export_state(gamestate, self.game.template))
        cxx = bridge.view(self.engine.ask("dump"))
        for key in ("ships",):
            owners = Counter(name.split(" at ")[1] for name in {f"{n.split()[0]} at {n.split()[-1]}" for n in cxx[key]})
            for view in (bot, cxx):  # a finished battle is repaired at different moments
                view[key] = {n: d if owners[n.split()[-1]] > 1 else len(d) for n, d in view[key].items()}
            if found := bridge.differences(bot[key], cxx[key], key):
                stats = {f"{p['id'] + 1} {bridge.SHIPS[i]}": b["total_stats"] for p in self.engine.ask("dump")["state"]
                         ["players"] for i, b in enumerate(p["blueprints"])}
                ship = found[0][0].split()[1:2]
                asking = [body for body, _ in self.prompts(r"assignHitTo_.*")]
                if asking:
                    self.shooter += f", bot still asks to aim {asking[:3]}"
                raise Stop("diff", f"combat ships after {self.shooter}: {found[0][0]} volley={self.volley}",
                           found[0][1], (found[0][2], {k: v for k, v in stats.items() if ship and k.split()[0]
                                                       == found[0][0].split()[0][-1] and ship[0].lower()[:5] in k}))

    def prompts(self, pattern):
        for custom_id, message in self.table.offered():
            owner = re.match(r"FCID([a-z]+)_", custom_id)
            body = custom_id[owner.end() if owner else 0:]
            if re.fullmatch(pattern, body):
                yield body, message

    def press_as(self, pattern, color):
        """Press for a colour; the AI's buttons are pressed by any player."""
        seat = 0 if color == "ai" else bridge.seat_of(self.table.gamestate(), color)
        self.table.press(pattern, seat)

    def pass_unarmed(self, state, combat, color):
        """The bot asks ships without weapons to roll before it moves on; C++ skips them.

        Returns the battle's position and the bot's initiative for the ships C++ is asking about."""
        self.complete_retreats()  # a retreat of an earlier initiative may be the bot's current prompt
        position = self.position(state, combat["active_sector_id"])
        helper = GamestateHelper(None, self.table.game_id)
        ship = bridge.SHIP_ABBREVIATIONS[combat["active_ship_type"]]
        ships = helper.gamestate["board"][position]["player_ships"]
        speed = next((s for s, kind, _ in Combat.getCombatantShipsBySpeed(helper, color, ships, position)
                      if kind in (ship, "orb" if ship == "sb" else ship) and not 90 < s < 1000), None)
        for _ in range(8):  # newest first: stale buttons of earlier turns stay on screen
            prompt = next(self.prompts(rf"rollDice_{position}_[a-z]+_(?!1000_)\d+_deleteMsg(_spine\w+)?"), None)
            if not prompt or prompt[0].split("_")[2:4] == [color, str(speed)]:
                break
            self.press_as(re.escape(prompt[0]), prompt[0].split("_")[2])
            if any(Luck.dice.values()):
                raise Stop("diff", "combat battle order", prompt[0], f"{color} {ship} to act")
        return position, speed

    def roll(self, state, combat, actions):
        shooter = self.color(combat["pending_target_group_player"])
        ship = bridge.SHIP_ABBREVIATIONS[combat["pending_target_group_type"]]
        index = next(i for i in range(combat["pending_die_count"]) if combat["pending_die_values"][i] == 0)
        colour = combat["pending_die_colors"][index]
        pop = combat["pop_attack_sector_id"] if combat["pending_dice_pop_attack"] else None
        if combat["active_sector_id"] != self.sector:  # ships of the last battle left without targets
            self.drop_spent_dice()
            self.sector = combat["active_sector_id"]
        if pop != self.popped:
            if self.popped:
                Luck.dice.clear()  # the bot rolled every ship at once; C++ stops when the cubes are gone
            self.drop_spent_dice()
            self.popped = pop
        if not Luck.dice.get(colour):
            if any(Luck.dice.values()):
                raise Stop("diff", "combat volley dice colours", {c: f for c, f in Luck.dice.items() if f},
                           f"{shooter} {ship} needs colour {colour}")
            self.compare_ships()
            popping = combat["pending_dice_pop_attack"]
            position = self.position(state, combat["pop_attack_sector_id" if popping else "active_sector_id"])
            wanted = f"{shooter} {ship} at {position} missiles={combat['pending_dice_are_missiles']}"
            for _ in range(8):  # the bot also asks ships without weapons to roll
                prompt = next(self.prompts(rf"rollDice_{position}_[a-z]+_\d+(_deleteMsg)?(_spine\w+)?"), None)
                if not prompt:
                    raise Stop("diff", "combat: bot offers no roll",
                               sorted({c.split("_", 1)[-1] for c, _ in self.table.offered()})[:8], wanted)
                _, _, roller, speed = prompt[0].split("_")[:4]
                self.rolled.add(position)
                self.press_as(re.escape(prompt[0]), roller)
                if any(Luck.dice.values()):
                    break
            missiles = 90 < int(speed) < 1000
            if roller != shooter or (not popping and missiles != combat["pending_dice_are_missiles"]):
                raise Stop("diff", "combat battle order", prompt[0], wanted)
            if not Luck.dice.get(colour):
                raise Stop("diff", "combat volley dice", dict(Luck.dice), f"{shooter} {ship} colour {colour}")
        face = Luck.dice[colour].pop(0)
        if index == 0:
            self.volley = []
        self.volley.append((colour, face))
        self.shooter = f"{'the AI' if shooter == 'ai' else 'a player'} fired"
        if colour == DIE_COLOURS_PINK:  # the same Rift faces, listed in another order by C++
            face = RIFT_FACES[face]
        self.apply(actions, f"COMBAT_ROLL_{face}")

    def draw(self, combat, actions):
        color = self.color(combat["tile_select_player"])
        if combat["drawn_tiles_size"] == 0:
            self.compare_ships()  # also presses the hits the bot still asks about
            prompt = next((p for p, _ in self.prompts(rf"drawReputation_\d+_\d+_\d+_{color}")), None)
            if not prompt:
                raise Stop("diff", "combat: bot offers no reputation draw", None,
                           f"{color} draws {combat['rep_draw_target']}")
            count = int(prompt.split("_")[1])
            if count != combat["rep_draw_target"]:
                raise Stop("diff", "combat reputation draw size", count, combat["rep_draw_target"])
            Luck.bag = []
            self.press_as(prompt, color)
            if len(Luck.bag) < count:
                raise Stop("uncovered", "reputation draw was queued by the bot", color)
            self.draws = Luck.bag[::-1][:count]
            if count == 1 and self.game.table.gamestate().get("community_rep_mod"):
                self.draws = [1]  # Reputation.py:20 hands out a 1 without touching the shuffled bag
        self.apply(actions, f"REP_DRAW_{self.draws[combat['drawn_tiles_size']] - 1}")

    def decline(self, button, color):
        self.press_as(button, color)
        # Bot bug: the decline is never saved, so a second pending reroll would stall the battle.
        helper = GamestateHelper(None, self.table.game_id)
        _, position, token = button.split("_")
        if helper.gamestate["board"][position].get("lyraRerollPending", {}).pop(token, None):
            self.table.tolerated["declined Lyra reroll not saved by the bot"] += 1
            helper.update()

    def offer_colour(self, button):
        _, position, token = button.split("_")
        entry = self.table.gamestate()["board"][position].get("lyraRerollPending", {}).get(token)
        return entry and DIE_COLOURS.get(entry["dieColor"], 0)

    def decline_unpayable(self):
        """Offers outlive the last colony ship or enemy and hold up the battle; C++ no longer asks."""
        for button, _ in list(self.prompts(r"lyraDecline_\d+[bc]?_\d+")):
            _, position, token = button.split("_")
            gamestate = self.table.gamestate()
            entry = gamestate["board"][position].get("lyraRerollPending", {}).get(token)
            if entry:
                over = entry["speed"] != 1000 and self.one_sided(position)
                player = gamestate["players"][str(bridge.seat_of(gamestate, entry["roller"]) + 1)]
                if not player["colony_ships"] or over:
                    self.decline(button, entry["roller"])

    def keep_unpayable_rift(self):
        """A blank Rift die waiting on a Lyra who can no longer reroll it usefully holds up the backfire."""
        for body in self.rift_buttons("[23]"):
            color = body.split("_")[2]
            gamestate = self.table.gamestate()
            colonies = gamestate["players"][str(bridge.seat_of(gamestate, color) + 1)]["colony_ships"]
            _, position, _, _, speed = body.split("_")[:5]
            if not colonies or speed != "1000" and self.one_sided(position):
                self.press_as(re.escape(body), color)

    def stale_retreat_offer(self, position, color, speed):
        """Bot bug: a turn prompt posted while the way out still held an enemy never gains the button."""
        helper = GamestateHelper(None, self.table.game_id)
        if (next(self.prompts(rf"rollDice_{position}_{color}_{speed}_deleteMsg"), None)
                and Combat.getRetreatTiles(helper, position, color)):
            self.table.tolerated["no Retreat button on a prompt posted before the way out cleared"] += 1
            return f"!startToRetreatUnits_{position}_{color}_{speed}"

    def decide(self, state, combat, actions):
        names = sorted(actions)
        rng = self.game.rng
        if "COMBAT_KEEP_DIE" not in names:  # the bot resolves the whole roll before C++ has asked about each die
            self.decline_unpayable()
        if any(n.startswith("COMBAT_TARGET_UNIT_") for n in names):
            return self.target(state, combat, actions)
        if "COMBAT_ATTACK" in names:
            retreats = [n for n in names if n.startswith("COMBAT_RETREAT_TO_")]
            color = self.color(combat["pending_player"])
            self.take_forced_hits()  # an aim left open makes the bot's next prompt wait
            position, speed = self.pass_unarmed(state, combat, color) if retreats else (None, None)
            prompt = next((p for p, _ in self.prompts(rf"startToRetreatUnits_{position}_{color}_{speed}")), None)
            if retreats and rng.random() < 0.15:
                if not prompt:
                    prompt = self.stale_retreat_offer(position, color, speed)
                if not prompt:
                    raise Stop("diff", "combat: bot offers no retreat", None, f"{color} {retreats}")
                destination = bridge.position_of(*rng.choice(retreats).split("_")[3:])
                name = "COMBAT_RETREAT_TO_%d_%d" % bridge.POSITIONS[destination]
                self.press_as(prompt, color)
                self.retreats[position, color, str(speed)] = destination
                return self.apply(actions, name)
            weapons = state["players"][combat["pending_player"]]["blueprints"][
                list(bridge.UNIT_TYPES.values()).index(combat["active_ship_type"])]["total_stats"]
            if not any(weapons["cannons"]):  # the bot still waits for this empty roll, which can end the round
                position, speed = self.pass_unarmed(state, combat, color)
                self.press_as(rf"?rollDice_{position}_{color}_{speed}_deleteMsg(_spine\w+)?", color)
            return self.apply(actions, "COMBAT_ATTACK")
        if "COMBAT_KEEP_DIE" in names:  # Lyra may pay a colony ship to reroll a miss
            color = self.color(combat["pending_target_group_player"])
            rift = combat["pending_die_colors"][combat["pending_die_index"]] == DIE_COLOURS_PINK
            if not combat["pending_dice_pop_attack"] and self.pair_beaten(state, combat):
                # a later die of the same roll won the battle and the bot withdrew the offer; a reroll could do nothing
                self.table.tolerated["no Lyra reroll offered once the roll has won the battle"] += 1
                return self.apply(actions, "COMBAT_KEEP_DIE")
            if rift:  # the bot keeps a Rift die with its own button
                button = next((p for p, _ in self.prompts(rf"resolveLyraRiftRoll_\d+[bc]?_{color}_[23]_.*")), None)
                if button:
                    self.press_as(button, color)
                    return self.apply(actions, "COMBAT_KEEP_DIE")
            if rift and "COMBAT_REROLL_DIE" in names and rng.random() < 0.5:
                return self.reroll(state, combat, actions, color, rift)
            waiting = list(self.prompts(r"lyraDecline_\d+[bc]?_\d+"))
            if not waiting:
                raise Stop("diff", "combat: bot offers no Lyra reroll", None, color)
            if "COMBAT_REROLL_DIE" in names and rng.random() < 0.5:
                return self.reroll(state, combat, actions, color, rift)
            colour = combat["pending_die_colors"][combat["pending_die_index"]]
            # the offer for this die's colour, oldest first: another die's offer must stay open
            declined = min(waiting, key=lambda w: (self.offer_colour(w[0]) != colour, int(w[0].rsplit("_", 1)[1])))[0]
            self.decline(declined, color)
            return self.apply(actions, "COMBAT_KEEP_DIE")
        if any(n.startswith("COMBAT_SHIP_ORDER_") for n in names):
            return self.apply(actions, self.bot_first(state, combat, names))
        if any(n.startswith("COMBAT_REPUTATION") for n in names):
            return self.apply(actions, names[-1] if names[-1] != "COMBAT_REPUTATION_SKIP" else names[0])
        if any(n.startswith("COMBAT_POP_TARGET_") for n in names):
            self.keep_rift_dice()  # its kill waits behind Lyra's button
            self.complete_retreats()  # neutron bombs need no roll: the bot may still hold the last retreat
            position = self.position(state, combat["pop_attack_sector_id"])
            name = rng.choice(names)
            sector = int(self.table.gamestate()["board"][position]["sector"])
            planets = bridge.SECTORS[sector][2] + ["ORBITAL"]
            cube = CUBES[planets[int(name.rsplit("_", 1)[1])].removeprefix("ADV_")]
            attacker = self.color(combat["pop_attack_player"])
            if not self.table.gamestate()["board"][position].get("owner"):
                return self.apply(actions, name)  # the bot already removed the disc and every cube
            if next(self.prompts(rf"removeInfluenceFinish_{position}_graveYard"), None):
                self.press_as(rf"removeInfluenceFinish_{position}_graveYard", attacker)
                for extra in names:  # the bot removes every cube at once
                    self.apply(actions, extra) if extra == name else None
                return
            self.press_as(rf"killPop_{position}_{cube}(adv)?(_\d+)?", attacker)
            return self.apply(actions, name)
        if "COMBAT_INFLUENCE_YES" in names or "COMBAT_DISCOVERY_VP" in names:
            self.complete_retreats()  # the battle's end waits on the bot's last retreat
            self.take_empty_discs()
        if "COMBAT_INFLUENCE_YES" in names:
            position = self.position(state, combat["influence_decision_sector"])
            color = self.color(combat["influence_decision_player"])
            name = rng.choice(names)
            button = "addInfluenceFinish" if name == "COMBAT_INFLUENCE_YES" else "declineInfluence"
            self.press_as(f"{button}_{position}", color)
            return self.apply(actions, name)
        if "COMBAT_DISCOVERY_VP" in names:
            position = self.position(state, combat["discovery_decision_sector"])
            color = self.color(combat["discovery_decision_player"])
            if not next(self.prompts(rf"exploreDiscoveryTile_{position}(_deleteMsg)?"), None):
                # the bot offers leftover tiles when upkeep is first asked for
                self.table.run(Combat.settleDiscoveryTiles(
                    GamestateHelper(None, self.table.game_id), self.table.channel, force=True))
            if not next(self.prompts(rf"keepDiscForPoints_{position}"), None):  # else already flipped
                self.press_as(f"exploreDiscoveryTile_{position}(_deleteMsg)?", color)
            self.press_as(f"keepDiscForPoints_{position}", color)
            return self.apply(actions, "COMBAT_DISCOVERY_VP")
        if names == ["COMBAT_CONTINUE"]:
            return self.apply(actions, "COMBAT_CONTINUE")
        raise Stop("uncovered", "combat decision", None, names[:6])

    def reroll(self, state, combat, actions, color, rift):
        """Press the bot's reroll for the die C++ is asking about; its new face is C++'s next roll."""
        die = combat["pending_die_index"]
        colour = combat["pending_die_colors"][die]
        if rift:  # the reroll button sits beside the one that keeps this miss
            kept = next((m for _, m in self.prompts(rf"resolveLyraRiftRoll_\d+[bc]?_{color}_[23]_.*")), None)
            button = next((b for b, m in self.prompts(rf"rerollDie_\d+[bc]?_{color}_\d+_pink_.*") if m is kept), None)
        else:
            position = self.position(state, combat["pop_attack_sector_id" if combat["pending_dice_pop_attack"]
                                                   else "active_sector_id"])
            tile = self.table.gamestate()["board"][position]
            pending = tile.get("lyraRerollPending", {})
            tokens = [t for t, entry in pending.items() if DIE_COLOURS.get(entry["dieColor"], 0) == colour]
            button = f"lyraReroll_{position}_{min(tokens, key=int)}" if tokens else None
        if not button:
            raise Stop("diff", "combat: bot offers no Lyra reroll", None, f"{color} colour {colour}")
        Luck.face = None
        self.press_as(re.escape(button), color)
        face, Luck.face = Luck.face if Luck.face is not None else Luck.dice[colour].pop(), None
        Luck.dice.setdefault(colour, []).insert(0, face)
        self.game.kinds["LYRA_BOMBING_REROLL" if combat["pending_dice_pop_attack"] else "LYRA_REROLL"] += 1
        return self.apply(actions, "COMBAT_REROLL_DIE")

    def bot_first(self, state, combat, names):
        """The bot rolls tied Ship types in a fixed order: choose that one in C++."""
        gamestate = self.table.gamestate()
        color = self.color(combat["pending_player"])
        position = self.position(state, combat["active_sector_id"])
        ships = Combat.getCombatantShipsBySpeed(GamestateHelper(None, self.table.game_id), color,
                                                gamestate["board"][position]["player_ships"], position)
        order = [f"COMBAT_SHIP_ORDER_{bridge.UNIT_TYPES['sb' if kind == 'orb' else kind]}".upper()
                 for _, kind, _ in ships]
        return min(names, key=lambda n: order.index(n.upper()) if n.upper() in order else len(order))

    @staticmethod
    def alive(tile, target):
        """Whether an assignHitTo button's ship (colour-kind[:slot]) is still there."""
        ship, _, slot = target.partition(":")
        slots = ship_damage_slots(tile, ship)
        return slots[int(slot):][:1] not in ([], [None]) if slot else any(d is not None for d in slots)

    def target(self, state, combat, actions):
        self.keep_rift_dice()  # its hit waits behind Lyra's button
        die = combat["pending_die_index"]
        face = shown = combat["pending_die_values"][die]
        if combat["pending_die_colors"][die] == DIE_COLOURS_PINK:  # the bot's buttons carry its own face
            shown = next(bot for bot, cxx in RIFT_FACES.items() if cxx == face)
        units = {}
        for name in actions:
            unit = state["unit_registry"][int(name.rsplit("_", 1)[1])]
            owner = self.color(unit["player_id"])
            units[name] = (owner, bridge.SHIP_ABBREVIATIONS[unit["type"]], unit["damage"])
        shooter = self.color(combat["pending_target_group_player"])
        damage = (1, 2, 3, 4)[combat["pending_die_colors"][die]] if combat["pending_die_colors"][die] < 4 else r"\d+"
        if combat["pending_split_damage"]:  # Antimatter Splitter: both sides ask one point at a time
            damage = 1
        # C++ has already applied the earlier dice that could hit one ship only: press the bot's buttons for them
        for i in range(die):
            face_before = combat["pending_die_values"][i]
            if combat["pending_die_colors"][i] == DIE_COLOURS_PINK:
                face_before = next(bot for bot, cxx in RIFT_FACES.items() if cxx == face_before)
            waiting = list(self.prompts(rf"assignHitTo_\d+[bc]?_{shooter}_[a-z]+-[a-z]+(:\d+)?_{face_before}_\d+(_.*)?"))
            tile = self.table.gamestate()["board"][self.position(state, combat["active_sector_id"])]
            for body, message in waiting:
                alive = [b for b, m in waiting if m is message and self.alive(tile, b.split("_")[3])]
                if alive == [body]:  # one live ship to hit: C++ did not ask
                    self.press_as(re.escape(body), shooter)
                    break
        buttons = {}
        found = list(self.prompts(rf"assignHitTo_\d+[bc]?_{shooter}_[a-z]+-[a-z]+(:\d+)?_{shown}_{damage}(_.*)?"))
        tile = self.table.gamestate()["board"][self.position(state, combat["active_sector_id"])]
        present = {s.removesuffix("adv") for s in tile["player_ships"]}
        found = [(b, m) for b, m in found if b.split("_")[3].split(":")[0].removesuffix("adv") in present]
        oldest = min((message.id for _, message in found), default=None)
        for body, message in found:
            if message.id == oldest:
                ship, _, slot = body.split("_")[3].partition(":")
                owner, kind = ship.split("-")
                slots = ship_damage_slots(tile, ship)
                for damage in [slots[int(slot)]] if slot else [max(d for d in slots if d is not None)]:
                    if damage is not None:  # a destroyed slot's button is stale
                        kind = "sb" if kind == "orb" else kind  # only the Exiles' Orbital is ever a target
                        buttons[owner, kind.removesuffix("adv"), damage] = body
        legal = set(units.values())
        if buttons:
            # The bot applies a one-target hit as the roll lands, C++ when that die's turn comes.
            later = sum(RIFT_DAMAGE.get(v, 0) if c == DIE_COLOURS_PINK else (1, 2, 3, 4)[c]
                        for v, c in zip(combat["pending_die_values"][die + 1:combat["pending_die_count"]],
                                        combat["pending_die_colors"][die + 1:combat["pending_die_count"]]))
            early = {b for b in set(buttons) - legal
                     if any(b[:2] == c[:2] and 0 < b[2] - c[2] <= later for c in legal)}
            if early:
                self.table.tolerated["bot applied a later one-target hit before the player aimed this one"] += 1
            valid = set(buttons) - early
            if not valid <= legal:  # C++ also lists ships the die cannot hit
                raise Stop("diff", "combat legal targets", sorted(buttons), sorted(legal))
            key = self.game.rng.choice(sorted(valid))
        elif len({u[:2] for u in legal}) == 1:
            key = max(legal)  # one kind of ship: the bot took the hit itself, on the most damaged
        else:
            raise Stop("diff", "combat: bot assigned a hit C++ lets the player aim", None,
                       f"{shooter} rolled {face}, targets {sorted(legal)}")
        name = next(n for n, u in units.items() if u == key)
        if buttons:
            self.press_as(re.escape(buttons[key]), shooter)
        self.apply(actions, name)


def stage(game):
    """Put ships, owners and random blueprints on the board so the first Combat Phase has something to do."""
    rng = game.rng
    helper = GamestateHelper(None, game.table.game_id)
    gamestate = helper.gamestate
    players = gamestate["players"]
    for player in players.values():
        for ship in bridge.SHIPS:
            parts = player.get(f"{ship}_parts")
            if not parts:  # Rho has no Dreadnought, the Exiles no Starbase
                continue
            parts[:] = [rng.choice(STAGE_PARTS) if rng.random() < 0.25 else part for part in parts]
            if not {"ioc", "plc", "anc", "socan"} & set(parts):
                parts[0] = "ioc"
        for tech, track in (("ans", "military"), ("neb", "military"), ("nea", "grid"), ("wog", "grid")):
            if rng.random() < 0.2 and tech not in player[f"{track}_tech"]:
                player[f"{track}_tech"].append(tech)
    helper.update()
    homes = {p["color"]: next(pos for pos, t in gamestate["board"].items() if t["sector"] == p["home_planet"])
             for p in players.values()}
    for _ in range(rng.choice((1, 1, 2))):
        defender, attacker = rng.sample(sorted(homes), 2)
        q, r = bridge.POSITIONS[homes[defender]]
        steps = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, -1), (-1, 1))
        free = [bridge.BY_COORD[q + a, r + b] for a, b in steps if (q + a, r + b) in bridge.BY_COORD
                and gamestate["board"].get(bridge.BY_COORD[q + a, r + b], {"sector": "back"})["sector"].endswith("back")]
        if not free:
            continue
        position = rng.choice(sorted(free))
        deck = gamestate[f"tile_deck_{position[0]}00"]
        sector = str(deck.pop(rng.randrange(len(deck))))
        ancients = any(bridge.SECTORS[int(sector)][0] == kind for kind in ("ANCIENT", "GUARDIAN", "GCDS"))
        owner = None if ancients or rng.random() < 0.15 else players[str(bridge.seat_of(gamestate, defender) + 1)]
        helper.add_tile(position, 60 * rng.randrange(6), sector, owner and owner["color"])
        tile = gamestate["board"][position]
        ancients = "ai-anc" in tile["player_ships"] or "ai-grd" in tile["player_ships"]
        if ancients:  # an owned sector with NPC ships cannot happen in a game
            owner, tile["owner"] = None, 0
            for player in players.values():
                if position in player["owned_tiles"]:
                    player["owned_tiles"].remove(position)
        if owner:
            owner["influence_discs"] -= 1
            for key in [k for k in tile if k.endswith("_pop")]:
                if "adv" not in key and "neutral" not in key and "orbital" not in key:
                    cubes = key.removesuffix("_pop") + "_pop_cubes"
                    tile[key] = [1] * len(tile[key])
                    owner[cubes] -= len(tile[key])
        sides = [attacker] + ([defender] if owner and rng.random() < 0.8 and not ancients else [])
        for color in reversed(sides):
            player = players[str(bridge.seat_of(gamestate, color) + 1)]
            ships = []
            for kind, stock, most in (("int", 0, 3), ("cru", 1, 2), ("drd", 2, 1), ("sb", 3, 2)):
                ships += [f"{color}-{kind}"] * min(rng.randrange(most + 1), player["ship_stock"][stock]
                                                   if kind != "sb" or color == defender else 0)
            helper.add_units(ships or [f"{color}-int"], position)
    helper.update()


def place_events(game):
    """A Pulsar, a Black Hole and a Supernova beside three home Sectors, for random play to run into."""
    helper = GamestateHelper(None, game.table.game_id)
    gamestate, rng = helper.gamestate, game.rng
    players = list(gamestate["players"].values())
    positions = Properties()  # hyperlanes take some positions off the map (GamestateHelper.add_tile)
    with open(f"data/tileAdjacencies{'_4p' if gamestate.get('5playerhyperlane') else ''}.properties", "rb") as f:
        positions.load(f)
    sectors = [rng.choice((393, 394)), rng.choice((396, 399)), rng.choice((397, 398))]
    owners = rng.sample(players, 3)
    if owners[0]["color"] == gamestate["activePlayerColor"][0]:
        owners.reverse()  # the first turn's buttons are already posted, without a Pulsar action
    for player, sector in zip(owners, sectors):
        home = next(pos for pos, t in gamestate["board"].items() if t["sector"] == player["home_planet"])
        q, r = bridge.POSITIONS[home]
        free = sorted(bridge.BY_COORD[q + a, r + b] for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, -1), (-1, 1))
                      if (q + a, r + b) in bridge.BY_COORD and positions.get(bridge.BY_COORD[q + a, r + b])
                      and gamestate["board"].get(bridge.BY_COORD[q + a, r + b], {"sector": "back"})["sector"]
                      .endswith("back"))
        if not free:
            continue
        deck = gamestate["tile_deck_300"]
        if sector in [int(s) for s in deck]:
            deck.pop([int(s) for s in deck].index(sector))
        owner = None if sector in (396, 399) else player
        position = rng.choice(free)
        helper.add_tile(position, 60 * rng.randrange(6), str(sector), owner and owner["color"])
        # shortcut: no Discovery Tile (C++ wants its identity up front), so Black Hole discoveries go uncompared
        gamestate["board"][position]["disctile"] = 0
        if owner:
            owner["influence_discs"] -= 1
    helper.update()


DIPLOMACY_CASES = ("accept", "decline", "full_track", "break_by_proposer", "break_by_partner",
                   "my_ship_in_theirs", "their_ship_in_mine", "ships_together",
                   "proposer_is_traitor", "partner_is_traitor", "all_three_given", "full_of_ambassadors",
                   "wormhole_generator_only")
# every other case is one where neither side may offer
DIPLOMACY_ALLOWED = ("accept", "decline", "full_track", "break_by_proposer", "break_by_partner")


def diplomacy(game, case):
    """Two neighbours joined through one Sector, then one Diplomatic Relations situation."""
    rng = game.rng
    helper = GamestateHelper(None, game.table.game_id)
    gamestate = helper.gamestate
    first = bridge.seat_of(gamestate, gamestate["activePlayerColor"][0])
    mine = gamestate["players"][str(first + 1)]
    homes = {p["color"]: next(pos for pos, t in gamestate["board"].items() if t["sector"] == p["home_planet"])
             for p in gamestate["players"].values()}
    between = {(205, 207): "206", (201, 211): "212", (201, 203): "202", (203, 205): "204",
               (207, 209): "208", (209, 211): "210"}
    pairs = [(other, mid) for color, position in homes.items() if color != mine["color"]
             for ends, mid in between.items() if {int(homes[mine["color"]]), int(position)} == set(ends)
             for other in [color]]
    if not pairs:
        raise Stop("uncovered", "diplomacy stage: first player has no neighbour")
    other, middle = pairs[0]
    partner = bridge.seat_of(gamestate, other)
    trials = [(s, a, b, c) for s in gamestate["tile_deck_200"] for a in range(6) for b in range(6) for c in range(6)]
    for sector, turn, mine_turn, other_turn in rng.sample(trials, min(600, len(trials))):
        trial = GamestateHelper(None, game.table.game_id)
        saved = copy.deepcopy(trial.gamestate)
        trial.gamestate["board"][homes[mine["color"]]]["orientation"] = 60 * mine_turn
        trial.gamestate["board"][homes[other]]["orientation"] = 60 * other_turn
        trial.add_tile(middle, 60 * turn, str(sector), mine["color"])
        tile = trial.gamestate["board"][middle]
        if (not {"ai-anc", "ai-grd"} & set(tile["player_ships"]) and str(partner + 1) in
                DiplomaticRelationsButtons.getPlayersWithWhichDiplomatcRelationsCanBeFormed(
                    trial, trial.gamestate["players"][str(first + 1)]) and tile.get("disctile", 0) == 0):
            trial.gamestate["players"][str(first + 1)]["influence_discs"] -= 1
            trial.update()
            break
        trial.gamestate = saved
        trial.update()
    else:
        raise Stop("uncovered", "diplomacy stage: no sector connects the neighbours")
    if case == "wormhole_generator_only":
        gamestate = trial.gamestate
        gamestate["players"][str(first + 1)]["nano_tech"].append("wog")
        sectors = [str(s) for s in gamestate["tile_deck_200"]]
        for sector, turn in rng.sample([(s, a) for s in sectors for a in range(6)], 6 * len(sectors)):
            trial = GamestateHelper(None, game.table.game_id)
            saved = copy.deepcopy(trial.gamestate)
            trial.gamestate["board"].pop(middle)
            trial.add_tile(middle, 60 * turn, sector, mine["color"])
            tile = trial.gamestate["board"][middle]
            configs = load_properties("data/tileAdjacencies.properties")
            if (not {"ai-anc", "ai-grd"} & set(tile["player_ships"]) and not tile.get("disctile", 0)
                    and not InfluenceButtons.areTwoTilesAdjacent(trial, middle, homes[other], configs, False)
                    and InfluenceButtons.areTwoTilesAdjacent(trial, middle, homes[other], configs, True)):
                trial.gamestate["players"][str(first + 1)]["nano_tech"] = list(dict.fromkeys(
                    trial.gamestate["players"][str(first + 1)]["nano_tech"] + ["wog"]))
                trial.update()
                break
            trial.gamestate = saved
            trial.update()
        else:
            raise Stop("uncovered", "diplomacy stage: no half wormhole between the neighbours")
    helper = GamestateHelper(None, game.table.game_id)
    gamestate = helper.gamestate
    if case == "full_track":
        track = gamestate["players"][str(partner + 1)]["reputation_track"]
        for index in (i for i, tile in enumerate(track) if tile != "amb"):  # "amb" cannot hold a tile
            track[index] = 1 + index % 4
            gamestate["reputation_tiles"].remove(track[index])
        helper.update()
    colors = gamestate["players"][str(first + 1)]["color"], other
    players = gamestate["players"]
    proposer, asked = players[str(first + 1)], players[str(partner + 1)]
    others = [seat for seat in players.values() if seat["color"] not in colors]
    if case.endswith("_is_traitor"):
        (proposer if case.startswith("proposer") else asked)["traitor"] = True
        helper.update()
    if case == "all_three_given":
        if not all(helper.formRelationsBetween(proposer, friend) for friend in [asked, *others]):
            raise Stop("uncovered", "diplomacy stage: this faction has no room for three ambassadors")
    if case == "full_of_ambassadors":
        for friend in others:
            assert helper.formRelationsBetween(asked, friend)
        while PlayerHelper.has_reputation_slot_for_relation(asked):
            assert helper.formMinorSpeciesRelations(asked, helper.gamestate["minor_species"][0])
    if case == "break_by_proposer":
        helper.add_units([f"{colors[0]}-int"], middle)
    if case == "break_by_partner":
        helper.add_units([f"{other}-int"], homes[other])
    if case == "my_ship_in_theirs":
        helper.add_units([f"{colors[0]}-int"], homes[other])
    if case == "their_ship_in_mine":
        helper.add_units([f"{other}-int"], middle)
    if case == "ships_together":
        third = next(p for p in homes if p not in colors)
        helper.add_units([f"{colors[0]}-int", f"{other}-int"], homes[third])
    helper.update()
    game.start()
    legal = [n for _, n in game.engine.ask("legal")["actions"]]
    helper = GamestateHelper(None, game.table.game_id)
    proposer, asked = (helper.gamestate["players"][str(seat + 1)] for seat in (first, partner))
    offered = str(partner + 1) in DiplomaticRelationsButtons.getPlayersWithWhichDiplomatcRelationsCanBeFormed(
        helper, proposer)
    # The list ignores the proposer's Traitor card and the partner's slots; the turn menu hides
    # the button from a Traitor (Turn.py:543) and accepting fails for a full track.
    offered &= not proposer.get("traitor") and helper.canFormMoreRelations(asked)
    propose = f"DIPLOMACY_PROPOSE_{first}_{partner}"
    if offered != (propose in legal):
        raise Stop("diff", f"diplomacy legality ({case})", f"bot offers: {offered}",
                   f"C++ offers: {propose in legal}")
    if offered and case not in DIPLOMACY_ALLOWED:
        raise Stop("diff", f"diplomacy legality ({case})", "both offer it", "rulebook forbids it")
    if not offered:
        game.counts[f"diplomacy {case}: both refuse"] += 1
        return
    cube = lambda side: f"DIPLOMACY_PICK_TRACK_{side}_" + rng.choice(("(GOLD|MONEY)", "SCIENCE", "MATERIALS"))
    accept = [propose, "DIPLOMACY_ACCEPT"]
    if case == "decline":
        turns = [[propose, "DIPLOMACY_DECLINE", "PASS"]]
    else:
        opening = accept + [cube("PROPOSER"), cube("PARTNER")]
        if case == "break_by_proposer":
            turns = [opening + ["MOVE", ("to", homes[other]), "MOVE_STOP"]]
        elif case == "break_by_partner":
            turns = [opening + ["PASS"], ["MOVE", ("to", middle), "MOVE_STOP"]]
        else:
            turns = [opening + ["PASS"]]
    for number, script in enumerate(turns):
        while number and game.engine.ask("legal")["player"] != partner:  # others sit out
            game.script = ["PASS"]
            game.full_action()
        game.script = list(script)
        game.full_action()
    game.counts[f"diplomacy {case}: matched"] += 1
    if case.startswith("break"):
        gamestate = game.table.gamestate()
        traitors = sorted(p["color"] for p in gamestate["players"].values() if p.get("traitor"))
        culprit = colors[0] if case == "break_by_proposer" else other
        if traitors != [culprit]:
            raise Stop("diff", f"traitor tile ({case})", traitors, culprit)


def play(job):
    seed, allowed, turns, staged, options = job
    if "random" in options:
        pick = random.Random(f"options {seed}")
        options = {o for o in ("rift_off", "community_parts", "community_rep_mod", "galactic_events",
                               "hyperlanes", "no_pass_order") if pick.random() < 0.25}
        options |= {pick.choice(("ai_def", "ai_def", "ai_adv", "ai_wa", "ai_random"))}
    quiet_rendering()
    patch_bot_bugs()
    engine = bridge.Engine()
    result = {"seed": seed, "options": sorted(options), "matched": Counter(), "actions": Counter(), "setup": [], "stop": None}
    game = None
    try:
        with tempfile.TemporaryDirectory() as folder:
            game = Game(seed, allowed, folder, engine, options)
            result["factions"] = game.factions
            result["setup"] = game.setup_differences()
            if staged == "events":
                place_events(game)
            if staged is True:  # --stage; a diplomacy case is a string
                stage(game)
                game.allowed, turns = {"pass"}, 4
            if staged in DIPLOMACY_CASES:
                diplomacy(game, staged)
                result["matched"] += Counter({k: v for k, v in game.counts.items() if k.startswith("diplomacy ")})
                turns = 0
            else:
                game.start()
            for _ in range(turns):
                before = Counter(game.counts)
                game.full_action()
                game.table.log.clear()
                result["matched"] += game.counts - before
    except Stop as stop:
        result["stop"] = (stop.kind, stop.field, repr(stop.bot)[:300], repr(stop.cxx)[:300])
    except Exception as error:
        result["stop"] = ("error", f"{type(error).__name__}", str(error)[:300], traceback.format_exc()[-600:])
    finally:
        engine.close()
    if game:
        result.update(tolerated=game.table.tolerated, actions=game.counts, kinds=game.kinds, moves=game.moves[-8:], presses=game.table.log[-8:])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--games", type=int, default=1)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=1, choices=range(1, 17))
    parser.add_argument("--turns", type=int, default=100, help="full actions per game at most")
    parser.add_argument("--actions", default=",".join(FAMILIES))
    parser.add_argument("--stage", action="store_true",
                        help="stage battles, then pass: one Combat Phase per game")
    parser.add_argument("--options", default="",
                        help="rift_off, community_parts, community_rep_mod, galactic_events, hyperlanes, "
                             "no_pass_order, ai_adv, ai_wa, ai_random; random = a mix per seed")
    parser.add_argument("--events", action="store_true",
                        help="galactic events on, with a Pulsar, Black Hole and Supernova next to homes")
    parser.add_argument("--diplomacy", action="store_true", help="staged offers, --games seeds per case")
    parser.add_argument("--json", help="also write every result to this file")
    args = parser.parse_args()
    allowed = set(args.actions.split(","))
    if unknown := allowed - set(FAMILIES):
        parser.error(f"unknown action families {sorted(unknown)}")
    options = frozenset(filter(None, args.options.split(",")))
    jobs = [(seed, allowed, args.turns, args.stage, options) for seed in range(args.seed, args.seed + args.games)]
    if args.diplomacy:
        jobs = [(seed, allowed, 0, case, options) for case in DIPLOMACY_CASES
                for seed, *_ in jobs]
    if args.events:
        jobs = [(seed, allowed, turns, "events", options | {"galactic_events"})
                for seed, allowed, turns, _, options in jobs]
    with multiprocessing.Pool(args.jobs, maxtasksperchild=1) as pool:
        results = pool.map(play, jobs, chunksize=1)

    kinds, matched, setup_kinds = {}, Counter(), {}
    tolerated, sub_actions = Counter(), Counter()
    for r in results:
        sub_actions += r.get("actions", Counter())
        matched += r["matched"]
        tolerated += r.get("tolerated", Counter())
        for field, bot, cxx in r["setup"]:
            setup_kinds.setdefault(re.sub(r"seat\d", "seat*", field), []).append((r["seed"], bot, cxx))
        if r["stop"]:
            kind, field, bot, cxx = r["stop"]
            key = f"{kind} {re.sub(r'seat[0-9]', 'seat*', re.sub(r'[.]\d{3}[.]', '.*.', field))}"
            key += f" after {family(r['moves'][-1])}" if r.get("moves") else " at start"
            kinds.setdefault(key, []).append(r)
            print(f"seed {r['seed']} {r.get('factions')} {kind} {field}\n  bot={bot}\n  c++={cxx}\n"
                  f"  moves={r.get('moves')}\n  presses={r.get('presses')}")
        else:
            print(f"seed {r['seed']} {r.get('factions')} matched to the turn limit")
    print(f"\n{len(results)} games; C++ actions in fully matched turns: {dict(matched)}")
    print(f"actions applied before each game's stop: {dict(sub_actions)}")
    print(f"worked around: {dict(tolerated)}")
    for title, groups in (("setup differences (C++ new vs bot)", setup_kinds), ("stops", kinds)):
        print(f"\n{title}:")
        for key, items in sorted(groups.items(), key=lambda item: -len(item[1])):
            example = items[0]["seed"] if title == "stops" else items[0]
            print(f"  {len(items):3} x {key}  (e.g. {example})")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(results, f, default=str, indent=1)


if __name__ == "__main__":
    main()
