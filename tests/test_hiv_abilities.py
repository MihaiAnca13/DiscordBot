import copy
import json

from helpers import Hive
from helpers.CombatHelper import Combat
from listeners.ButtonListener import ButtonListener
from tests.fakes import FakeChannel, FakeInteraction, buttons, reload


def hive_game(start_game):
    game, channel = start_game(factions=["hiv", "eri"])
    return game, channel


def test_queen_starts_on_the_home_sector_and_counts_as_the_only_one(start_game):
    game, _ = hive_game(start_game)
    state = game.gamestate
    assert state["board"]["201"]["player_ships"].count("blue-sb") == 1
    assert state["players"]["1"]["ship_stock"][3] == 0
    assert Hive.locked_slots(state["players"]["1"]) == [4, 5, 6, 7, 8]


def test_no_starbase_build_button_for_the_hive(start_game, press):
    game, channel = hive_game(start_game)
    press(channel, 1, "FCIDblue_startBuild")
    press(channel, 1, "FCIDblue_buildSelect_201")
    assert "Starbase" not in " ".join(str(v) for v in buttons(channel).values())


def test_hive_mind_and_queen_shield(start_game):
    game, _ = hive_game(start_game)
    game.gamestate["board"]["201"]["player_ships"] = ["blue-int", "blue-cru", "blue-drd", "blue-sb"]
    assert Hive.mind_bonus(game, "201", "blue", "int") == 3  # cruiser, dread, queen are larger
    assert Hive.mind_bonus(game, "201", "blue", "drd") == 1
    assert Hive.mind_bonus(game, "201", "red", "int") == 0
    assert Hive.queen_shield(game, "201", "blue", "sb") == 3
    assert Hive.queen_shield(game, "201", "blue", "cru") == 0


def test_queen_death_draws_three_rep_trophy_and_lock_and_score(start_game):
    game, channel = hive_game(start_game)
    game.gamestate["players"]["1"]["harvestScore"] = 2
    game.destroy_ship("blue-sb", "201", "red")
    state = game.gamestate
    assert state["board"]["201"]["ships_destroyed_by_red"] == ["queen"]
    assert state["queenTrophy"] == "red"
    assert Hive.trophy_vp(state, state["players"]["2"]) == 2
    assert Hive.trophy_vp(state, state["players"]["1"]) == 0
    hive = state["players"]["1"]
    assert hive["harvestScore"] == 1 and hive["hiveLockPending"] == 1
    # a Queen is worth 3 Battle Rep tiles, a Dreadnought also 3, an Interceptor 1
    assert game.getReputationTilesToDraw("201", "red") == 4  # 1 base tile + 3 for the Queen


def test_lock_a_slot_through_the_button(start_game, run, press):
    game, channel = hive_game(start_game)
    game.destroy_ship("blue-sb", "201", "ai")
    game.update()
    run(__import__("Buttons.Hive", fromlist=["HiveButtons"]).HiveButtons.offerLocks(reload(game), channel))
    press(channel, 1, "FCIDblue_hiveLock_3")
    p = reload(game).get_player(1)
    assert p["starbase_parts"][3] == "lck"
    assert not p["hiveLockPending"]
    assert game.gamestate.get("queenTrophy") is None


def test_harvest_scores_unlocks_and_places_any_cube(start_game, press):
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    p = reload(game).get_player(1)
    assert p["harvestScore"] == 1 and p["hiveUnlockPending"] == 1 and p["hiveUpgradeAvailable"]
    assert reload(game).gamestate["board"]["201"]["harvested"] == "blue"
    press(channel, 1, "FCIDblue_hiveUnlockMenu_201")
    press(channel, 1, "FCIDblue_hiveUnlock_6_201")
    assert reload(game).get_player(1)["starbase_parts"][6] == "empty"
    # a science cube on the money square, spending a Harvest-only colony ship
    free = next(cid for cid in buttons(channel) if cid.startswith("FCIDblue_hiveSquare_201_"))
    press(channel, 1, free)
    _, name, index = free.split("_")[2:5]
    press(channel, 1, f"FCIDblue_hivePut_201_{name}_{index}_science")
    state = reload(game)
    assert state.get_player(1)["harvest_colony_ships"] == 1
    assert state.get_player(1)["colony_ships"] == 2
    if name != "science":
        assert state.gamestate["board"]["201"]["harvestTypes"][f"{name}{int(index) + 1}"] == "science"
    # harvested sector cannot be harvested again
    assert "201" not in Hive.harvest_sectors(state, state.get_player(1))


