"""Throwaway probes: the Hive's edits to shared state machines must not change other factions."""
from Buttons.Build import BuildButtons
from discord.ui import View
from helpers.CombatHelper import Combat
from tests.fakes import FakeInteraction, buttons, reload


def test_probe_turtugan_harvester_unchanged(start_game, press):
    game, channel = start_game(factions=["tur", "eri"])
    game.add_tile("301", 0, "102")
    press(channel, 1, "FCIDblue_startMove")
    press(channel, 1, "FCIDblue_moveFrom_201_1")
    assert "Starbase (Range: 1)" in buttons(channel).values()
    press(channel, 1, "FCIDblue_moveThisShip_201_starbase_1_all")
    destination = next(cid for cid in buttons(channel) if cid.startswith("FCIDblue_moveTo_201_starbase_"))
    influence = game.get_player(1)["influence_discs"]
    press(channel, 1, destination)
    state = reload(game)
    assert state.get_player(1)["influence_discs"] == influence - 1
    assert "blue-sb" in state.gamestate["board"][destination.split("_")[4]]["player_ships"]
    # a Turtugan Harvester gets no Symbiote teleport offer and is no Queen
    assert not any("Teleport" in str(v) for v in buttons(channel).values())


def test_probe_starbase_build_still_offered_to_others(start_game):
    game, channel = start_game(factions=["eri", "hyd"])
    player = game.get_player(1)
    player["military_tech"].append("stb")
    view = BuildButtons.buildBuildButtonsView(FakeInteraction(channel), "none", 0, "201", View(), player, game)
    assert any(getattr(c, "label", "").startswith("Starbase") for c in view.children)
    assert not any("Queen" in getattr(c, "label", "") for c in view.children)


def test_probe_hit_rolls_with_shields_and_hive_mind(start_game):
    game, _ = start_game(factions=["hiv", "eri"])
    tile = game.gamestate["board"]["201"]
    tile["player_ships"] = ["blue-sb", "blue-int", "blue-int", "red-int"]
    tile["attacker"], tile["defender"] = ["red"], ["blue"]
    game.update()
    # a 6 always hits; a 5 plus 1 computer is stopped by the Queen's 2-point shield (two other Hive ships)
    assert "blue-sb" not in Combat.getOpponentUnitsThatCanBeHit(game, "red", tile["player_ships"], 5, 1, "201", 3)
    assert "blue-sb" in Combat.getOpponentUnitsThatCanBeHit(game, "red", tile["player_ships"], 5, 3, "201", 3)
    tile["player_ships"] = ["blue-sb", "red-int"]  # alone she has no shield
    assert "blue-sb" in Combat.getOpponentUnitsThatCanBeHit(game, "red", tile["player_ships"], 5, 1, "201", 3)
    # a non-Hive roller is unaffected: Eridani interceptor never gets Hive Mind
    from helpers import Hive
    assert Hive.mind_bonus(game, "201", "red", "int") == 0
    assert Hive.queen_shield(game, "201", "red", "sb") == 0


def test_probe_destroy_ship_rep_draws_for_others(start_game):
    game, _ = start_game(factions=["hiv", "eri"])
    tile = game.gamestate["board"]["201"]
    tile["player_ships"] = ["blue-int", "blue-drd", "red-cru"]
    for target, expected in (("blue-int", 2), ("blue-drd", 4), ("red-cru", 3)):
        tile.pop("ships_destroyed_by_red", None)
        tile.pop("ships_destroyed_by_blue", None)
        tile["player_ships"] = [target]
        game.destroy_ship(target, "201", "red" if target.startswith("blue") else "blue")
        assert game.getReputationTilesToDraw("201", "red" if target.startswith("blue") else "blue") == expected
    assert "queenTrophy" not in game.gamestate
    # an Eridani starbase is just a starbase (one tile)
    tile.pop("ships_destroyed_by_blue", None)
    tile["player_ships"] = ["red-sb"]
    game.destroy_ship("red-sb", "201", "blue")
    assert game.getReputationTilesToDraw("201", "blue") == 2


def test_probe_population_removal_with_per_square_cube_types(start_game):
    game, _ = start_game(factions=["hiv", "eri"])
    tile = game.gamestate["board"]["201"]
    tile["money_pop"] = [1]
    tile["harvestTypes"] = {"money1": "science"}
    player = game.get_player(1)
    player["science_pop_cubes"], player["money_pop_cubes"] = 5, 5
    game.remove_pop(["money_pop"], "201", "1", False)
    after = reload(game).get_player(1)
    assert after["science_pop_cubes"] == 6 and after["money_pop_cubes"] == 5
    assert "money1" not in reload(game).gamestate["board"]["201"].get("harvestTypes", {})
    # an ordinary cube still returns to its own track
    tile["money_pop"] = [1]
    game.remove_pop(["money_pop"], "201", "1", False)
    assert reload(game).get_player(1)["money_pop_cubes"] == 6
