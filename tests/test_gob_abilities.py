"""Goblin Confederacy: Goblin Weapons, Fragile, Pest, Halve Science, 6:1 science trade, Buy 1 Get 1 Free."""
import pytest

from Buttons.DiplomaticRelations import DiplomaticRelationsButtons
from Buttons.DiscoveryTile import DiscoveryTileButtons
from Buttons.Research import ResearchButtons
from Buttons.Turn import TurnButtons
from helpers import FactionData
from helpers.CombatHelper import Combat
from helpers.PlayerHelper import PlayerHelper
from tests.fakes import POS, FakeInteraction, buttons, player_stats


def _combat(make_game, ships, attacker, defender, blue="gob"):
    return make_game({
        "advanced_ai": 0, "wa_ai": 0, "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": player_stats(blue, color="blue"), "2": player_stats("eri", color="red")},
        "board": {"101": {"owner": 0, "sector": 101, "disctile": 0, "player_ships": list(ships),
                          "attacker": attacker, "defender": defender, "engagementRound": 2}},
    }, game_id="aeb1")


def _roll(game, run, color, rolls, no_random):
    ships = game.gamestate["board"]["101"]["player_ships"]
    speed = next(s for s, owner_ship, _n in Combat.getCombatantShipsBySpeed(game, color, ships, "101")
                 if owner_ship == "cru")
    no_random(rolls)
    run(Combat.rollDice(game, f"rollDice_101_{color}_{speed}_deleteMsg", FakeInteraction()))
    return game.gamestate["board"]["101"]


def test_goblin_six_does_one_extra_damage(make_game, no_random, run, quiet_combat):
    game = _combat(make_game, ["blue-cru", "red-cru"], "blue", "red")
    tile = _roll(game, run, "blue", [6], no_random)
    assert "red-cru" not in tile["player_ships"]  # 1 + 1 damage beats the cruiser's 1 hull


def test_goblin_blank_hurts_the_goblins(make_game, no_random, run, quiet_combat):
    game = _combat(make_game, ["blue-cru", "red-cru"], "blue", "red")
    tile = _roll(game, run, "blue", [1], no_random)
    assert tile["damage_tracker"] == {"blue-cru": 1}


def test_fragile_adds_damage_against_goblins_only(make_game, no_random, run, quiet_combat):
    game = _combat(make_game, ["blue-cru", "red-cru"], "red", "blue")
    tile = _roll(game, run, "red", [6], no_random)
    assert "blue-cru" not in tile["player_ships"]  # 1 + 1 Fragile
    game = _combat(make_game, ["blue-cru", "red-cru"], "red", "blue", blue="hyd")
    tile = _roll(game, run, "red", [6], no_random)
    assert tile["damage_tracker"] == {"blue-cru": 1}


def test_pest_refuses_minor_alliances(make_game, run):
    game = make_game({"players": {"1": player_stats("gob")}, "minor_species": ["Cruiser Discount"]})
    player = game.gamestate["players"]["1"]
    inter = FakeInteraction()
    run(DiplomaticRelationsButtons.startMinorRelations(game, player, inter))
    assert "Pest" in inter.channel.sent[-1][0] and not buttons(inter.channel)
    run(DiplomaticRelationsButtons.formMinorRelations(game, player, inter, "formMinorRelations_Cruiser Discount",
                                                      PlayerHelper("1", player)))
    assert player["reputation_track"] == ["mixed"] * 4


def test_discovery_science_is_halved_rounding_up():
    gob, hyd = player_stats("gob"), player_stats("hyd")
    assert [FactionData.discovery_science(gob, n) for n in (1, 2, 3, 5)] == [1, 1, 2, 3]
    assert FactionData.discovery_science(hyd, 3) == 3


def test_gain_resource_buttons_halve_only_science(make_game, run):
    game = make_game({"players": {"1": player_stats("gob", science=0, money=0)}})
    player = game.gamestate["players"]["1"]
    inter = FakeInteraction()
    run(ResearchButtons.gain3resource(game, player, PlayerHelper("1", player), inter,
                                      "gain3resource_science_201"))
    run(ResearchButtons.gain5resource(game, player, PlayerHelper("1", player), inter, "gain5resource_science"))
    run(ResearchButtons.gain5resource(game, player, PlayerHelper("1", player), inter, "gain5resource_money"))
    assert (player["science"], player["money"]) == (2 + 3, 5)


def test_science_trades_at_six_to_one(make_game, run):
    game = make_game({"players": {"1": player_stats("gob", science=1, materials=13, money=6)}})
    player = game.gamestate["players"]["1"]
    assert ResearchButtons.getPlayerTotalAvailableScience(player, game) == 1 + 1 + 2
    run(ResearchButtons.payAtRatio(game, player, PlayerHelper("1", player), FakeInteraction(),
                                   "payAtRatio_materials_6"))
    assert player["materials"] == 7
    # a button posted before the ratio rode in the id still trades at the normal value
    run(ResearchButtons.payAtRatio(game, player, PlayerHelper("1", player), FakeInteraction(), "payAtRatio_materials"))
    assert player["materials"] == 4