def test_restart_harvest_undoes_the_sector_cubes_unlock_and_score(start_game, press):
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.update()
    before_player = copy.deepcopy(reload(game).get_player(1))
    before_tile = copy.deepcopy(reload(game).gamestate["board"]["201"])

    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    press(channel, 1, "FCIDblue_hiveUnlockMenu_201")
    press(channel, 1, "FCIDblue_hiveUnlock_6_201")
    free = next(cid for cid in buttons(channel) if cid.startswith("FCIDblue_hiveSquare_201_"))
    press(channel, 1, free)
    _, name, index = free.split("_")[2:5]
    inter = press(channel, 1, f"FCIDblue_hivePut_201_{name}_{index}_science")
    assert reload(game).get_player(1)["harvestScore"] == before_player.get("harvestScore", 0) + 1
    assert any(button.custom_id == "FCIDblue_hiveRestartHarvest"
               for button in inter.message.edited["view"].children)

    press(channel, 1, "FCIDblue_hiveRestartHarvest")
    state = reload(game)
    assert state.get_player(1) == before_player
    assert state.gamestate["board"]["201"] == before_tile
    assert "FCIDblue_hiveHarvestSector_201" in buttons(channel)
    assert "restarted their Harvest" in " ".join(str(m) for m in channel.sent)


def test_unlock_menu_can_go_back_or_restart(start_game, press):
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")

    inter = press(channel, 1, "FCIDblue_hiveUnlockMenu_201")
    ids = [button.custom_id for button in inter.message.edited["view"].children]
    assert "FCIDblue_hiveMenu_201" in ids and "FCIDblue_hiveRestartHarvest" in ids

    inter = press(channel, 1, "FCIDblue_hiveMenu_201")
    assert reload(game).get_player(1)["hiveUnlockPending"] == 1
    assert any(button.custom_id == "FCIDblue_hiveUnlockMenu_201"
               for button in inter.message.edited["view"].children)


def test_answering_the_unlock_menu_immediately_is_not_a_duplicate_prompt(start_game, press, run):
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    message = channel.message_with("FCIDblue_hiveUnlockMenu_201")
    press(channel, 1, "FCIDblue_hiveUnlockMenu_201")

    # Discord edits the same message, so the slot answer arrives on the menu's message id.
    inter = FakeInteraction(channel, custom_id="FCIDblue_hiveUnlock_6_201", user_id=1,
                            role_names=["aeb1"], message=message)
    run(ButtonListener(None).resolveButton(inter))
    assert reload(game).get_player(1)["starbase_parts"][6] == "empty"


def test_queen_upgrade_menus_offer_a_harvest_restart(start_game, press):
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    press(channel, 1, "FCIDblue_hiveUpgrade")

    assert "FCIDblue_hiveRestartHarvest" in buttons(channel)
    inter = press(channel, 1, "FCIDblue_upgradeShip_1_starbase_hiveq")
    ids = [button.custom_id for button in inter.message.edited["view"].children]
    assert "FCIDblue_hiveRestartHarvest" in ids

    press(channel, 1, "FCIDblue_hiveRestartHarvest")
    state = reload(game)
    assert state.get_player(1).get("harvestScore", 0) == 0
    assert state.get_player(1).get("hiveUpgradeAvailable") is None
    assert state.gamestate["board"]["201"].get("harvested") is None
    assert "FCIDblue_hiveHarvestSector_201" in buttons(channel)


