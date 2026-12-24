import asyncio
import random
import discord
from Buttons.BlackHole import BlackHoleButtons
from Buttons.DiplomaticRelations import DiplomaticRelationsButtons
from Buttons.DiscoveryTile import DiscoveryTileButtons
from Buttons.Explore import ExploreButtons
from Buttons.Influence import InfluenceButtons
from Buttons.Upgrade import UpgradeButtons
from helpers import FactionData, Hive
from helpers.DrawHelper import DrawHelper
from helpers.EmojiHelper import Emoji
from helpers.GamestateHelper import GamestateHelper
from helpers.PlayerHelper import PlayerHelper
from discord.ui import View, Button
from jproperties import Properties

from helpers.ShipHelper import PlayerShip


ARMADA_RANK = {"sb": 0, "int": 1, "cru": 2, "drd": 3}


def one_move_per_ship(player):
    """Armada Orders and Swarm: every Move activation of an action uses a different ship."""
    return FactionData.has(player, "armada_orders") or FactionData.has(player, "swarm_moves")


def one_move_per_ship_label(player):
    return "Armada Orders" if FactionData.has(player, "armada_orders") else "Swarm"


class MoveButtons:
    @staticmethod
    def getMoveQueueCount(buttonID: str):
        for part in buttonID.split("_"):
            if part.startswith("q") and part[1:].isdigit():
                return int(part[1:])
        return 0

    @staticmethod
    def hasMoveQueueMarker(buttonID: str):
        return any(part.startswith("q") and part[1:].isdigit() for part in buttonID.split("_"))

    @staticmethod
    def withoutMoveQueueCount(buttonID: str):
        return "_".join(part for part in buttonID.split("_")
                        if not (part.startswith("q") and part[1:].isdigit()))

    @staticmethod
    def getRemainingMoveActivations(player, moveCount: int, nested: bool):
        apt = FactionData.action_apt(player, "move")
        if nested or player.get("passed") or moveCount <= 0 or moveCount > apt:
            return 1
        return apt - moveCount + 1

    @staticmethod
    def move_limit(player):
        if player.get("passed"):
            return 1 + FactionData.starbase_react_bonus(player)
        return FactionData.action_apt(player, "move")

    @staticmethod
    def move_activation_error(player, moveCount, shipType=None, nested=False, symbiote=False):
        """Why this move activation id cannot move a ship, or None when it may."""
        if player.get("actionFinished"):
            return "That action has already finished."
        if nested or symbiote:
            return None
        if moveCount == 0:
            if FactionData.has(player, "harvester") or player.get("reaverFreeMove") is not None:
                return None
            return "That free move is no longer available."
        if moveCount == 8:
            if player.get("pulsarMove"):
                return None
            return "That free move is no longer available."
        if moveCount < 1 or moveCount > MoveButtons.move_limit(player):
            return "No move activations remain."
        if player.get("moveActionActive") is False:
            return "No Move action is active."
        if "movesThisAction" in player and moveCount != int(player["movesThisAction"]) + 1:
            return "That Move activation is no longer available."
        if (shipType is not None and player.get("passed") and FactionData.starbase_react_bonus(player)
                and moveCount == 2 and player.get("reactMoveNeedsStarbase")
                and shipType not in ("starbase", "sb")):
            return "The bonus react move is for Starbases only."
        return None

    @staticmethod
    def hasOpponentShips(game: GamestateHelper, player, pos: str):
        return any(ship.split("-")[0] != player["color"]
                   and "orb" not in ship and "mon" not in ship
                   and not game.areAllied(player["color"], ship.split("-")[0])
                   for ship in game.gamestate["board"].get(pos, {}).get("player_ships", []))

    @staticmethod
    def is_carrier_dread(player, shipType: str):
        return (FactionData.has(player, "carrier")
                and GamestateHelper.getShipShortName(shipType) == "drd")

    @staticmethod
    def carrier_pinned(game: GamestateHelper, player, origin: str, shipType: str):
        """A Dwarves Carrier is the first ship pinned outside its starting sector, ending its move."""
        if not MoveButtons.is_carrier_dread(player, shipType):
            return False
        if game.get_system_coord(player["home_planet"]) == origin:
            return False
        return MoveButtons.hasOpponentShips(game, player, origin)

    @staticmethod
    def getShipDestinations(game: GamestateHelper, player, origin: str, shipType: str):
        """Tiles this ship type may move to from origin; Mobile Monasteries' Starbases stay on sectors they control."""
        ship = PlayerShip(player, shipType)
        tiles = MoveButtons.getTilesInRange(
            game, player, origin, ship.getRange(), ship.getJumpDrive(),
            stop_on_opponents=MoveButtons.is_carrier_dread(player, shipType))
        tiles.discard(origin)
        if shipType != "starbase" or not FactionData.has(player, "mobile_monasteries"):
            return tiles
        board = game.gamestate["board"]
        if board[origin].get("owner") != player["color"]:
            return set()
        return {tile for tile in tiles if board[tile].get("owner") == player["color"]}

    @staticmethod
    def getMovePath(game: GamestateHelper, player, origin: str, destination: str, shipType: str):
        """Shortest simple route for a carrier along the legal movement graph."""
        board = game.gamestate["board"]
        if origin == destination:
            return [origin]
        if (origin not in board or destination not in board
                or ("orientation" not in board[origin] and "adjacent" not in board[origin])):
            return [origin, destination]
        configs = Properties()
        if game.gamestate.get("5playerhyperlane"):
            if game.gamestate.get("player_count") == 5:
                with open("data/tileAdjacencies_5p.properties", "rb") as f:
                    configs.load(f)
            elif game.gamestate.get("player_count") == 4:
                with open("data/tileAdjacencies_4p.properties", "rb") as f:
                    configs.load(f)
            else:
                with open("data/tileAdjacencies.properties", "rb") as f:
                    configs.load(f)
        else:
            with open("data/tileAdjacencies.properties", "rb") as f:
                configs.load(f)
        player_helper = PlayerHelper(game.get_player_from_color(player["color"]), player)
        wormHoleGen = "wog" in player_helper.getTechs()
        if "shrine_in_storage" in player:
            if all(player_helper.stats["shrine_in_storage"][n] == 0 for n in [0, 1, 2]):
                wormHoleGen = True
        ship = PlayerShip(player, shipType)
        stop_on_opponents = MoveButtons.is_carrier_dread(player, shipType)

        def neighbors(pos, jump_available):
            candidates = board[pos].get("adjacent") or configs.get(pos)[0].split(",")
            for adjTile in candidates:
                if ("nebula_internal" in board.get(adjTile, {})
                        and adjTile not in board[pos].get("nebula_internal", [])):
                    parent = adjTile
                    subsectors = [parent, *board[parent].get("nebula_internal", [])]
                    border_subsector = next((subsector for subsector in subsectors
                                             if pos in board[subsector].get("adjacent", [])), None)
                    if border_subsector is not None:
                        adjTile = border_subsector
                    else:
                        edge_source = board[pos].get("nebula_parent", pos)
                        edge = configs.get(edge_source)[0].split(",").index(adjTile)
                        adjTile = game.nebula_subsector_for_edge(adjTile, (edge + 3) % 6)
                if adjTile in board and InfluenceButtons.areTwoTilesAdjacent(game, pos, adjTile,
                                                                             configs, wormHoleGen):
                    yield adjTile, jump_available
                elif jump_available and "wormholes" in board.get(adjTile, []):
                    yield adjTile, False
            if board[pos].get("warp", 0) == 1:
                for tile in board:
                    if board[tile].get("warp", 0) == 1:
                        yield tile, jump_available

        def traversable(pos):
            ships = board[pos]["player_ships"][:]
            ships.append(f"{player['color']}-cruiser")
            return ExploreButtons.doesPlayerHaveUnpinnedShips(player, ships, game, pos)

        queue = [(origin, (origin,), ship.getJumpDrive() == 1)]
        seen = {(origin, ship.getJumpDrive() == 1)}
        while queue:
            pos, path, jump_available = queue.pop(0)
            if len(path) - 1 >= ship.getRange():
                continue
            for adj, next_jump in neighbors(pos, jump_available):
                if adj in path:
                    continue
                next_path = path + (adj,)
                if adj == destination:
                    return list(next_path)
                if (adj, next_jump) in seen or "player_ships" not in board.get(adj, {}):
                    continue
                if not traversable(adj):
                    continue
                if stop_on_opponents and adj != origin and MoveButtons.hasOpponentShips(game, player, adj):
                    continue
                seen.add((adj, next_jump))
                queue.append((adj, next_path, next_jump))
        return [origin, destination]

    @staticmethod
    def getMovableShipsOfType(game: GamestateHelper, player, origin: str, shipType: str, moveCount=None):
        short = game.getShipShortName(shipType)
        if MoveButtons.carrier_pinned(game, player, origin, shipType):
            return 0
        shipName = f"{player['color']}-{short}"
        ships = game.gamestate["board"][origin].get("player_ships", [])[:]
        movable = 0
        while shipName in ships and ExploreButtons.doesPlayerHaveUnpinnedShips(player, ships, game, origin):
            ships.remove(shipName)
            movable += 1
        # Armada Orders; free moves (moveCount 0 or 8) and callers without a moveCount are exempt.
        if (moveCount is not None and one_move_per_ship(player)
                and 1 <= int(moveCount) <= FactionData.action_apt(player, "move")):
            moves = player.get("armadaMoves", [])
            movable = max(0, movable - moves.count([origin, short]))  # a ship that moved cannot move again
            if len(moves) == 2 and FactionData.has(player, "armada_orders"):  # 3rd activation: the largest class of the three must appear once
                classes = [m[1] for m in moves] + [short]
                top = max(classes, key=ARMADA_RANK.get)
                if classes.count(top) > 1:
                    movable = 0
        return movable

    @staticmethod
    def getMovableShipTypes(game: GamestateHelper, player, origin: str, moveCount: str, ship_filter: str):
        shipTypes = ["interceptor", "cruiser", "dreadnought"]
        if FactionData.mobile_starbase(player):
            shipTypes.append("starbase")
        if ship_filter == "sb":
            shipTypes = ["starbase"]
        if ship_filter == "int":  # the extra Gnats activation
            shipTypes = ["interceptor"]
        ships = game.gamestate["board"][origin].get("player_ships", [])
        movable = []
        for shipType in shipTypes:
            key = {"dreadnought": "dread"}.get(shipType, shipType)
            if not player.get(f"{key}_parts"):
                continue
            shipTest = f"{player['color']}-{game.getShipShortName(shipType)}"
            if (shipTest in ships and MoveButtons.getMovableShipsOfType(game, player, origin, shipType, moveCount)
                    and PlayerShip(player, shipType).getRange() > 0):
                movable.append(shipType)
        return movable

    @staticmethod
    def buildShipTypeView(game: GamestateHelper, player, originT: str, moveCount: str,
                          ship_filter: str, nested: bool, phase: str):
        view = View()
        suffix = f"_herRegroup_{phase}" if nested else f"_{ship_filter}"
        for shipType in MoveButtons.getMovableShipTypes(game, player, originT, moveCount, ship_filter):
            ship = PlayerShip(player, shipType)
            shipEmoji = Emoji.getEmojiByName(player['color'] + game.getShipShortName(shipType))
            view.add_item(Button(label=f"{Hive.ship_label(player, shipType).capitalize()} (Range: {ship.getRange()})", emoji=shipEmoji,
                                 style=discord.ButtonStyle.blurple,
                                 custom_id=(f"FCID{player['color']}_moveThisShip_{originT}"
                                            f"_{shipType}_{moveCount}{suffix}")))
        if int(moveCount) > 1 and not nested:
            view.add_item(Button(label="Finish Action", style=discord.ButtonStyle.red,
                                 custom_id=f"FCID{player['color']}_finishAction"))
        return view

    @staticmethod
    def buildMoveQueueView(player, origin: str, shipType: str, moveCount: str, selected: int,
                           max_selected: int, suffix: str):
        view = View()
        view.add_item(Button(label=f"Add {Hive.ship_label(player, shipType).capitalize()} ({selected}/{max_selected})",
                             style=discord.ButtonStyle.blurple,
                             disabled=selected >= max_selected,
                             custom_id=(f"FCID{player['color']}_moveQueueAdd_{origin}_{shipType}"
                                        f"_{moveCount}_{selected}{suffix}")))
        view.add_item(Button(label="Reset Selection", style=discord.ButtonStyle.gray,
                             custom_id=(f"FCID{player['color']}_moveQueueReset_{origin}_{shipType}"
                                        f"_{moveCount}{suffix}")))
        view.add_item(Button(label=f"Done ({selected})", style=discord.ButtonStyle.green,
                             custom_id=(f"FCID{player['color']}_moveQueueDone_{origin}_{shipType}"
                                        f"_{moveCount}_{selected}{suffix}")))
        if int(moveCount) > 1 and "herRegroup" not in suffix:
            view.add_item(Button(label="Finish Action", style=discord.ButtonStyle.red,
                                 custom_id=f"FCID{player['color']}_finishAction"))
        view.add_item(Button(label="Restart Turn", style=discord.ButtonStyle.gray,
                             custom_id=f"FCID{player['color']}_restartTurn"))
        return view

    @staticmethod
    def getMoveQueueContext(buttonID: str, suffix_start: int):
        parts = buttonID.split("_")
        nested = "herRegroup" in parts[suffix_start:]
        phase = parts[-1] if nested else ""
        ship_filter = "all" if nested else (parts[suffix_start] if len(parts) > suffix_start else "all")
        suffix = f"_herRegroup_{phase}" if nested else f"_{ship_filter}"
        return nested, phase, ship_filter, suffix

    @staticmethod
    async def moveQueueAdd(game: GamestateHelper, player, interaction: discord.Interaction, buttonID: str):
        parts = buttonID.split("_")
        origin, shipType, moveCount, selected = parts[1], parts[2], parts[3], int(parts[4])
        nested, phase, _ship_filter, suffix = MoveButtons.getMoveQueueContext(buttonID, 5)
        max_selected = min(MoveButtons.getMovableShipsOfType(game, player, origin, shipType, moveCount),
                           MoveButtons.getRemainingMoveActivations(player, int(moveCount), nested))
        selected = min(selected + 1, max_selected)
        view = MoveButtons.buildMoveQueueView(player, origin, shipType, moveCount, selected, max_selected, suffix)
        await interaction.message.edit(content=(f"{player['player_name']}, select how many {Hive.ship_label(player, shipType)}s to move "
                                               f"from {game.get_tile_label(origin)} "
                                               f"({max_selected} activations available)."), view=view)

    @staticmethod
    async def moveQueueReset(game: GamestateHelper, player, interaction: discord.Interaction, buttonID: str):
        parts = buttonID.split("_")
        origin, moveCount = parts[1], parts[3]
        nested, phase, ship_filter, _suffix = MoveButtons.getMoveQueueContext(buttonID, 4)
        view = MoveButtons.buildShipTypeView(game, player, origin, moveCount, ship_filter, nested, phase)
        if nested:
            MoveButtons.addRegroupBackButton(view, player, phase)
        view.add_item(Button(label="Restart Turn", style=discord.ButtonStyle.gray,
                             custom_id=f"FCID{player['color']}_restartTurn"))
        await interaction.message.edit(content=(f"{player['player_name']}, select the ship to move from "
                                               f"{game.get_tile_label(origin)}"), view=view)

    @staticmethod
    async def moveQueueDone(game: GamestateHelper, player, interaction: discord.Interaction, buttonID: str):
        parts = buttonID.split("_")
        origin, shipType, moveCount, selected = parts[1], parts[2], parts[3], int(parts[4])
        nested, phase, _ship_filter, suffix = MoveButtons.getMoveQueueContext(buttonID, 5)
        max_selected = min(MoveButtons.getMovableShipsOfType(game, player, origin, shipType, moveCount),
                           MoveButtons.getRemainingMoveActivations(player, int(moveCount), nested))
        if selected < 1 or selected > max_selected:
            await interaction.followup.send("That many ships can no longer move from this sector.", ephemeral=True)
            return
        await MoveButtons.moveThisShip(game, player, interaction,
                                       f"moveThisShip_{origin}_{shipType}_{moveCount}_q{selected - 1}{suffix}")

    @staticmethod
    async def moveQueueContinue(game: GamestateHelper, player, interaction: discord.Interaction,
                                buttonID: str, player_helper: PlayerHelper):
        parts = buttonID.split("_")
        origin, shipType, destination = parts[1], parts[2], parts[3]
        moveCount, remaining = int(parts[4]), int(parts[5])
        if player.get("passed") or not 1 < moveCount <= FactionData.action_apt(player, "move"):
            await interaction.message.delete()
            await interaction.channel.send("No move activations remain for the queued ship.")
            await MoveButtons.sendMoveContinuation(game, player, interaction, moveCount - 1)
            return
        if (MoveButtons.getMovableShipsOfType(game, player, origin, shipType, moveCount) < 1
                or destination not in MoveButtons.getShipDestinations(game, player, origin, shipType)):
            await interaction.message.delete()
            await interaction.channel.send(f"The queued {Hive.ship_label(player, shipType)} can no longer move to "
                                           f"{game.get_tile_label(destination)}.")
            await MoveButtons.sendMoveContinuation(game, player, interaction, moveCount - 1)
            return
        await MoveButtons.moveTo(game, player, interaction,
                                 f"moveTo_{origin}_{shipType}_{destination}_{moveCount}_q{remaining - 1}_all",
                                 player_helper)

    @staticmethod
    def addRegroupBackButton(view: View, player, phase: str):
        if phase == "before":
            view.add_item(Button(label="Back to Build", style=discord.ButtonStyle.gray,
                                 custom_id=f"FCID{player['color']}_herBackToBuild"))
        else:
            view.add_item(Button(label="Finish Action", style=discord.ButtonStyle.red,
                                 custom_id=f"FCID{player['color']}_finishAction"))

    @staticmethod
    def getListOfUnpinnedShipTiles(game: GamestateHelper, player, ship_filter="all"):
        tile_map = game.gamestate["board"]
        ship_types = ("int", "cru", "drd")
        if FactionData.mobile_starbase(player):
            ship_types += ("sb",)
        if ship_filter == "sb":
            ship_types = ("sb",)
        if ship_filter == "int":
            ship_types = ("int",)
        tiles = []
        for tile in tile_map:
            if "player_ships" in tile_map[tile]:
                if not any(f"{player['color']}-{ship}" in tile_map[tile]["player_ships"]
                           for ship in ship_types):
                    continue
                if ExploreButtons.doesPlayerHaveUnpinnedShips(player, tile_map[tile]["player_ships"], game, tile):
                    tiles.append(tile)
        return tiles

    @staticmethod
    async def startMove(game: GamestateHelper, player, interaction: discord.Interaction, buttonID: str, button: bool):
        await MoveButtons.expireSymbiotes(game, player, interaction.channel)
        nested = "herRegroup" in buttonID
        raid_resume = "herRaidResume" in buttonID
        phase = buttonID.rsplit("_", 1)[1] if nested else ""
        moveCount = 1
        ship_filter = "all"
        if "_" in buttonID:
            moveCount = buttonID.split("_")[1]
        if not nested and str(moveCount) != "0" and player.pop("reaverFreeMoveContext", None) is not None:
            game.update()
        # 8 is the free-move sentinel a discovery tile starts; it spends no activation.
        if buttonID == "startMove":
            reset = player.pop("infinitePossibilitiesUsed", None) is not None
            reset = player.pop("moveActionCharged", None) is not None or reset
            reset = player.pop("pulsarMove", None) is not None or reset
            reset = player.pop("armadaMoves", None) is not None or reset
            if FactionData.has(player, "raid") or FactionData.has(player, "regroup"):
                player["herCrossUsed"] = False
                player["herRaidCharged"] = False
                reset = True
            if button:
                player["moveActionActive"] = True
                player["movesThisAction"] = 0
                player.pop("reactMoveNeedsStarbase", None)
                reset = True
            if reset:
                game.update()
        elif not nested:
            error = MoveButtons.move_activation_error(player, int(moveCount))
            if error:
                if int(moveCount) > FactionData.action_apt(player, "move") and int(moveCount) != 8 \
                        and not player.get("passed"):
                    if button and interaction.message is not None:
                        await interaction.message.delete()
                    await MoveButtons.sendMoveContinuation(game, player, interaction, int(moveCount) - 1)
                    return
                if button and interaction.message is not None:
                    await interaction.message.delete()
                await interaction.followup.send(error, ephemeral=True)
                return
        if not nested and len(buttonID.split("_")) > 2 and not raid_resume:
            ship_filter = buttonID.split("_")[2]
        view = View()
        tiles = MoveButtons.getListOfUnpinnedShipTiles(game, player, ship_filter)
        armada_hidden = False
        if (one_move_per_ship(player) and not nested
                and 1 <= int(moveCount) <= FactionData.action_apt(player, "move")):
            movable_tiles = [tile for tile in tiles
                             if MoveButtons.getMovableShipTypes(game, player, tile, moveCount, ship_filter)]
            armada_hidden = len(movable_tiles) < len(tiles)
            tiles = movable_tiles
        suffix = f"_herRegroup_{phase}" if nested else ""
        if not nested and ship_filter != "all":
            suffix = f"_{ship_filter}"
        for tile in tiles:
            view.add_item(Button(label=game.get_tile_label(tile), style=discord.ButtonStyle.red,
                                 custom_id=f"FCID{player['color']}_moveFrom_{tile}_{moveCount}{suffix}"))
        raid_offer = (not player.get("passed") and FactionData.has(player, "raid")
                      and not player.get("pulsarMove") and not player.get("herCrossUsed")
                      and int(moveCount) <= FactionData.action_apt(player, "move"))
        if nested:
            MoveButtons.addRegroupBackButton(view, player, phase)
        elif raid_offer:
            view.add_item(Button(label="Build Activation (1)", style=discord.ButtonStyle.green,
                                 custom_id=f"FCID{player['color']}_herRaidBuild_{moveCount}"))
        if buttonID == "startMove":
            UpgradeButtons.addInfinitePossibilitiesButton(view, game, player, "move")
        if raid_resume or player.get("moveActionCharged"):
            view.add_item(Button(label="Finish Action", style=discord.ButtonStyle.red,
                                 custom_id=f"FCID{player['color']}_finishAction"))
        view.add_item(Button(label="Restart Turn", style=discord.ButtonStyle.gray,
                             custom_id=f"FCID{player['color']}_restartTurn"))
        if button:
            if moveCount == 1 and not nested:
                move_kind = "Move reaction" if player.get("passed") else "turn"
                await interaction.channel.send(f"{player['player_name']} is using their {move_kind} to move")
            await interaction.message.delete()
        message = f"{player['player_name']} Select the tile you would like to move from"
        if player.get("reaverFreeMove") is not None and str(moveCount) == "0":
            message = f"{player['player_name']}, Reaver: free Interceptor move — select the tile you would like to move from"
        if not tiles:
            message = (f"{player['player_name']}, you have no "
                       f"{'Interceptor' if ship_filter == 'int' else 'ship'} that can move.")
        if raid_offer and not nested:
            message += ". Raid: this Move action also includes one Build activation"
        if armada_hidden:
            message += (f". {one_move_per_ship_label(player)}: each Move activation must use a different ship; "
                        "ships that already moved this action are not shown")
        await interaction.channel.send(message, view=view)
        drawing = DrawHelper(game.gamestate)
        if len(tiles) > 0:
            asyncio.create_task(interaction.followup.send(file=await asyncio.to_thread(drawing.mergeLocationsFile,
                                                                                       tiles), ephemeral=True))

    @staticmethod
    async def startHarvesterMove(game: GamestateHelper, player, interaction: discord.Interaction):
        """The free Harvester move that belongs to an Explore action."""
        if not FactionData.has(player, "harvester"):
            return
        if player.get("harvester_free_move_used"):
            await interaction.followup.send("You already moved a Harvester for free this Explore action.",
                                            ephemeral=True)
            return
        if not MoveButtons.getListOfUnpinnedShipTiles(game, player, "sb"):
            await interaction.followup.send("Your Harvester is pinned and cannot move.", ephemeral=True)
            return
        player["harvester_free_move_used"] = True
        game.update()
        await MoveButtons.startMove(game, player, interaction, "startMove_0_sb", True)

    @staticmethod
    async def moveFrom(game: GamestateHelper, player, interaction: discord.Interaction, buttonID: str):
        originT = buttonID.split("_")[1]
        moveCount = buttonID.split("_")[2]
        nested = "herRegroup" in buttonID
        phase = buttonID.rsplit("_", 1)[1] if nested else ""
        ship_filter = "all" if nested else (buttonID.split("_")[3] if len(buttonID.split("_")) > 3 else "all")
        if (str(moveCount) == "0" and player.get("reaverFreeMove") is None
                and not FactionData.has(player, "harvester")):
            await interaction.followup.send("That free move is no longer available.", ephemeral=True)
            return
        view = MoveButtons.buildShipTypeView(game, player, originT, moveCount, ship_filter, nested, phase)
        if nested:
            MoveButtons.addRegroupBackButton(view, player, phase)
        view.add_item(Button(label="Restart Turn", style=discord.ButtonStyle.gray,
                             custom_id=f"FCID{player['color']}_restartTurn"))
        label = game.get_tile_label(originT)
        content = f"{player['player_name']}, select the ship you would like to move from {label}"
        movable_types = MoveButtons.getMovableShipTypes(game, player, originT, moveCount, ship_filter)
        if str(moveCount) == "0" and player.get("reaverFreeMove") is not None:
            content = (f"{player['player_name']}, Reaver: free Interceptor move — "
                       f"select the ship you would like to move from {label}")
        if not movable_types:
            ships = game.gamestate["board"].get(originT, {}).get("player_ships", [])
            if (FactionData.has(player, "no_drive")
                    and any(ship == f"{player['color']}-int" for ship in ships)
                    and PlayerShip(player, "interceptor").getRange() <= 0):
                content = (f"{player['player_name']}, no ship can move from {label}."
                           " No Drive: Interceptors have no Drive and can only move with a Carrier.")
            elif (any(ship == f"{player['color']}-drd" for ship in ships)
                    and MoveButtons.carrier_pinned(game, player, originT, "dreadnought")):
                content = (f"{player['player_name']}, no ship can move from {label}."
                           " Carrier: the Dreadnought is the first ship pinned in that sector.")
            elif (one_move_per_ship(player) and not nested
                    and 1 <= int(moveCount) <= FactionData.action_apt(player, "move")):
                content = (f"{player['player_name']}, no ship can move from {label}. {one_move_per_ship_label(player)}: each Move "
                           f"activation must use a different ship, and the ships there already moved this action.")
        await interaction.message.delete()
        await interaction.channel.send(content, view=view)

    @staticmethod
    def getTilesInRange(game: GamestateHelper, player, origin: str, shipRange: int, jumpDrivePresent: int,
                        stop_on_opponents: bool = False):
        configs = Properties()
        if game.gamestate.get("5playerhyperlane"):
            if game.gamestate.get("player_count") == 5:
                with open("data/tileAdjacencies_5p.properties", "rb") as f:
                    configs.load(f)
            elif game.gamestate.get("player_count") == 4:
                with open("data/tileAdjacencies_4p.properties", "rb") as f:
                    configs.load(f)
            else:
                with open("data/tileAdjacencies.properties", "rb") as f:
                    configs.load(f)
        else:
            with open("data/tileAdjacencies.properties", "rb") as f:
                configs.load(f)
        tile_map = game.gamestate["board"]
        player_helper = PlayerHelper(game.get_player_from_color(player["color"]), player)
        techsResearched = player_helper.getTechs()
        wormHoleGen = "wog" in techsResearched
        if "shrine_in_storage" in player:
            if all(player_helper.stats["shrine_in_storage"][n] == 0 for n in [0, 1, 2]):
                wormHoleGen = True
        jumpDrive = False
        if jumpDrivePresent == 1:
            jumpDrive = True

        def recursive_search(pos, distance, visited, jumpDriveAvailable):
            if distance > shipRange:
                return
            if pos not in tile_map:
                return
            if "player_ships" not in tile_map[pos]:
                return
            visited.add(pos)
            player_ships = tile_map[pos]["player_ships"][:]
            player_ships.append(f"{player['color']}-cruiser")  # adding phantom ship so I can reuse a method
            if not ExploreButtons.doesPlayerHaveUnpinnedShips(player, player_ships, game, pos):
                return
            if stop_on_opponents and pos != origin and MoveButtons.hasOpponentShips(game, player, pos):
                return

            candidates = tile_map[pos].get("adjacent") or configs.get(pos)[0].split(",")
            for adjTile in candidates:
                if ("nebula_internal" in tile_map.get(adjTile, {})
                        and adjTile not in tile_map[pos].get("nebula_internal", [])):
                    parent = adjTile
                    subsectors = [parent, *tile_map[parent].get("nebula_internal", [])]
                    border_subsector = next((subsector for subsector in subsectors
                                             if pos in tile_map[subsector].get("adjacent", [])), None)
                    if border_subsector is not None:
                        adjTile = border_subsector
                    else:
                        edge_source = tile_map[pos].get("nebula_parent", pos)
                        edge = configs.get(edge_source)[0].split(",").index(adjTile)
                        adjTile = game.nebula_subsector_for_edge(adjTile, (edge + 3) % 6)
                if adjTile in tile_map and InfluenceButtons.areTwoTilesAdjacent(game, pos, adjTile,
                                                                                configs, wormHoleGen):
                    recursive_search(adjTile, distance + 1, visited, jumpDriveAvailable)
                elif jumpDriveAvailable and "wormholes" in tile_map.get(adjTile, []):
                    recursive_search(adjTile, distance + 1, visited, False)
            if tile_map[pos].get("warp", 0) == 1:
                for tile in tile_map:
                    if tile_map[tile].get("warp", 0) == 1:
                        recursive_search(tile, distance + 1, visited, jumpDriveAvailable)

        visited_tiles = set()
        recursive_search(origin, 0, visited_tiles, jumpDrive)
        return visited_tiles

    @staticmethod
    async def moveThisShip(game: GamestateHelper, player, interaction: discord.Interaction, buttonID: str):
        queue_remaining = MoveButtons.getMoveQueueCount(buttonID)
        is_queued_move = MoveButtons.hasMoveQueueMarker(buttonID)
        buttonID = MoveButtons.withoutMoveQueueCount(buttonID)
        view = View()
        originT = buttonID.split("_")[1]
        shipType = buttonID.split("_")[2]
        moveCount = buttonID.split("_")[3]
        nested = "herRegroup" in buttonID
        phase = buttonID.rsplit("_", 1)[1] if nested else ""
        ship_filter = "all" if nested else (buttonID.split("_")[4] if len(buttonID.split("_")) > 4 else "all")
        if (str(moveCount) == "0" and player.get("reaverFreeMove") is None
                and not FactionData.has(player, "harvester")):
            await interaction.followup.send("That free move is no longer available.", ephemeral=True)
            return
        suffix = f"_herRegroup_{phase}" if nested else f"_{ship_filter}"
        ship = PlayerShip(player, shipType)
        shipRange = ship.getRange()
        movable = MoveButtons.getMovableShipsOfType(game, player, originT, shipType, moveCount)
        max_selected = min(movable, MoveButtons.getRemainingMoveActivations(player, int(moveCount), nested))
        # Armada Orders: one ship per activation, so no batching
        if not is_queued_move and max_selected > 1 and not FactionData.has(player, "armada_orders"):
            view = MoveButtons.buildMoveQueueView(player, originT, shipType, moveCount, 1, max_selected, suffix)
            await interaction.message.edit(content=(f"{player['player_name']}, select how many {Hive.ship_label(player, shipType)}s to move "
                                                   f"from {game.get_tile_label(originT)} "
                                                   f"({max_selected} activations available)."), view=view)
            return
        if not movable or shipRange <= 0:
            await interaction.message.delete()
            if is_queued_move:
                await interaction.channel.send(f"The remaining {Hive.ship_label(player, shipType)}s can no longer move from "
                                                f"{game.get_tile_label(originT)}.")
                await MoveButtons.sendMoveContinuation(game, player, interaction, max(0, int(moveCount) - 1))
            else:
                await interaction.channel.send(f"No {Hive.ship_label(player, shipType)}s can move from {game.get_tile_label(originT)} right now.")
            return
        tiles = MoveButtons.getShipDestinations(game, player, originT, shipType)
        # Discord caps a view at 25 children, so the action buttons below need their slots reserved.
        action_buttons = 2 if nested or int(moveCount) > 1 else 1
        first_page_size = 25 - action_buttons
        destination_buttons = [Button(label=game.get_tile_label(destination), style=discord.ButtonStyle.blurple,
                                      custom_id=(f"FCID{player['color']}_moveTo_{originT}"
                                                 f"_{shipType}_{destination}_{moveCount}"
                                                 f"_q{queue_remaining}{suffix}"))
                               for destination in tiles]
        for button in destination_buttons[:first_page_size]:
            view.add_item(button)
        extra_pages = [destination_buttons[index:index + 25]
                       for index in range(first_page_size, len(destination_buttons), 25)]
        if nested:
            MoveButtons.addRegroupBackButton(view, player, phase)
        elif int(moveCount) > 1:
            view.add_item(Button(label="Finish Action", style=discord.ButtonStyle.red,
                                 custom_id=f"FCID{player['color']}_finishAction"))
        view.add_item(Button(label="Restart Turn", style=discord.ButtonStyle.gray,
                             custom_id=f"FCID{player['color']}_restartTurn"))

        await interaction.message.delete()
        prefix = ("Reaver free Interceptor move: " if str(moveCount) == "0"
                  and player.get("reaverFreeMove") is not None else "")
        await interaction.channel.send(f"{player['player_name']}, {prefix}select the tile you would like to move "
                                       f"{Hive.with_article(Hive.ship_label(player, shipType))} from "
                                       f"{game.get_tile_label(originT)} to.", view=view)
        for page in extra_pages:
            page_view = View()
            for button in page:
                page_view.add_item(button)
            await interaction.channel.send("Additional Options", view=page_view)
        drawing = DrawHelper(game.gamestate)
        if len(tiles) < 15 and len(tiles) > 0:
            asyncio.create_task(interaction.followup.send(file=await asyncio.to_thread(drawing.mergeLocationsFile,
                                                                                       tiles), ephemeral=True))


    

    @staticmethod
    async def moveTo(game: GamestateHelper, player, interaction: discord.Interaction,
                     buttonID: str, player_helper: PlayerHelper):
        queue_remaining = MoveButtons.getMoveQueueCount(buttonID)
        originT = buttonID.split("_")[1]
        shipType = buttonID.split("_")[2]
        destination = buttonID.split("_")[3]
        moveCount = int(buttonID.split("_")[4])
        player_color = player["color"]
        shipName = f"{player_color}-{game.getShipShortName(shipType)}"
        nested = "herRegroup" in buttonID
        reaver_free = moveCount == 0 and player.get("reaverFreeMove") is not None
        symbiote = moveCount == 0 and FactionData.has(player, "symbiotes") and not reaver_free
        if symbiote:
            offer = player.get("hiveSymbiote", {})
            if (offer.get("message") != interaction.message.id or offer.get("origin") != originT
                    or offer.get("destination") != destination or shipType not in offer.get("ships", [])
                    or offer.get("carrier") not in game.gamestate["board"][destination]["player_ships"]
                    or not MoveButtons.getMovableShipsOfType(game, player, originT, shipType)):
                await interaction.followup.send("That Symbiote move is no longer available.", ephemeral=True)
                return
        error = MoveButtons.move_activation_error(player, moveCount, shipType, nested, symbiote)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        if reaver_free and game.getShipShortName(shipType) != "int":
            await interaction.followup.send("Reaver: only an Interceptor can take that free move.", ephemeral=True)
            return
        if not symbiote:
            board = game.gamestate["board"]
            if (originT not in board or destination not in board
                    or "player_ships" not in board[originT] or "player_ships" not in board[destination]):
                await interaction.followup.send("That move is no longer available.", ephemeral=True)
                return
            short = game.getShipShortName(shipType)
            if (short in ("int", "cru", "drd", "sb")
                    and not player.get(f"{PlayerHelper.blueprint_key(short)}_parts")):
                await interaction.followup.send("Your faction does not have that ship blueprint.", ephemeral=True)
                return
            if PlayerShip(player, shipType).getRange() <= 0:
                await interaction.followup.send("That ship has no Drive and cannot move on its own.",
                                                ephemeral=True)
                return
            if MoveButtons.carrier_pinned(game, player, originT, shipType):
                await interaction.followup.send(
                    "Carrier: the Dreadnought is the first ship pinned in that sector and cannot move out.",
                    ephemeral=True)
                return
            count = int(moveCount) if not nested else None
            if MoveButtons.getMovableShipsOfType(game, player, originT, shipType, count) < 1:
                await interaction.followup.send(
                    f"No {Hive.ship_label(player, shipType)}s can move from {game.get_tile_label(originT)} right now.",
                    ephemeral=True)
                return
            mobile_starbase = shipType in ("starbase", "sb") and FactionData.has(player, "mobile_monasteries")
            if mobile_starbase and (board[originT].get("owner") != player["color"]
                                    or board[destination].get("owner") != player["color"]):
                await interaction.followup.send(
                    f"That {Hive.ship_label(player, shipType)} cannot move to {game.get_tile_label(destination)}.",
                    ephemeral=True)
                return
            # Bare unit-test boards may skip orientation/adjacency; only check when a legal move exists.
            if (board[originT].get("adjacent") != []
                    and "orientation" in board[originT] and "orientation" in board[destination]):
                destinations = MoveButtons.getShipDestinations(game, player, originT, shipType)
                if destinations and destination not in destinations:
                    await interaction.followup.send(
                        f"That {Hive.ship_label(player, shipType)} cannot move to {game.get_tile_label(destination)}.",
                        ephemeral=True)
                    return
        await MoveButtons.expireSymbiotes(game, player, interaction.channel)
        carrier_path = None
        if (not nested and not symbiote and not player.get("passed")
                and MoveButtons.is_carrier_dread(player, shipType)):
            carrier_path = MoveButtons.getMovePath(game, player, originT, destination, shipType)
        if one_move_per_ship(player) and 1 <= moveCount <= FactionData.action_apt(player, "move"):
            if MoveButtons.getMovableShipsOfType(game, player, originT, shipType, moveCount) < 1:
                # a stale button, a ship that already moved, or a bad 3rd class
                await interaction.channel.send(f"{one_move_per_ship_label(player)}: no {Hive.ship_label(player, shipType)} can make that move now.")
                return
            player_helper.stats.setdefault("armadaMoves", []).append([destination, game.getShipShortName(shipType)])
        tile_ships = game.gamestate["board"][destination]["player_ships"]
        moved = game.move_unit(shipName, originT, destination)
        game.fixshipsOrder(destination)
        drawing = DrawHelper(game.gamestate)
        label = Hive.ship_label(player, shipType)
        shown = label.capitalize()
        if moveCount == 0 and reaver_free:
            what = "Reaver: moved 1 Interceptor for free"
        elif moveCount == 0 and FactionData.has(player, "symbiotes"):
            what = f"Symbiote teleport: moved {Hive.with_article(shown)}"
        else:
            what = f"Moved {Hive.with_article(label)}"
        if moveCount == 2 and shipType == "starbase" and FactionData.starbase_react_bonus(player) \
                and buttonID.endswith("_sb"):
            what += " (Mobile Monasteries bonus)"
        await interaction.channel.send(f"{player['player_name']} {what} from "
                                       f"{game.get_tile_label(originT)} to {game.get_tile_label(destination)}.",
                                       file=await asyncio.to_thread(drawing.board_tile_image_file, destination))
        owner = game.gamestate["board"][destination]["owner"]
        if tile_ships:
            p2_color = tile_ships[0].split("-")[0]
        if (owner != 0 and isinstance(owner, str) and owner != player_color
                and not game.areAllied(player_color, owner)):
            p2 = game.getPlayerObjectFromColor(owner)
            player_helper2 = PlayerHelper(game.get_player_from_color(owner), p2)
            player_helper2.permanentlyPassTurn(False)
            game.update_player(player_helper2)
            await interaction.channel.send(p2["player_name"] + " your system has been invaded")
        if (tile_ships and owner == 0 and p2_color != "ai" and p2_color != player_color
                and not game.areAllied(player_color, p2_color)):
            p2 = game.getPlayerObjectFromColor(p2_color)
            player_helper2 = PlayerHelper(game.get_player_from_color(p2_color), p2)
            player_helper2.permanentlyPassTurn(False)
            game.update_player(player_helper2)
            await interaction.channel.send(p2["player_name"] + f" another player has entered an airspace you occupy")
        lost = False  # destroyed by a black hole
        if "bh" in game.gamestate["board"][destination].get("type", ""):
            bhtype = game.gamestate["board"][destination]["type"]
            random_number = random.randint(1, 6)
            roundNum = 1
            shipModel = PlayerShip(player, shipName.split("-")[1])
            if "roundNum" in game.gamestate:
                roundNum = game.gamestate["roundNum"]
            location = " any inner (first ring) sector"
            if "border" in game.gamestate["board"][destination]["type"]:
                location = " any tile with a wormhole facing an empty space."
            msg = f"This is a black hole tile, and the ship rolled a {random_number}. That means it will "
            destroyed = False
            damage = game.ship_damage(destination, moved)
            if random_number == 1 or random_number == 6:
                msg += " take one damage and "
                damage += 1
                if shipModel.hull >= damage:
                    msg += f"then teleport to {location}."
                else:
                    msg += "thus die due to lack of hull."
                    destroyed = True
            elif random_number == 2 or random_number == 3:
                if roundNum == 8:
                    msg += "die as it would return after the game ends."
                    destroyed = True
                else:
                    msg += f"go away for now and return next round on one of your actions, teleporting to {location}."
                    if "blackHoleReturn" not in player_helper.stats:
                        player_helper.stats["blackHoleReturn"] = []
                    player_helper.stats["blackHoleReturn"].append(f"{bhtype}_{shipName}_{roundNum + 1}")
                    game.update_player(player_helper)
            else:
                if roundNum > 6:
                    msg += "die as it would return after the game ends."
                    destroyed = True
                else:
                    msg += "go away for now and return in 2 rounds on one of your actions, teleporting to {location}."
                    if "blackHoleReturn" not in player_helper.stats:
                        player_helper.stats["blackHoleReturn"] = []
                    player_helper.stats["blackHoleReturn"].append(f"{bhtype}_{shipName}_{roundNum + 2}")
                    game.update_player(player_helper)
            if destroyed:
                game.destroy_ship(moved, destination, "blackhole")
                lost = True
                from Buttons.Hive import HiveButtons
                await HiveButtons.offerLocks(game, interaction.channel)
            else:
                game.remove_units([moved], destination)
                if Hive.has_queen(player) and shipName == f"{player_color}-sb":
                    player["ship_stock"][3] = 0  # the living Queen stays reserved while off the board
                    game.update_player(player_helper)
            await interaction.channel.send(msg)

            if random_number == 1 or random_number == 6:
                if "teleport" in msg:
                    await interaction.channel.send(player["player_name"] + " Select a tile to return the ship to",
                                                   view=BlackHoleButtons.findBlackHoleOptions(game, player, shipName,
                                                                                              bhtype, damage))
            if game.gamestate["board"][destination]["disctile"] > 0:
                await DiscoveryTileButtons.exploreDiscoveryTile(game, destination, interaction, player)

        if nested:
            player_helper.stats["herCrossUsed"] = True
        elif moveCount == 1:
            cog_charged = player.pop("moveActionCharged", False)
            raid_charged = player.pop("herRaidCharged", False)
            if not (cog_charged or raid_charged):
                player_helper.spend_influence_on_action("move")
        if not nested and 1 <= moveCount <= FactionData.action_apt(player, "move"):
            player_helper.stats["movesThisAction"] = moveCount
            if player.get("passed") and FactionData.starbase_react_bonus(player):
                if moveCount == 1:
                    player_helper.stats["reactMoveNeedsStarbase"] = shipType not in ("starbase", "sb")
                elif moveCount == 2:
                    player_helper.stats["reactMoveNeedsStarbase"] = False
        game.update_player(player_helper)
        player_helper.specifyDetailsOfAction(f"Moved {Hive.with_article(Hive.ship_label(player, shipType))} from {originT} to {destination}.")
        game.update_player(player_helper)
        if symbiote:  # the carrier already paid for this move
            return
        if nested:
            phase = buttonID.rsplit("_", 1)[1]
            from Buttons.Build import BuildButtons
            if phase == "before":
                await interaction.message.delete()
                await BuildButtons.startBuild(game, player, interaction, "startBuild2_herRegroupResume",
                                              player_helper)
            elif BuildButtons.buildsLeft(player_helper.stats, player["build_apt"]) > 0:
                # Regroup adds the move to the Build action; a finished build must not end it.
                await interaction.message.delete()
                await BuildButtons.startBuild(game, player, interaction,
                                              "startBuild2_herRegroupResumeAfter", player_helper)
            else:
                from Buttons.Turn import TurnButtons
                await TurnButtons.finishAction(player, game, interaction, player_helper)
            return
        queue_suffix = ""
        if queue_remaining:
            if nested:
                queue_suffix = f"_herRegroup_{phase}"
            else:
                ship_filter = buttonID.rsplit("_q", 1)[-1]
                ship_filter = ship_filter.rsplit("_", 1)[-1]
                queue_suffix = f"_{ship_filter}" if ship_filter in ("all", "sb", "int") else "_all"
        if reaver_free:
            return_count = int(player.pop("reaverFreeMove", moveCount))
            context = player.pop("reaverFreeMoveContext", {}) or {}
            game.update_player(player_helper)
            await interaction.message.delete()
            await MoveButtons.sendMoveContinuation(game, player, interaction, return_count,
                                                   context.get("queue_remaining", 0), context.get("origin", ""),
                                                   context.get("shipType", ""), context.get("suffix", ""),
                                                   context.get("destination_label", ""),
                                                   context.get("destination", ""), reaver_offer=False)
            return
        if (not nested and not lost and not player.get("passed") and FactionData.has(player, "carrier")
                and game.getShipShortName(shipType) == "drd"
                and f"{player_color}-drd" in game.gamestate["board"][destination].get("player_ships", [])
                and (1 <= moveCount <= FactionData.action_apt(player, "move") or player.get("pulsarMove"))):
            path = carrier_path or [originT, destination]
            if len(path) <= 2:
                ints = [ship for ship in game.gamestate["board"][originT].get("player_ships", [])
                        if ship == f"{player_color}-int"]
                if ints:
                    max_carry = min(4, len(ints))
                    player["carrierOffer"] = {
                        "origin": originT, "destination": destination, "moveCount": moveCount,
                        "queue_remaining": queue_remaining, "queue_suffix": queue_suffix,
                        "shipType": shipType, "destination_label": game.get_tile_label(destination),
                        "max": max_carry,
                    }
                    game.update_player(player_helper)
                    view = View()
                    for count in range(1, max_carry + 1):
                        view.add_item(Button(label=f"Carry {count} Interceptor{'s' if count != 1 else ''}",
                                             style=discord.ButtonStyle.green,
                                             custom_id=f"FCID{player_color}_carrierChoose_{count}"))
                    view.add_item(Button(label="No Interceptors", style=discord.ButtonStyle.gray,
                                         custom_id=f"FCID{player_color}_carrierChoose_0"))
                    await interaction.message.delete()
                    await interaction.channel.send(
                        f"{player['player_name']}, Carrier: choose how many Interceptors move with the Dreadnought"
                        f" from {game.get_tile_label(originT)} to {game.get_tile_label(destination)}"
                        f" (up to {max_carry}).", view=view)
                    return
            else:
                pickup_sectors = [tile for index, tile in enumerate(path[:-1])
                                  if any(ship == f"{player_color}-int"
                                         for ship in game.gamestate["board"].get(tile, {}).get("player_ships", []))]
                max_carry = min(4, sum(game.gamestate["board"].get(tile, {}).get("player_ships", [])
                                       .count(f"{player_color}-int") for tile in pickup_sectors))
                if max_carry:
                    offer = {
                        "mode": "path", "path": path, "moved": 0,
                        "origin": originT, "destination": destination, "moveCount": moveCount,
                        "queue_remaining": queue_remaining, "queue_suffix": queue_suffix,
                        "shipType": shipType, "destination_label": game.get_tile_label(destination),
                        "max": max_carry,
                    }
                    player["carrierOffer"] = offer
                    game.update_player(player_helper)
                    await interaction.message.delete()
                    route = " → ".join(game.get_tile_label(tile) for tile in path)
                    await interaction.channel.send(
                        f"{player['player_name']}, Carrier: up to {max_carry} Interceptors may be picked up and"
                        f" dropped off along the Dreadnought's route {route}. Choose moves one at a time,"
                        " then press Done.", view=MoveButtons.carrierPathView(game, player, offer))
                    return
        await interaction.message.delete()
        await MoveButtons.sendMoveContinuation(game, player, interaction, moveCount, queue_remaining,
                                               originT, shipType, queue_suffix, game.get_tile_label(destination),
                                               destination)
        if not lost and 1 <= moveCount <= FactionData.action_apt(player, "move"):
            await MoveButtons.offerSymbiotes(game, player, interaction, originT, shipType, destination)

    @staticmethod
    async def carrierChoose(game: GamestateHelper, player, interaction: discord.Interaction,
                            player_helper: PlayerHelper, buttonID: str):
        parts = buttonID.split("_")
        count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else -1
        offer = player.get("carrierOffer")
        if offer is None or offer.get("mode") == "path":
            await interaction.followup.send("That Carrier choice is no longer available.", ephemeral=True)
            return
        if count < 0 or count > offer["max"]:
            await interaction.followup.send("That Carrier choice is no longer available.", ephemeral=True)
            return
        origin, destination = offer["origin"], offer["destination"]
        color = player["color"]
        ints = [ship for ship in game.gamestate["board"].get(origin, {}).get("player_ships", [])
                if ship == f"{color}-int"]
        if count > len(ints):
            await interaction.followup.send("Those Interceptors are no longer in the starting sector.",
                                            ephemeral=True)
            return
        player.pop("carrierOffer", None)
        for _ in range(count):
            game.move_unit(f"{color}-int", origin, destination)
        if count:
            game.fixshipsOrder(destination)
            player_helper.specifyDetailsOfAction(
                f"Carrier moved {count} Interceptor{'s' if count != 1 else ''} with the Dreadnought.")
        game.update_player(player_helper)
        if interaction.message is not None:
            await interaction.message.delete()
        if count:
            drawing = DrawHelper(game.gamestate)
            await interaction.channel.send(
                f"{player['player_name']} carried {count} Interceptor{'s' if count != 1 else ''} from"
                f" {game.get_tile_label(origin)} to {game.get_tile_label(destination)}.",
                file=await asyncio.to_thread(drawing.board_tile_image_file, destination))
        await MoveButtons.sendMoveContinuation(game, player, interaction, offer["moveCount"],
                                               offer["queue_remaining"], origin, offer["shipType"],
                                               offer["queue_suffix"], offer["destination_label"], destination)

    @staticmethod
    def carrierPathView(game: GamestateHelper, player, offer):
        view = View()
        color = player["color"]
        board = game.gamestate["board"]
        path = offer["path"]
        if offer.get("moved", 0) < offer["max"]:
            for index, pickup in enumerate(path[:-1]):
                if f"{color}-int" not in board.get(pickup, {}).get("player_ships", []):
                    continue
                for drop in path[index + 1:]:
                    view.add_item(Button(
                        label=f"Carry INT: {game.get_tile_label(pickup)} → {game.get_tile_label(drop)}",
                        style=discord.ButtonStyle.green,
                        custom_id=f"FCID{color}_carrierMove_{pickup}_{drop}"))
        view.add_item(Button(label="Done", style=discord.ButtonStyle.red,
                             custom_id=f"FCID{color}_carrierDone"))
        return view

    @staticmethod
    async def finishCarrierPath(game: GamestateHelper, player, interaction: discord.Interaction,
                                player_helper: PlayerHelper, offer: dict):
        player.pop("carrierOffer", None)
        game.update_player(player_helper)
        if interaction.message is not None:
            try:
                await interaction.message.delete()
            except discord.NotFound:
                pass
        await MoveButtons.sendMoveContinuation(game, player, interaction, offer["moveCount"],
                                               offer["queue_remaining"], offer["origin"], offer["shipType"],
                                               offer["queue_suffix"], offer["destination_label"], offer["destination"])

    @staticmethod
    async def carrierPathMove(game: GamestateHelper, player, interaction: discord.Interaction,
                              player_helper: PlayerHelper, buttonID: str):
        parts = buttonID.split("_")
        offer = player.get("carrierOffer")
        if (len(parts) < 3 or offer is None or offer.get("mode") != "path"
                or offer.get("moved", 0) >= offer["max"]):
            await interaction.followup.send("That Carrier choice is no longer available.", ephemeral=True)
            return
        pickup, drop = parts[1], parts[2]
        path = offer["path"]
        if (pickup not in path or drop not in path or path.index(pickup) >= path.index(drop)
                or f"{player['color']}-int" not in game.gamestate["board"].get(pickup, {}).get("player_ships", [])):
            await interaction.followup.send("That Carrier move is no longer available.", ephemeral=True)
            return
        game.move_unit(f"{player['color']}-int", pickup, drop)
        game.fixshipsOrder(pickup)
        game.fixshipsOrder(drop)
        offer["moved"] = offer.get("moved", 0) + 1
        player["carrierOffer"] = offer
        player_helper.specifyDetailsOfAction(
            f"Carrier moved 1 Interceptor from {game.get_tile_label(pickup)} to {game.get_tile_label(drop)}.")
        game.update_player(player_helper)
        if interaction.message is not None:
            await interaction.message.delete()
        await interaction.channel.send(
            f"{player['player_name']} carried 1 Interceptor from {game.get_tile_label(pickup)} to"
            f" {game.get_tile_label(drop)} ({offer['moved']}/{offer['max']}).")
        if offer["moved"] >= offer["max"]:
            await MoveButtons.finishCarrierPath(game, player, interaction, player_helper, offer)
            return
        route = " → ".join(game.get_tile_label(tile) for tile in path)
        await interaction.channel.send(
            f"{player['player_name']}, Carrier route {route}: choose another Interceptor move or press Done.",
            view=MoveButtons.carrierPathView(game, player, offer))

    @staticmethod
    async def carrierDone(game: GamestateHelper, player, interaction: discord.Interaction,
                          player_helper: PlayerHelper):
        offer = player.get("carrierOffer")
        if offer is None or offer.get("mode") != "path":
            await interaction.followup.send("That Carrier choice is no longer available.", ephemeral=True)
            return
        await MoveButtons.finishCarrierPath(game, player, interaction, player_helper, offer)

    @staticmethod
    async def reaverFreeMove(game: GamestateHelper, player, interaction: discord.Interaction,
                             player_helper: PlayerHelper, buttonID: str):
        if not FactionData.has(player, "reaver"):
            await interaction.followup.send("Your faction cannot make a Reaver free move.", ephemeral=True)
            return
        if player.get("actionFinished"):
            await interaction.followup.send("That action has already finished.", ephemeral=True)
            return
        if (player.get("moveActionActive") is False or player.get("passed") or player.get("pulsarMove")
                or player.get("reaverFreeMove") is not None):
            await interaction.followup.send("That free Interceptor move is no longer available.", ephemeral=True)
            return
        parts = buttonID.split("_")
        move_count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
        context = player.get("reaverFreeMoveContext")
        if not context or context.get("moveCount") != move_count:
            await interaction.followup.send("That free Interceptor move is no longer available.", ephemeral=True)
            return
        movable = any(MoveButtons.getMovableShipTypes(game, player, tile, 0, "int")
                      for tile in MoveButtons.getListOfUnpinnedShipTiles(game, player, "int"))
        if not movable:
            await interaction.followup.send("No Interceptor can make that free move.", ephemeral=True)
            return
        player["reaverFreeMove"] = move_count
        game.update_player(player_helper)
        if interaction.message is not None:
            await interaction.message.delete()
        await interaction.channel.send(
            f"{player['player_name']}, Reaver: moving 1 Interceptor for free (no Move activation spent).")
        await MoveButtons.startMove(game, player, interaction, "startMove_0_int", False)

    @staticmethod
    async def offerSymbiotes(game: GamestateHelper, player, interaction: discord.Interaction, origin: str,
                             shipType: str, destination: str):
        """The Hive: a smaller unpinned ship may be teleported along (a moveTo that spends no activation)."""
        if not FactionData.has(player, "symbiotes"):
            return
        await MoveButtons.expireSymbiotes(game, player, interaction.channel)
        view = View()
        eligible = []
        moved_rank = Hive.SHIP_RANK[game.getShipShortName(shipType)]
        for short, name in (("int", "interceptor"), ("cru", "cruiser"), ("drd", "dreadnought")):
            if Hive.SHIP_RANK[short] < moved_rank and MoveButtons.getMovableShipsOfType(game, player, origin, name):
                eligible.append(name)
                view.add_item(Button(label=f"Teleport {Hive.with_article(name)}", style=discord.ButtonStyle.green,
                                     emoji=Emoji.getEmojiByName(player["color"] + short),
                                     custom_id=f"FCID{player['color']}_moveTo_{origin}_{name}_{destination}_0_q0"))
        if view.children:
            message = await interaction.channel.send(f"{player['player_name']}, Symbiotes: you may teleport one smaller"
                                                     f" ship from {game.get_tile_label(origin)} to"
                                                     f" {game.get_tile_label(destination)} for free.", view=view)
            player["hiveSymbiote"] = {"message": message.id, "origin": origin, "destination": destination,
                                      "ships": eligible,
                                      "carrier": f"{player['color']}-{game.getShipShortName(shipType)}"}
            game.update()

    @staticmethod
    async def expireSymbiotes(game: GamestateHelper, player, channel):
        offer = player.pop("hiveSymbiote", None)
        if offer is None:
            return
        game.update()
        try:
            message = await channel.fetch_message(offer["message"])
            await message.delete()
        except discord.NotFound:
            print(f"Symbiote offer {offer['message']} was already deleted.")

    @staticmethod
    async def sendMoveContinuation(game: GamestateHelper, player, interaction: discord.Interaction, moveCount: int,
                                   queue_remaining: int = 0, origin: str = "", shipType: str = "",
                                   suffix: str = "", destination_label: str = "", destination: str = "",
                                   reaver_offer: bool = True):
        view = View()
        if (moveCount > 0 and not player.get("passed") and FactionData.has(player, "raid")
                and not player.get("pulsarMove") and not player.get("herCrossUsed")
                and moveCount <= FactionData.action_apt(player, "move")):
            view.add_item(Button(label="Build Activation (1)", style=discord.ButtonStyle.green,
                                 custom_id=f"FCID{player['color']}_herRaidBuild_{moveCount + 1}"))
        # Infinite Possibilities is the first or LAST activation, so mid-action it ends the action
        return_to = "finish"
        if not player.get("pulsarMove"):
            UpgradeButtons.addInfinitePossibilitiesButton(view, game, player, return_to)
        if moveCount > 0 and FactionData.action_apt(player, "move") > moveCount and not player.get("passed"):
            view.add_item(Button(label="Move an additional ship", style=discord.ButtonStyle.green,
                                 custom_id=f"FCID{player['color']}_startMove_{moveCount + 1}"))
        if moveCount == 1 and FactionData.starbase_react_bonus(player):
            if game.getShipShortName(shipType) == "sb":
                if MoveButtons.getListOfUnpinnedShipTiles(game, player, "all"):
                    view.add_item(Button(label="Move an additional ship", style=discord.ButtonStyle.green,
                                         custom_id=f"FCID{player['color']}_startMove_2"))
            elif MoveButtons.getListOfUnpinnedShipTiles(game, player, "sb"):
                view.add_item(Button(label="Move a Starbase (bonus)", style=discord.ButtonStyle.green,
                                     custom_id=f"FCID{player['color']}_startMove_2_sb"))
        if (queue_remaining > 0 and moveCount > 0 and FactionData.action_apt(player, "move") > moveCount
                and not player.get("passed")):
            view.add_item(Button(label=f"Move next queued {Hive.ship_label(player, shipType)} to {destination_label}"
                                       f" ({queue_remaining} left)",
                                 style=discord.ButtonStyle.green,
                                 custom_id=(f"FCID{player['color']}_moveQueueContinue_{origin}_{shipType}"
                                            f"_{destination}_{moveCount + 1}_{queue_remaining}{suffix}")))
        had_context = player.pop("reaverFreeMoveContext", None) is not None
        if (reaver_offer and FactionData.has(player, "reaver") and not player.get("passed")
                and not player.get("pulsarMove")
                and 1 <= moveCount <= FactionData.action_apt(player, "move")
                and shipType and game.getShipShortName(shipType) != "int"
                and any(MoveButtons.getMovableShipTypes(game, player, tile, 0, "int")
                        for tile in MoveButtons.getListOfUnpinnedShipTiles(game, player, "int"))):
            player["reaverFreeMoveContext"] = {
                "moveCount": moveCount, "queue_remaining": queue_remaining, "origin": origin,
                "shipType": shipType, "suffix": suffix, "destination_label": destination_label,
                "destination": destination,
            }
            game.update()
            view.add_item(Button(label="Reaver: Move 1 Interceptor (free)", style=discord.ButtonStyle.green,
                                 custom_id=f"FCID{player['color']}_reaverFreeMove_{moveCount}"))
        elif had_context:
            game.update()
        view.add_item(Button(label="Finish Action", style=discord.ButtonStyle.red,
                             custom_id=f"FCID{player['color']}_finishAction"))
        view.add_item(Button(label="Restart Turn", style=discord.ButtonStyle.gray,
                             custom_id=f"FCID{player['color']}_restartTurn"))
        can_move_more = any("_startMove_" in (child.custom_id or "")
                            or "_moveQueueContinue_" in (child.custom_id or "")
                            for child in view.children)
        if can_move_more:
            moves_left = max(0, FactionData.action_apt(player, "move") - moveCount)
            message = (f"{interaction.user.mention} you may move an additional ship"
                       f" if you still have move activations ({moves_left} left),"
                       " or end your action.")
        else:
            message = f"{interaction.user.mention} finish the action or restart the turn."
        await interaction.channel.send(message, view=view)