def test_buy_one_get_one_free_offers_one_cheaper_tech_in_another_tray(make_game, run):
    game = make_game({"players": {"1": player_stats("gob", science=10)},
                      "available_techs": ["orb", "plc", "fus", "nar", "adm"]})
    player = game.gamestate["players"]["1"]
    inter = FakeInteraction()
    tech = {"base_cost": 6, "min_cost": 4, "name": "Orbital", "track": "nano",
            "art_pt": 0, "infdisc": 0, "activ1": 0, "dtile": 0}
    run(ResearchButtons.handle_specific_tech_selection(inter, game, player, PlayerHelper("1", player),
                                                       tech, "nano", "orb"))
    assert player["science"] == 10 - 7  # first cell of the track costs +1
    offered = buttons(inter.channel)
    # military and grid at most 7; nothing for the same (nano) tray, nothing over the cost
    assert set(offered) == {"FCIDblue_getTech_plc_military_free", "FCIDblue_getTech_fus_grid_free",
                            "FCIDblue_deleteMsg"}
    run(ResearchButtons.getTech(game, player, PlayerHelper("1", player), inter, "getTech_fus_grid_free"))
    assert player["grid_tech"] == ["fus"] and player["science"] == 3  # free
    run(ResearchButtons.getTech(game, player, PlayerHelper("1", player), inter, "getTech_plc_military_free"))
    assert player["military_tech"] == []  # the offer is used up


def test_the_free_tech_offer_skips_techs_the_goblins_own(make_game, run):
    game = make_game({"players": {"1": player_stats("gob", science=10, grid_tech=["fus"])},
                      "available_techs": ["plc", "fus", "orb"]})
    player = game.gamestate["players"]["1"]
    inter = FakeInteraction()
    run(ResearchButtons.offerFreeSecondTech(game, player, inter, "nano", 7))
    assert set(buttons(inter.channel)) == {"FCIDblue_getTech_plc_military_free", "FCIDblue_deleteMsg"}


def test_the_free_tech_is_named_in_its_message(make_game, run):
    game = make_game({"players": {"1": player_stats("gob")}, "available_techs": ["plc"]})
    player = game.gamestate["players"]["1"]
    player["freeTechOffer"] = {"tray": "nano", "max_cost": 7}
    inter = FakeInteraction()
    run(ResearchButtons.getTech(game, player, PlayerHelper("1", player), inter, "getTech_plc_military_free"))
    assert "Buy 1 Get 1 Free" in inter.channel.sent[0][0]


def test_the_hit_prompt_shows_fragile_damage_against_goblins(make_game, run):
    game = _combat(make_game, ["blue-cru", "blue-int", "red-cru"], "red", "blue")
    inter = FakeInteraction()
    run(Combat.offerHitPrompt(game, inter, POS, "red", ["blue-cru", "blue-int"], 5, 1))
    assert "You will deal 2 damage." in inter.channel.sent[0][0]


def test_a_goblin_blank_message_names_goblin_weapons(make_game, no_random, run, quiet_combat):
    game = _combat(make_game, ["blue-cru", "red-cru"], "blue", "red")
    inter = FakeInteraction()
    run(Combat.assignHitTo(game, f"assignHitTo_{POS}_blue_blue-cru_1_1", inter, False))
    assert any("Goblin Weapons" in content for content, _ in inter.channel.sent)


@pytest.mark.parametrize("faction, shown", [("gob", False), ("eri", True)])
def test_the_goblins_get_no_minor_species_button(start_game, faction, shown):
    game, _channel = start_game(factions=[faction, "hyd"])
    game.gamestate["minor_species"] = ["Cruiser Discount"]
    view = TurnButtons.getStartTurnButtons(game, game.get_player(1), "red")
    assert ("FCIDblue_startMinorRelations" in [item.custom_id for item in view.children]) == shown


@pytest.mark.parametrize("faction, gained", [("gob", 3), ("hyd", 5)])
def test_a_science_discovery_tile_is_halved_for_the_goblins(make_game, run, faction, gained):
    game = make_game({"players": {"1": player_stats(faction, science=0)}, "player_count": 1,
                      "board": {POS: {"sector": 101, "disctile": 1, "owner": 0, "player_ships": []}}})
    player = game.gamestate["players"]["1"]
    run(DiscoveryTileButtons.usedDiscForAbility(game, PlayerHelper("1", player), FakeInteraction(),
                                                f"usedDiscForAbility_sci_{POS}", player))
    assert player["science"] == gained