def test_a_second_harvest_cannot_start_while_one_is_open(start_game, press):
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.gamestate["players"]["1"]["owned_tiles"] = ["201"]
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    press(channel, 1, "hiveHarvest")
    assert "FCIDblue_hiveHarvestSector_201" not in buttons(channel)
    assert reload(game).get_player(1)["harvestScore"] == 1


def test_harvest_score_is_capped_at_five():
    player = {"color": "blue", "harvestScore": 5}
    assert Hive.harvest_vp(player) == 5
    assert Hive.MAX_HARVEST_SCORE == 5


def test_converting_a_ship_into_the_queen(start_game, press):
    """Cost 10 - cruiser 6 = 4 Materials; the client sends the new totals (20 - 4 = 16 here)."""
    game, channel = hive_game(start_game)
    game.destroy_ship("blue-sb", "201", "ai")
    game.gamestate["players"]["1"]["ship_stock"][3] = 1
    game.gamestate["board"]["201"]["player_ships"].append("blue-cru")
    game.gamestate["players"]["1"]["materials"] = 20
    game.update()
    press(channel, 1, "FCIDblue_buildIn_201")
    assert "FCIDblue_hiveConvert_none_0_201" in buttons(channel)
    press(channel, 1, "FCIDblue_hiveConvert_none_0_201")
    press(channel, 1, "FCIDblue_hiveConvertShip_none_0_201_cru")
    assert reload(game).get_player(1)["hiveConvert"] == {"loc": "201", "ship": "cru"}
    press(channel, 1, "FCIDblue_finishSpendForBuild_blue-sb_201_14_%d_%d" % (
        game.get_player(1)["science"], game.get_player(1)["money"]))
    state = reload(game)
    ships = state.gamestate["board"]["201"]["player_ships"]
    assert "blue-sb" in ships and "blue-cru" not in ships
    assert state.get_player(1)["materials"] == 14
    assert state.get_player(1)["buildsThisAction"] >= 2  # the conversion takes the full Build action


def test_symbiotes_teleport_a_smaller_ship_for_free(start_game, press):
    game, channel = hive_game(start_game)
    game.add_tile("301", 0, "102")
    game.gamestate["board"]["201"]["player_ships"] += ["blue-cru", "blue-int"]
    game.update()
    press(channel, 1, "FCIDblue_startMove")
    press(channel, 1, "FCIDblue_moveFrom_201_1")
    press(channel, 1, "FCIDblue_moveThisShip_201_cruiser_1_all")
    destination = next(cid for cid in buttons(channel) if cid.startswith("FCIDblue_moveTo_201_cruiser_"))
    pos = destination.split("_")[4]
    press(channel, 1, destination)
    influence = reload(game).get_player(1)["influence_discs"]
    teleport = next(cid for cid, label in buttons(channel).items() if label == "Teleport a interceptor")
    press(channel, 1, teleport)
    state = reload(game)
    assert "blue-int" in state.gamestate["board"][pos]["player_ships"]
    assert state.get_player(1)["influence_discs"] == influence  # no extra disc
    assert state.get_player(1)["move_action_counters"] == 1  # no extra activation


def test_free_queen_upgrade_swaps_only_open_slots_once(start_game, run, press):
    from Buttons.Upgrade import UpgradeButtons
    game, channel = hive_game(start_game)
    player = game.get_player(1)
    player["hiveUpgradeAvailable"] = True
    game.update()
    inter = FakeInteraction(channel)
    run(UpgradeButtons.startUpgrade(reload(game), reload(game).get_player(1), inter, False, "hiveq", "1"))
    ids = [c.custom_id for _c, kw in channel.sent for c in getattr(kw.get("view"), "children", [])]
    assert any("starbase" in i.lower() or "sb" in i for i in ids)
    assert not any(i.endswith("_Interceptor") or i.endswith("_Cruiser") for i in ids)
    inter = press(channel, 1, "FCIDblue_upgradeShip_1_starbase_hiveq")
    assert "part of your Queen" in inter.message.edited["content"]


