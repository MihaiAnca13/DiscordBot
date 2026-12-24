import discord
from discord.ui import View, Button

from helpers import FactionData
from helpers.Dwarves import combat_phase_over, salvagers_sectors
from helpers.GamestateHelper import GamestateHelper


class DwarvesButtons:
    @staticmethod
    async def startSalvagers(game: GamestateHelper, player, interaction: discord.Interaction):
        if not FactionData.has(player, "salvagers_and_miners"):
            await interaction.followup.send("Only the Dwarves can use Salvagers and Miners.", ephemeral=True)
            return
        if not combat_phase_over(game):
            await interaction.followup.send(
                "Salvagers and Miners: wait until the Combat Phase is finished (resolve battles, combat"
                " influence/Steal/Discovery/reputation answers and press Ready for Upkeep when prompted).",
                ephemeral=True)
            return
        sectors = salvagers_sectors(game, player)
        if not sectors:
            await interaction.followup.send(
                "Salvagers and Miners: you have no sector you acquired this turn to build in.", ephemeral=True)
            return
        view = View()
        for tile in sectors:
            view.add_item(Button(label=game.get_tile_label(tile), style=discord.ButtonStyle.blurple,
                                 custom_id=f"FCID{player['color']}_buildIn_{tile}_salvage"))
        view.add_item(Button(label="Done", style=discord.ButtonStyle.red,
                             custom_id=f"FCID{player['color']}_deleteMsg"))
        await interaction.channel.send(
            f"{player['player_name']}, Salvagers and Miners: choose a sector you acquired this turn to use"
            " your bonus Build activation in (it still costs Materials).", view=view)

    @staticmethod
    async def backToSectors(game: GamestateHelper, player, interaction: discord.Interaction):
        if not FactionData.has(player, "salvagers_and_miners"):
            return
        await interaction.message.delete()
        await DwarvesButtons.startSalvagers(game, player, interaction)

    @staticmethod
    async def offerOrbitalPop(game: GamestateHelper, player, interaction: discord.Interaction, tile: str):
        if not FactionData.has(player, "salvagers_and_miners"):
            return
        tile_state = game.gamestate["board"].get(tile, {})
        if f"{player['color']}-orb" not in tile_state.get("player_ships", []):
            return
        if (tile_state.get("orbital_pop") or [0])[0]:
            return
        if player.get("colony_ships", 0) < 1:
            return
        view = View()
        for cube in ("money", "science", "material"):
            if player.get(f"{cube}_pop_cubes", 0) >= 2:
                view.add_item(Button(label=cube.capitalize(), style=discord.ButtonStyle.blurple,
                                     custom_id=f"FCID{player['color']}_salvagersPop_{tile}_{cube}"))
        if not view.children:
            return
        view.add_item(Button(label="Skip", style=discord.ButtonStyle.gray,
                             custom_id=f"FCID{player['color']}_deleteMsg"))
        message = await interaction.channel.send(
            f"{player['player_name']}, Salvagers and Miners: you may populate the Orbital you built in"
            f" {game.get_tile_label(tile)} with one population cube (Materials allowed).", view=view)
        player["salvagersOrbital"] = {"tile": tile, "round": game.gamestate.get("roundNum", 0),
                                      "message": message.id}
        game.update()

    @staticmethod
    async def populateOrbital(game: GamestateHelper, player, interaction: discord.Interaction, buttonID: str):
        parts = buttonID.split("_")
        if len(parts) < 3:
            await interaction.followup.send("That population choice is no longer available.", ephemeral=True)
            return
        tile, cube = parts[1], parts[2]
        tile_state = game.gamestate["board"].get(tile, {})
        offer = player.get("salvagersOrbital")
        if (not FactionData.has(player, "salvagers_and_miners") or cube not in ("money", "science", "material")
                or not offer or offer.get("tile") != tile
                or offer.get("round") != game.gamestate.get("roundNum", 0)
                or (interaction.message is not None and offer.get("message") != interaction.message.id)
                or tile_state.get("owner") != player["color"] or not combat_phase_over(game)
                or f"{player['color']}-orb" not in tile_state.get("player_ships", [])
                or (tile_state.get("orbital_pop") or [0])[0]
                or player.get("colony_ships", 0) < 1 or player.get(f"{cube}_pop_cubes", 0) < 2):
            await interaction.followup.send("That population choice is no longer available.", ephemeral=True)
            return
        if not game.add_pop_specific("orbital", cube, 0, tile, game.get_player_from_color(player["color"]), 1):
            await interaction.followup.send("You do not have an unused colony ship for that Orbital.", ephemeral=True)
            return
        player.pop("salvagersOrbital", None)
        game.update()
        if interaction.message is not None:
            await interaction.message.edit(view=None)
        await interaction.channel.send(
            f"{player['player_name']} populated the Orbital in {game.get_tile_label(tile)} with a {cube} cube.")