def test_setup_gives_the_hive_its_queen_and_colony_pools(start_game):
    game, _ = hive_game(start_game)
    player = game.get_player(1)
    assert (player["name"], player["color"], player["home_planet"]) == ("The Hive", "blue", "239")
    assert (player["materials"], player["science"], player["money"]) == (3, 3, 2)
    assert player["military_tech"] == ["neb"]
    assert (player["colony_ships"], player["harvest_colony_ships"]) == (2, 2)
    assert game.gamestate["board"]["201"]["player_ships"] == ["blue-sb"]
    assert "Harvest" in game.displayPlayerStats(player)


def test_hive_is_drafted_in_pink_in_a_community_game(games_dir, run):
    import random
    from Buttons.Draft import DraftButtons
    from helpers.GamestateHelper import GamestateHelper
    from setup.GameInit import GameInit
    random.seed(0)
    GameInit("T", [[1, "<@1>"], [2, "<@2>"]], "def", True, True, False, False, community_factions=True).create_game()
    game = GamestateHelper(None, "aeb1")
    game.setup_techs_and_outer_rim(2, False, False)
    channel = FakeChannel("aeb1-actions")
    run(DraftButtons.generalSetup(FakeInteraction(channel, role_names=["aeb1"]), game, [1, 2], ["hiv", "eri"]))
    assert reload(game).get_player(1)["color"] == "pink"


def test_done_harvesting_is_refused_while_an_unlock_is_pending(start_game, run):
    from Buttons.Hive import HiveButtons
    game, channel = hive_game(start_game)
    player = game.get_player(1)
    player["hiveUnlockPending"] = 1
    game.update()
    interaction = FakeInteraction(channel)
    run(HiveButtons.finishHarvest(game, player, interaction))
    assert reload(game).get_player(1)["hiveUnlockPending"] == 1


def test_unlock_menu_offers_a_slot_locked_after_a_queen_death(start_game, run, press):
    from Buttons.Hive import HiveButtons
    game, channel = hive_game(start_game)
    game.destroy_ship("blue-sb", "201", "ai")
    game.update()
    run(HiveButtons.offerLocks(reload(game), channel))
    press(channel, 1, "FCIDblue_hiveLock_3")
    game = reload(game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.gamestate["board"]["201"]["player_ships"].append("blue-sb")
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    press(channel, 1, "FCIDblue_hiveUnlockMenu_201")
    press(channel, 1, "FCIDblue_hiveUnlock_3_201")
    assert reload(game).get_player(1)["starbase_parts"][3] == "empty"


def test_all_pass_offers_harvest(start_game, press):
    game, channel = hive_game(start_game)
    press(channel, 1, "FCIDblue_passForRound")
    press(channel, 2, "FCIDred_passForRound")
    assert "hiveHarvest" in buttons(channel)


def test_trophy_is_announced_and_queen_is_named(start_game, run):
    from Buttons.Hive import HiveButtons
    game, channel = hive_game(start_game)
    game.destroy_ship("blue-sb", "201", "red")
    game.update()
    run(HiveButtons.offerLocks(reload(game), channel))
    assert "takes the Hive trophy: +2 VP" in " ".join(str(m) for m in channel.sent)
    assert Hive.ship_label(game.get_player(1), "starbase") == "Queen"
    assert Hive.ship_label(game.get_player(2), "starbase") == "starbase"


def test_bombing_a_harvested_square_names_and_returns_its_real_cube(start_game, run):
    game, _ = hive_game(start_game)
    tile = game.gamestate["board"]["201"]
    tile.update(owner="red", money_pop=[1, 0, 0], harvestTypes={"money1": "science"})
    blue = game.get_player(1)
    label = Combat.getPopulationTargetView(game, "blue", "201", ["money"]).children[0].label
    assert label == "Hit science population"
    run(Combat.killPop(game, "killPop_201_money_0", FakeInteraction(), blue))
    state = reload(game)
    assert state.get_player(2)["graveYard"] == ["science_pop"]
    assert "money1" not in state.gamestate["board"]["201"]["harvestTypes"]


def test_a_standard_faction_still_builds_a_starbase(start_game, press):
    game, channel = start_game(factions=["hyd", "hiv"])
    p = game.gamestate["players"]["1"]
    p["materials"] = 20
    p["ship_stock"][3] = 4
    home = p["owned_tiles"][0]
    game.update()
    press(channel, 1, f"FCIDblue_finishSpendForBuild_blue-sb_{home}_16_%d_%d" % (p["science"], p["money"]))
    state = reload(game)
    assert "blue-sb" in state.gamestate["board"][home]["player_ships"]
    assert state.get_player(1)["materials"] == 16


def test_a_starbase_leaves_the_rest_of_a_standard_build_action(start_game, press):
    from discord.ui import View
    from Buttons.Build import BuildButtons
    game, channel = start_game(factions=["hyd", "hiv"])
    p = game.gamestate["players"]["1"]
    p["materials"], p["military_tech"] = 20, p["military_tech"] + ["stb"]
    p["ship_stock"][3] = 4
    home = p["owned_tiles"][0]
    game.update()
    labels = [b.label for b in BuildButtons.buildBuildButtonsView(
        None, "blue-sb", 3, home, View(), game.get_player(1), game).children]
    assert any(label.startswith("Starbase") for label in labels)  # a second unit is still offered
    press(channel, 1, f"FCIDblue_finishSpendForBuild_blue-sb_{home}_17_%d_%d" % (p["science"], p["money"]))
    assert reload(game).get_player(1)["buildsThisAction"] == 1  # one activation left for another system


def test_a_harvested_sector_is_neither_offered_nor_harvested_again(start_game, press):
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    score = reload(game).get_player(1)["harvestScore"]
    press(channel, 1, "hiveHarvest")
    assert "FCIDblue_hiveHarvestSector_201" not in buttons(channel)
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")  # a stale button from an older message
    assert reload(game).get_player(1)["harvestScore"] == score


def test_restart_harvest_keeps_a_ship_that_left_the_sector(start_game, press):
    """A Harvest restarted after the Queen moved must not put her back in the old sector."""
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.add_tile("301", 0, "102")
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")

    game = reload(game)
    game.gamestate["board"]["201"]["player_ships"].remove("blue-sb")
    game.gamestate["board"]["301"]["player_ships"].append("blue-sb")
    game.update()
    press(channel, 1, "FCIDblue_hiveRestartHarvest")

    state = reload(game)
    assert "blue-sb" not in state.gamestate["board"]["201"]["player_ships"]
    assert state.gamestate["board"]["301"]["player_ships"].count("blue-sb") == 1


def test_upkeep_waits_for_an_open_harvest(start_game, press):
    """The Harvest happens at the end of the round, so upkeep cannot start before it is finished."""
    game, channel = hive_game(start_game)
    game.gamestate["board"]["201"]["owner"] = "blue"
    game.update()
    press(channel, 1, "FCIDblue_hiveHarvestSector_201")
    press(channel, 1, "FCIDblue_passForRound")
    press(channel, 2, "FCIDred_passForRound")

    press(channel, 1, "runUpkeep")
    assert reload(game).gamestate["roundNum"] == 1
    assert "must finish Harvesting" in channel.sent[-1][0]

    press(channel, 1, "FCIDblue_hiveUnlockMenu_201")
    press(channel, 1, "FCIDblue_hiveUnlock_6_201")
    press(channel, 1, "FCIDblue_hiveHarvestDone")
    press(channel, 1, "runUpkeep")
    assert reload(game).gamestate["roundNum"] == 2
