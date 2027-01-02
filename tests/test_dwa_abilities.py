"""Dwarves: Carrier, No Drive, Salvagers and Miners, ship data and 3:2 materials trade."""
import pytest
from discord.ui import View

from Buttons.Build import BuildButtons
from Buttons.DiscoveryTile import DiscoveryTileButtons
from Buttons.Draft import DraftButtons
from Buttons.Dwarves import DwarvesButtons
from Buttons.Influence import InfluenceButtons
from Buttons.Move import MoveButtons
from Buttons.Research import ResearchButtons
from Buttons.Turn import TurnButtons
from Buttons.Upgrade import UpgradeButtons
from helpers import FactionData, Hive
from helpers.CombatHelper import Combat
from helpers.Dwarves import salvagers_sectors
from helpers.PlayerHelper import PlayerHelper
from helpers.ShipHelper import PlayerShip
from tests.fakes import (FACTIONS, FakeChannel, FakeGame, FakeInteraction,
                         buttons, player_helper, player_stats, reload)


def _dwarf(**overrides):
    return player_stats("dwa", color="blue", **overrides)


def _view_ids(interaction):
    view = interaction.message.edited["view"]
    return [child.custom_id for child in view.children]


def _all_offered_ids(channel):
    return [child.custom_id
            for _content, kwargs in channel.sent
            for child in getattr(kwargs.get("view"), "children", [])]


def _move_game(make_game, ships, faction="dwa", game_id="t", **overrides):
    return make_game({
        "player_count": 1,
        "players": {"1": player_stats(faction, color="blue", **overrides)},
        "board": {
            "101": {"owner": 0, "sector": 101, "disctile": 0, "player_ships": list(ships)},
            "102": {"owner": 0, "sector": 102, "disctile": 0, "player_ships": []},
        },
    }, game_id=game_id)


def _move_dread(game, run, channel, move_count=1):
    state = reload(game)
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           f"moveTo_101_dreadnought_102_{move_count}_q0_all",
                           player_helper(state, "blue")))
    return reload(game)


# ---- Carrier ----

def test_carrier_dread_move_offers_carry_buttons_and_moves_the_chosen_number(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int", "blue-int"])
    channel = FakeChannel()
    after_move = _move_dread(game, run, channel)

    offer = buttons(channel)
    assert "FCIDblue_carrierChoose_0" in offer
    assert offer["FCIDblue_carrierChoose_0"] == "No Interceptors"
    assert offer["FCIDblue_carrierChoose_1"] == "Carry 1 Interceptor"
    assert offer["FCIDblue_carrierChoose_2"] == "Carry 2 Interceptors"
    assert not any(cid.endswith("_3") for cid in offer)
    assert after_move.get_player(1)["carrierOffer"]["max"] == 2
    discs = after_move.get_player(1)["influence_discs"]
    counters = after_move.get_player(1)["move_action_counters"]

    state = reload(game)
    run(MoveButtons.carrierChoose(state, state.get_player(1), FakeInteraction(channel),
                                  player_helper(state, "blue"), "carrierChoose_2"))
    state = reload(game)
    assert state.gamestate["board"]["101"]["player_ships"] == []
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 2
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-drd") == 1
    # the choice is part of the same activation: no second disc or counter
    assert state.get_player(1)["influence_discs"] == discs
    assert state.get_player(1)["move_action_counters"] == counters
    assert "carrierOffer" not in state.get_player(1)
    assert "FCIDblue_finishAction" in buttons(channel)


def test_carrier_caps_at_four_and_refuses_a_fifth(make_game, run):
    game = _move_game(make_game, ["blue-drd"] + ["blue-int"] * 6)
    channel = FakeChannel()
    after_move = _move_dread(game, run, channel)

    offer = buttons(channel)
    assert "FCIDblue_carrierChoose_4" in offer
    assert not any(cid.endswith("_5") for cid in offer)
    assert after_move.get_player(1)["carrierOffer"]["max"] == 4

    state = reload(game)
    inter = FakeInteraction(channel)
    run(MoveButtons.carrierChoose(state, state.get_player(1), inter,
                                  player_helper(state, "blue"), "carrierChoose_5"))
    assert inter.followup.sent
    assert "carrierOffer" in reload(game).get_player(1)
    assert reload(game).gamestate["board"]["101"]["player_ships"].count("blue-int") == 6

    state = reload(game)
    run(MoveButtons.carrierChoose(state, state.get_player(1), FakeInteraction(channel),
                                  player_helper(state, "blue"), "carrierChoose_4"))
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 4
    assert state.gamestate["board"]["101"]["player_ships"].count("blue-int") == 2


def test_carrier_no_interceptors_choice_moves_none_and_continues(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int"])
    channel = FakeChannel()
    _move_dread(game, run, channel)
    state = reload(game)
    run(MoveButtons.carrierChoose(state, state.get_player(1), FakeInteraction(channel),
                                  player_helper(state, "blue"), "carrierChoose_0"))
    state = reload(game)
    assert state.gamestate["board"]["101"]["player_ships"] == ["blue-int"]
    assert state.gamestate["board"]["102"]["player_ships"] == ["blue-drd"]
    assert "carrierOffer" not in state.get_player(1)
    assert "FCIDblue_finishAction" in buttons(channel)


def test_carrier_choice_keeps_remaining_move_activations(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int"], move_apt=2)
    channel = FakeChannel()
    _move_dread(game, run, channel)
    state = reload(game)
    run(MoveButtons.carrierChoose(state, state.get_player(1), FakeInteraction(channel),
                                  player_helper(state, "blue"), "carrierChoose_1"))
    continuation = buttons(channel)
    assert "FCIDblue_startMove_2" in continuation
    assert "FCIDblue_finishAction" in continuation
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1


def test_carrier_choice_is_single_use(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int", "blue-int"])
    channel = FakeChannel()
    _move_dread(game, run, channel)

    state = reload(game)
    run(MoveButtons.carrierChoose(state, state.get_player(1), FakeInteraction(channel),
                                  player_helper(state, "blue"), "carrierChoose_1"))
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1

    again = FakeInteraction(channel)
    run(MoveButtons.carrierChoose(state, state.get_player(1), again,
                                  player_helper(state, "blue"), "carrierChoose_1"))
    assert any("no longer available" in str(content) for content, _kwargs in again.followup.sent)
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1
    assert state.gamestate["board"]["101"]["player_ships"].count("blue-int") == 1


def test_carrier_carries_a_no_drive_interceptor(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int"],
                      interceptor_parts=["ioc", "nus", "empty", "empty"])
    channel = FakeChannel()
    _move_dread(game, run, channel)
    assert "FCIDblue_carrierChoose_1" in buttons(channel)

    state = reload(game)
    run(MoveButtons.carrierChoose(state, state.get_player(1), FakeInteraction(channel),
                                  player_helper(state, "blue"), "carrierChoose_1"))
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1
    assert state.gamestate["board"]["101"]["player_ships"] == []


def test_pulsar_dread_move_offers_carrier_for_free(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int"])
    game.get_player(1)["pulsarMove"] = True
    game.update()
    channel = FakeChannel()

    state = reload(game)
    run(MoveButtons.startMove(state, state.get_player(1), FakeInteraction(channel),
                              "startMove_8", False))
    assert "FCIDblue_moveFrom_101_8" in buttons(channel)
    discs = state.get_player(1)["influence_discs"]
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           "moveTo_101_dreadnought_102_8_q0_all", player_helper(state, "blue")))
    assert "FCIDblue_carrierChoose_1" in buttons(channel)
    assert reload(game).get_player(1)["influence_discs"] == discs

    state = reload(game)
    run(MoveButtons.carrierChoose(state, state.get_player(1), FakeInteraction(channel),
                                  player_helper(state, "blue"), "carrierChoose_1"))
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1
    assert state.get_player(1)["influence_discs"] == discs
    assert state.get_player(1)["move_action_counters"] == 0


def test_moving_an_interceptor_alone_does_not_offer_carrier(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int", "blue-int"])
    channel = FakeChannel()
    state = game
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_1_q0_all", player_helper(state, "blue")))
    state = reload(game)
    assert "carrierOffer" not in state.get_player(1)
    assert not any("carrierChoose" in cid for cid in _all_offered_ids(channel))
    assert state.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1
    assert state.get_player(1)["influence_discs"] == 11


@pytest.mark.parametrize("faction, ships", [
    ("dwa", ["blue-drd"]),
    ("hyd", ["blue-drd", "blue-int"]),
])
def test_no_carrier_offer_without_interceptors_or_for_another_faction(make_game, run, faction, ships):
    game = _move_game(make_game, ships, faction=faction)
    channel = FakeChannel()
    state = _move_dread(game, run, channel)
    assert "carrierOffer" not in state.get_player(1)
    assert not any("carrierChoose" in cid for cid in _all_offered_ids(channel))
    assert "FCIDblue_finishAction" in buttons(channel)


# ---- No Drive ----

def test_dwarf_upgrade_removes_printed_nuclear_drive_and_restores_it(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _dwarf()},
                      "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                                        "player_ships": ["blue-int"]}}})
    channel = FakeChannel()

    state = reload(game)
    player = state.get_player(1)
    inter = FakeInteraction(channel)
    run(UpgradeButtons.upgradeShip(state, player, inter, "upgradeShip_2_interceptor_dummy",
                                   player_helper(state, "blue")))
    assert "FCIDblue_selectOldPart_2_interceptor_nud_dummy_2" in _view_ids(inter)

    run(UpgradeButtons.selectOldPart(state, player, inter,
                                     "selectOldPart_2_interceptor_nud_dummy_2",
                                     player_helper(state, "blue")))
    assert "FCIDblue_chooseUpgrade_2_interceptor_nud_empty_2_dummy" in _view_ids(inter)

    result = run(UpgradeButtons.chooseUpgrade(
        state, player, FakeInteraction(channel),
        "chooseUpgrade_2_interceptor_nud_empty_2_dummy", player_helper(state, "blue")))
    assert result is True
    saved = reload(game).get_player(1)
    assert saved["interceptor_parts"] == ["ioc", "nus", "empty", "empty"]
    assert PlayerShip(saved, "interceptor").getRange() == 0
    assert PlayerShip(saved, "interceptor").check_valid_ship()

    # Restore the printed drive through the same Upgrade flow.
    state = reload(game)
    player = state.get_player(1)
    inter = FakeInteraction(channel)
    run(UpgradeButtons.upgradeShip(state, player, inter, "upgradeShip_2_interceptor_dummy",
                                   player_helper(state, "blue")))
    restore_removal = next(cid for cid in _view_ids(inter) if "selectOldPart_2_interceptor_empty_dummy_2" in cid)
    run(UpgradeButtons.selectOldPart(state, player, inter, restore_removal.removeprefix("FCIDblue_"),
                                     player_helper(state, "blue")))
    assert "Selecting 'Empty' or Nuclear Drive restores this Interceptor's printed Drive for free." \
        in inter.message.edited["content"]
    restore_button = next(cid for cid in _view_ids(inter)
                          if "chooseUpgrade" in cid and "_nud_" in cid)
    result = run(UpgradeButtons.chooseUpgrade(
        state, player, FakeInteraction(channel), restore_button.removeprefix("FCIDblue_"),
        player_helper(state, "blue")))
    assert result is True
    restored = reload(game).get_player(1)
    assert restored["interceptor_parts"] == ["ioc", "nus", "nud", "empty"]
    assert PlayerShip(restored, "interceptor").getRange() == 1


def test_range_zero_interceptor_is_valid_only_for_dwarves_with_no_drive():
    parts = ["ioc", "nus", "empty", "empty"]
    dwarf = PlayerShip(_dwarf(interceptor_parts=parts), "interceptor")
    hyd = PlayerShip(player_stats("hyd", interceptor_parts=parts), "interceptor")
    assert dwarf.getRange() == 0 and dwarf.check_valid_ship()
    assert hyd.getRange() == 0 and not hyd.check_valid_ship()


def test_non_dwarf_cannot_remove_printed_drive(make_game, run):
    game = make_game({"player_count": 1,
                      "players": {"1": player_stats("hyd", color="blue")},
                      "board": {}})
    player = game.get_player(1)
    player["old_interceptor_parts"] = list(player["interceptor_parts"])
    game.update()
    inter = FakeInteraction()
    result = run(UpgradeButtons.chooseUpgrade(
        game, player, inter, "chooseUpgrade_2_interceptor_nud_empty_2_dummy",
        player_helper(game, "blue")))
    assert result is False
    assert reload(game).get_player(1)["interceptor_parts"][2] == "nud"
    assert any("printed blueprint" in str(content) for content, _kwargs in inter.followup.sent)


def test_no_drive_interceptor_is_not_offered_for_a_solo_move(make_game, run):
    game = make_game({"player_count": 1,
                      "players": {"1": _dwarf(interceptor_parts=["ioc", "nus", "empty", "empty"])},
                      "board": {"101": {"owner": 0, "sector": 101, "disctile": 0,
                                        "player_ships": ["blue-int"]},
                                "102": {"owner": 0, "sector": 102, "disctile": 0, "player_ships": []}}})
    player = game.get_player(1)
    assert MoveButtons.getMovableShipTypes(game, player, "101", "1", "all") == []
    channel = FakeChannel()
    run(MoveButtons.startMove(game, player, FakeInteraction(channel), "startMove", True))
    run(MoveButtons.moveFrom(game, player, FakeInteraction(channel), "moveFrom_101_1"))
    assert not any("moveThisShip" in cid for cid in _all_offered_ids(channel))
    assert any("No Drive" in str(content) for content, _ in channel.sent if content)

    normal = _move_game(make_game, ["blue-int"])
    assert MoveButtons.getMovableShipTypes(normal, normal.get_player(1), "101", "1", "all") == ["interceptor"]


def test_no_drive_interceptor_cannot_solo_move_via_stale_move_to(make_game, run):
    game = _move_game(make_game, ["blue-int"], interceptor_parts=["ioc", "nus", "empty", "empty"])
    channel = FakeChannel()
    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_1_q0_all", player_helper(game, "blue")))
    state = reload(game)
    assert "blue-int" in state.gamestate["board"]["101"]["player_ships"]
    assert "blue-int" not in state.gamestate["board"]["102"]["player_ships"]
    assert state.get_player(1)["influence_discs"] == 12


def test_no_drive_interceptor_filters_pink_dice_but_normal_one_keeps_them():
    no_drive = PlayerShip(_dwarf(interceptor_parts=["rican", "ioc", "nus", "empty"]), "interceptor")
    normal = PlayerShip(_dwarf(interceptor_parts=["rican", "ioc", "nus", "nud"]), "interceptor")
    assert no_drive.getRange() == 0
    assert no_drive.dice == ["yellow"]
    assert "pink" not in no_drive.dice
    assert normal.dice == ["pink", "yellow"]


def _combat_game(make_game, ships, blue_parts=None, blue_extra=None):
    blue = _dwarf(**({"interceptor_parts": blue_parts} if blue_parts else {}),
                  **(blue_extra or {}))
    return make_game({
        "advanced_ai": 0, "wa_ai": 0, "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": blue, "2": player_stats("eri", color="red")},
        "board": {"101": {"owner": 0, "sector": 101, "disctile": 0,
                          "player_ships": list(ships),
                          "attacker": "blue", "defender": "red", "combatants": ["blue", "red"]}},
    }, game_id="aeb1")


def test_no_drive_interceptor_cannot_retreat_at_its_speed_without_a_dreadnought(make_game):
    game = _combat_game(make_game, ["blue-int", "red-cru"], ["ioc", "nus", "empty", "empty"])
    assert Combat.can_retreat_at_speed(game, "101", "blue", 1) is False
    with_dread = _combat_game(make_game, ["blue-int", "blue-drd", "red-cru"],
                              ["ioc", "nus", "empty", "empty"])
    assert Combat.can_retreat_at_speed(with_dread, "101", "blue", 1) is True
    normal = _combat_game(make_game, ["blue-int", "red-cru"])
    assert Combat.can_retreat_at_speed(normal, "101", "blue", 2) is True


def test_start_to_retreat_units_refuses_no_drive_interceptors_without_a_carrier(make_game, run):
    game = _combat_game(make_game, ["blue-int", "red-cru"], ["ioc", "nus", "empty", "empty"])
    game.gamestate["board"]["101"].update(currentSpeed=1, currentRoller="blue")
    channel = FakeChannel("aeb1-actions")
    run(Combat.startToRetreatUnits(game, "startToRetreatUnits_101_blue_1", FakeInteraction(channel)))
    assert any("No Drive" in str(content) for content, _kwargs in channel.sent)
    state = reload(game)
    assert "blue-int" in state.gamestate["board"]["101"]["player_ships"]
    assert state.gamestate["board"]["101"].get("unitsToRetreat", []) == []

    with_dread = _combat_game(make_game, ["blue-int", "blue-drd", "red-cru"],
                              ["ioc", "nus", "empty", "empty"])
    with_dread.gamestate["board"]["101"].update(currentSpeed=1, currentRoller="blue")
    channel = FakeChannel("aeb1-actions")
    run(Combat.startToRetreatUnits(with_dread, "startToRetreatUnits_101_blue_1",
                                   FakeInteraction(channel)))
    assert [1, "blue"] in reload(with_dread).gamestate["board"]["101"]["unitsToRetreat"]


def test_complete_retreat_keeps_no_drive_interceptors_without_a_carrier(make_game, run, quiet_combat):
    game = _combat_game(make_game, ["blue-int", "red-cru"], ["ioc", "nus", "empty", "empty"])
    game.gamestate["board"]["102"] = {"owner": "blue", "sector": 102, "player_ships": []}
    game.update()
    run(Combat.completeRetreat(game, FakeInteraction(), "101", "blue", 1, "102"))
    state = reload(game)
    assert "blue-int" in state.gamestate["board"]["101"]["player_ships"]
    assert "blue-int" not in state.gamestate["board"]["102"]["player_ships"]

    with_dread = _combat_game(make_game, ["blue-int", "blue-drd", "red-cru"],
                              ["ioc", "nus", "empty", "empty"])
    with_dread.gamestate["board"]["102"] = {"owner": "blue", "sector": 102, "player_ships": []}
    with_dread.update()
    run(Combat.completeRetreat(with_dread, FakeInteraction(), "101", "blue", 1, "102"))
    state = reload(with_dread)
    assert "blue-int" in state.gamestate["board"]["102"]["player_ships"]
    assert "blue-int" not in state.gamestate["board"]["101"]["player_ships"]
    assert "blue-drd" in state.gamestate["board"]["101"]["player_ships"]


# ---- Salvagers and Miners ----

def test_influence_offer_from_explore_or_combat_records_salvagers_acquisition(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _dwarf()},
                      "board": {
                          "101": {"owner": 0, "sector": 101, "disctile": 0, "player_ships": []},
                          "102": {"owner": 0, "sector": 102, "disctile": 0, "player_ships": []},
                      }})
    channel = FakeChannel()
    run(InfluenceButtons.offerInfluenceDisc(game, channel, "101", ["blue"], "Explore offer",
                                           source="explore"))
    run(InfluenceButtons.offerInfluenceDisc(game, channel, "102", ["blue"], "Combat offer",
                                           source="combat"))
    run(InfluenceButtons.addInfluenceFinish(game, game.get_player(1), FakeInteraction(channel),
                                            "addInfluenceFinish_101"))
    run(InfluenceButtons.addInfluenceFinish(game, game.get_player(1), FakeInteraction(channel),
                                            "addInfluenceFinish_102"))
    state = reload(game)
    assert state.get_player(1)["salvagersSectors"] == ["101", "102"]
    assert state.gamestate["board"]["101"]["owner"] == "blue"
    assert state.gamestate["board"]["102"]["owner"] == "blue"


def test_influence_action_does_not_record_salvagers_acquisition(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _dwarf()},
                      "board": {
                          "101": {"owner": 0, "sector": 101, "disctile": 0, "player_ships": []},
                          "102": {"owner": 0, "sector": 102, "disctile": 0, "player_ships": []},
                      }})
    channel = FakeChannel()
    player = game.get_player(1)
    run(InfluenceButtons.offerInfluenceDisc(game, channel, "102", ["blue"], "No source"))
    run(InfluenceButtons.addInfluenceFinish(game, player, FakeInteraction(channel),
                                            "addInfluenceFinish_101"))
    run(InfluenceButtons.addInfluenceFinish(game, player, FakeInteraction(channel),
                                            "addInfluenceFinish_102"))
    state = reload(game)
    assert state.gamestate["board"]["101"]["owner"] == "blue"
    assert state.gamestate["board"]["102"]["owner"] == "blue"
    assert "salvagersSectors" not in state.get_player(1) or state.get_player(1)["salvagersSectors"] == []


def test_end_of_round_buttons_include_dwarves_only_when_a_dwarf_is_present(make_game):
    dwarf_game = make_game({"player_count": 2,
                            "players": {"1": _dwarf(), "2": player_stats("eri", color="red")}})
    ids = [child.custom_id for child in TurnButtons.endOfRoundButtons(dwarf_game).children]
    assert "dwarvesSalvagers" in ids

    other_game = make_game({"player_count": 2,
                            "players": {"1": player_stats("hyd", color="blue"),
                                        "2": player_stats("eri", color="red")}})
    ids = [child.custom_id for child in TurnButtons.endOfRoundButtons(other_game).children]
    assert "dwarvesSalvagers" not in ids


def test_salvagers_build_offers_only_acquired_owned_sectors(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(owned_tiles=["101", "104"], salvagersSectors=["101", "102", "103"])},
        "board": {
            "101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []},
            "102": {"owner": "red", "sector": 102, "disctile": 0, "player_ships": []},
            "103": {"owner": 0, "sector": 103, "disctile": 0, "player_ships": []},
            "104": {"owner": "blue", "sector": 104, "disctile": 0, "player_ships": []},
        },
    })
    channel = FakeChannel()
    run(DwarvesButtons.startSalvagers(game, game.get_player(1), FakeInteraction(channel)))
    offered = [cid for cid in _all_offered_ids(channel) if "_buildIn_" in cid]
    assert offered == ["FCIDblue_buildIn_101_salvage"]


def _salvage_build_via_flow(game, run, channel, ship="Interceptor"):
    state = reload(game)
    player = state.get_player(1)
    run(DwarvesButtons.startSalvagers(state, player, FakeInteraction(channel)))
    run(BuildButtons.buildIn(state, player, FakeInteraction(channel), "buildIn_101_salvage"))
    build_inter = FakeInteraction(channel)
    run(BuildButtons.buildShip(state, player, build_inter,
                               f"buildShip_none_0_101_{ship}_salvage"))
    finish_build = next(cid for cid in _view_ids(build_inter) if "finishBuild" in cid)
    run(BuildButtons.finishBuild(state, player, FakeInteraction(channel),
                                 finish_build.removeprefix("FCIDblue_")))
    spend_id = next(cid for cid in buttons(channel) if "spendMaterial" in cid)
    spend_inter = FakeInteraction(channel)
    run(BuildButtons.spendMaterial(state, player, spend_inter,
                                   spend_id.removeprefix("FCIDblue_")))
    finish_spend = next(cid for cid in _view_ids(spend_inter) if "finishSpendForBuild" in cid)
    state = reload(game)
    run(BuildButtons.finishSpendForBuild(state, state.get_player(1), FakeInteraction(channel),
                                         finish_spend.removeprefix("FCIDblue_"),
                                         player_helper(state, "blue")))
    return reload(game)


def test_salvagers_build_costs_materials_uses_no_action_disc_and_clears_sectors(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(materials=10, influence_discs=12, owned_tiles=["101"],
                                salvagersSectors=["101"], actionFinished=True)},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []}},
    })
    channel = FakeChannel()
    state = _salvage_build_via_flow(game, run, channel, "Interceptor")
    player = state.get_player(1)
    assert state.gamestate["board"]["101"]["player_ships"] == ["blue-int"]
    assert player["materials"] == 6
    assert player["influence_discs"] == 12
    assert player["build_action_counters"] == 0
    assert player["salvagersSectors"] == []


def test_salvagers_build_allows_only_one_unit(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(materials=20, owned_tiles=["101"], salvagersSectors=["101"])},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []}},
    })
    player = game.get_player(1)
    assert BuildButtons.buildLimit(player, "_salvage") == 1
    inter = FakeInteraction()
    run(BuildButtons.finishSpendForBuild(
        game, player, inter, "finishSpendForBuild_blue-int;blue-int_101_12_0_0_salvage",
        player_helper(game, "blue")))
    assert any("cannot build any more units" in str(content) for content, _kwargs in inter.channel.sent)
    assert reload(game).gamestate["board"]["101"]["player_ships"] == []


def test_salvagers_orbital_offers_material_population_and_spends_colony_ship(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(materials=10, colony_ships=3, material_pop_cubes=11,
                                money_pop_cubes=11, science_pop_cubes=12,
                                owned_tiles=["101"], salvagersSectors=["101"])},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []}},
    })
    channel = FakeChannel()
    state = _salvage_build_via_flow(game, run, channel, "Orbital")
    assert "blue-orb" in state.gamestate["board"]["101"]["player_ships"]
    offered = buttons(channel)
    assert offered["FCIDblue_salvagersPop_101_money"] == "Money"
    assert offered["FCIDblue_salvagersPop_101_science"] == "Science"
    assert offered["FCIDblue_salvagersPop_101_material"] == "Material"

    state = reload(game)
    pop_message = channel.message_with("FCIDblue_salvagersPop_101_material")
    assert state.get_player(1)["salvagersOrbital"]["message"] == pop_message.id
    run(DwarvesButtons.populateOrbital(state, state.get_player(1), FakeInteraction(channel, message=pop_message),
                                       "salvagersPop_101_material"))
    state = reload(game)
    assert state.gamestate["board"]["101"]["orbital_pop"] == [1]
    assert state.get_player(1)["colony_ships"] == 2
    assert state.get_player(1)["material_pop_cubes"] == 10
    assert any("material cube" in str(content) for content, _kwargs in channel.sent)


def test_salvagers_build_refuses_stale_and_unacquired_sectors(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(materials=10, owned_tiles=["101", "102"], salvagersSectors=["101"])},
        "board": {
            "101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []},
            "102": {"owner": "blue", "sector": 102, "disctile": 0, "player_ships": []},
        },
    })
    inter = FakeInteraction()
    run(BuildButtons.finishSpendForBuild(
        game, game.get_player(1), inter, "finishSpendForBuild_blue-int_102_6_0_0_salvage",
        player_helper(game, "blue")))
    assert any("can no longer use Salvagers" in str(content) for content, _kwargs in inter.channel.sent)
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"] == []
    assert state.get_player(1)["materials"] == 10

    # After a salvage build the acquired-sector list is cleared, so a second press is stale.
    state.get_player(1)["salvagersSectors"] = ["101"]
    state.update()
    channel = FakeChannel()
    _salvage_build_via_flow(game, run, channel, "Interceptor")
    stale = FakeInteraction()
    state = reload(game)
    state.get_player(1).pop("buildSpendOpen", None)  # isolate the cleared-sector gate
    state.update()
    run(BuildButtons.finishSpendForBuild(
        state, state.get_player(1), stale, "finishSpendForBuild_blue-int_101_6_0_0_salvage",
        player_helper(state, "blue")))
    assert any("can no longer use Salvagers" in str(content) for content, _kwargs in stale.channel.sent)
    assert reload(game).gamestate["board"]["101"]["player_ships"].count("blue-int") == 1


def test_non_dwarf_cannot_use_salvagers_or_populate_an_orbital(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": player_stats("hyd", color="blue", owned_tiles=["101"], materials=10)},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                          "player_ships": ["blue-orb"]}},
    })
    players = game.gamestate["players"]
    inter = FakeInteraction()
    run(DwarvesButtons.startSalvagers(game, game.get_player(1), inter))
    assert any("Only the Dwarves" in str(content) for content, _kwargs in inter.followup.sent)
    assert not inter.channel.sent

    inter = FakeInteraction()
    run(DwarvesButtons.populateOrbital(game, game.get_player(1), inter,
                                       "salvagersPop_101_material"))
    assert any("no longer available" in str(content) for content, _kwargs in inter.followup.sent)
    assert "orbital_pop" not in reload(game).gamestate["board"]["101"]
    assert reload(game).get_player(1)["colony_ships"] == players["1"]["colony_ships"]

    inter = FakeInteraction()
    run(BuildButtons.finishSpendForBuild(
        game, game.get_player(1), inter, "finishSpendForBuild_blue-int_101_6_0_0_salvage",
        player_helper(game, "blue")))
    assert any("can no longer use Salvagers" in str(content) for content, _kwargs in inter.channel.sent)
    assert reload(game).gamestate["board"]["101"]["player_ships"] == ["blue-orb"]


# ---- Destroyed orbital cubes ----

def test_dwarf_graveyard_orbital_cube_can_return_to_material(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(graveYard=["orbital_pop"], material_pop_cubes=11,
                                money_pop_cubes=11, science_pop_cubes=12)},
        "tech_deck": [], "available_techs": [], "board": {},
    })
    channel = FakeChannel()
    run(game.upkeep(FakeInteraction(channel)))
    prompt_ids = [cid for cid in _all_offered_ids(channel) if "addCubeToTrack" in cid]
    assert {"FCIDblue_addCubeToTrack_money", "FCIDblue_addCubeToTrack_science",
            "FCIDblue_addCubeToTrack_material"} <= set(prompt_ids)

    state = reload(game)
    run(InfluenceButtons.addCubeToTrack(state, state.get_player(1), FakeInteraction(channel),
                                        "addCubeToTrack_material"))
    state = reload(game)
    assert state.get_player(1)["material_pop_cubes"] == 12
    assert state.get_player(1)["graveYard"] == []


def test_orbital_withdrawal_prompt_does_not_offer_material_for_dwarves(make_game, run):
    def prompt_for(faction):
        game = make_game({
            "player_count": 1,
            "players": {"1": player_stats(faction, color="blue", owned_tiles=["101", "999"])},
            "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                              "player_ships": ["blue-orb"], "orbital_pop": [1]}},
        })
        channel = FakeChannel()
        run(InfluenceButtons.removeInfluenceFinish(game, FakeInteraction(channel),
                                                   "removeInfluenceFinish_101_normal", False,
                                                   game.get_player(1)))
        return {cid for cid in _all_offered_ids(channel) if "addCubeToTrack" in cid}

    assert prompt_for("dwa") == {"FCIDblue_addCubeToTrack_money", "FCIDblue_addCubeToTrack_science"}
    assert prompt_for("hyd") == {"FCIDblue_addCubeToTrack_money", "FCIDblue_addCubeToTrack_science"}
    assert FactionData.orbital_return_types(player_stats("hyd")) == ["money", "science"]


# ---- Ship data ----

def test_dwarves_faction_data_matches_the_sheet():
    dwa = FACTIONS["dwa"]
    assert dwa["name"] == "Dwarves"
    assert dwa["artwork"] == "dwarves"
    assert dwa["setup_color"] == "brown"
    assert dwa["community"] is True
    assert dwa["abilities"] == ["carrier", "no_drive", "salvagers_and_miners"]
    assert (dwa["materials"], dwa["science"], dwa["money"]) == (3, 3, 3)
    assert (dwa["colony_ships"], dwa["base_colony_ships"]) == (3, 3)
    assert dwa["home_planet"] == "275"
    assert [dwa[key] for key in ("explore_apt", "research_apt", "upgrade_apt",
                                 "build_apt", "move_apt", "influence_apt")] == [1, 1, 2, 2, 1, 2]
    assert dwa["trade_value"] == 3 and dwa["materials_trade_ratio"] == 2
    assert dwa["influence_discs"] == 12
    assert dwa["reputation_track"] == ["amb", "mixed", "mixed", "mixed"]
    assert (dwa["money_pop_cubes"], dwa["material_pop_cubes"], dwa["science_pop_cubes"]) == (11, 11, 12)
    assert (dwa["military_tech"], dwa["grid_tech"], dwa["nano_tech"]) == ([], [], ["orb"])
    assert [dwa[key] for key in ("cost_orbital", "cost_monolith", "cost_interceptor",
                                 "cost_cruiser", "cost_dread", "cost_starbase")] == [4, 10, 4, 6, 9, 4]
    assert dwa["ship_stock"] == [7, 0, 2, 4]
    assert "cruiser_parts" not in dwa
    assert dwa["interceptor_parts"] == ["ioc", "nus", "nud", "empty"]
    assert dwa["dread_parts"] == ["elc", "ioc", "ioc", "empty", "nus", "hul", "hul", "nud"]
    assert dwa["starbase_parts"] == ["elc", "ioc", "hul", "empty", "hul"]
    assert [dwa[key] for key in ("base_interceptor_speed", "base_cruiser_speed",
                                 "base_dread_speed", "base_starbase_speed")] == [1, 0, -1, 3]
    assert [dwa[key] for key in ("base_interceptor_hull", "base_cruiser_hull",
                                 "base_dread_hull", "base_starbase_hull")] == [1, 1, 1, 1]


@pytest.mark.parametrize("ship,expected", [
    ("interceptor", (1, 1, 1, 0, 2, 4)),
    ("dread", (3, 0, 1, 1, 0, 9)),
    ("starbase", (3, 2, 0, 1, 3, 4)),
])
def test_dwarves_player_ship_stats(ship, expected):
    model = PlayerShip(_dwarf(), ship)
    assert (model.hull, model.energy, model.range, model.computer, model.speed, model.cost) == expected


def test_dwarves_build_menu_has_no_cruiser_blueprint(make_game):
    game = make_game({"players": {"1": _dwarf(materials=30)},
                      "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                                        "player_ships": []}}})
    view = BuildButtons.buildBuildButtonsView(FakeInteraction(), "none", 0, "101", View(),
                                              game.get_player(1), game)
    labels = [child.label.split(" ")[0] for child in view.children
              if (child.custom_id or "").split("_")[1:2] == ["buildShip"]]
    assert "Cruiser" not in labels
    assert "Interceptor" in labels and "Dreadnought" in labels


def test_dwarves_setup_loads_home_sector_and_starting_state(start_game):
    game, _channel = start_game(factions=["dwa", "eri"])
    state = reload(game)
    player = state.get_player(1)
    assert player["name"].startswith("Dwarves")
    assert player["home_planet"] == "275"
    assert player["nano_tech"] == ["orb"]
    assert (player["money_pop_cubes"], player["material_pop_cubes"], player["science_pop_cubes"]) == (11, 11, 12)
    assert len(player["reputation_track"]) == 4
    tile = state.gamestate["board"]["201"]
    assert tile["sector"] == "275"
    assert tile["name"] == "The Rock"
    assert tile["money_pop"] == [1] and tile["material_pop"] == [1]
    assert sum(len(tile[f"{kind}_pop"])
               for kind in ("money", "moneyadv", "science", "scienceadv",
                            "material", "materialadv", "neutral", "neutraladv")) == 4
    assert tile["scienceadv_pop"] == [0] and tile["materialadv_pop"] == [0]
    assert tile["player_ships"] == ["blue-int"]


def test_dwarves_are_available_in_a_community_draft():
    game = FakeGame(True, False)
    offered = [key for _name, key in DraftButtons.getOfferedFactions(game)]
    assert "dwa" in offered
    assert DraftButtons.getColor("dwa") == "brown"
    standard = FakeGame(False, False)
    assert "dwa" not in [key for _name, key in DraftButtons.getOfferedFactions(standard)]


# ---- Trade ratio ----

def test_dwarves_available_science_counts_materials_at_three_for_two(make_game):
    game = make_game({"players": {"1": _dwarf(science=1, materials=5, money=0)}})
    # 5 materials -> 1 trade of 3, returning 2 Science
    assert ResearchButtons.getPlayerTotalAvailableScience(game.get_player(1), game) == 1 + 2
    assert FactionData.trade_ratio_text(game.get_player(1)) == "3:1, materials 3:2"
    assert FactionData.trade_ratio(game.get_player(1), "materials") == 2
    assert FactionData.trade_ratio(game.get_player(1), "money") == 1


@pytest.mark.parametrize("owed, expected_owed, expected_science", [
    (3, 1, 0),  # 2 Science from the trade pays part of the research
    (1, 0, 1),  # the surplus Science is kept in storage
])
def test_paying_research_with_three_materials_gives_two_science(make_game, run,
                                                               owed, expected_owed, expected_science):
    game = make_game({"players": {"1": _dwarf(materials=3, science=0, researchOwed=owed)}})
    player = game.get_player(1)
    channel = FakeChannel()
    run(ResearchButtons.payAtRatio(game, player, PlayerHelper("1", player), FakeInteraction(channel),
                                   "payAtRatio_materials_3_research"))
    state = reload(game)
    assert state.get_player(1)["materials"] == 0
    assert state.get_player(1)["researchOwed"] == expected_owed
    assert state.get_player(1)["science"] == expected_science


def test_trade_at_ratio_materials_to_money_gains_two(make_game, run):
    game = make_game({"players": {"1": _dwarf(materials=3, money=0)}})
    player = game.get_player(1)
    channel = FakeChannel()
    run(TurnButtons.tradeAtRatio(game, player, PlayerHelper("1", player), FakeInteraction(channel),
                                 "tradeAtRatio_materials_money"))
    state = reload(game)
    assert state.get_player(1)["materials"] == 0
    assert state.get_player(1)["money"] == 2


@pytest.mark.parametrize("faction, expected", [
    ("dwa", ["Science (3:1)", "Money (3:1)"]),
    ("rho", ["Science (3:1)", "Money (3:2)"]),
])
def test_build_conversion_buttons_show_each_resources_trade_ratio(make_game, faction, expected):
    game = make_game({"players": {"1": player_stats(faction, color="blue", materials=0,
                                                    science=3, money=3)}})
    view = BuildButtons.buildBuildSpendButtonsView(
        game, FakeInteraction(), game.get_player(1), "none", "5", "101", View(),
        "0", "3", "3", "0")
    labels = [child.label for child in view.children
              if "convertResource" in (child.custom_id or "")]
    assert labels == expected


def test_carrier_multi_sector_route_picks_up_and_drops_off_interceptors(make_game, run, press):
    player = _dwarf(dread_parts=["elc", "ioc", "ioc", "empty", "nus", "hul", "hul", "nod"])
    game = make_game({
        "player_count": 1, "players": {"1": player},
        "board": {
            "101": {"owner": 0, "sector": 101, "disctile": 0, "player_ships": ["blue-drd", "blue-int"],
                    "adjacent": ["102"]},
            "102": {"owner": 0, "sector": 102, "disctile": 0, "player_ships": ["blue-int"],
                    "adjacent": ["101", "103"]},
            "103": {"owner": 0, "sector": 103, "disctile": 0, "player_ships": [], "adjacent": ["102"]},
        },
    }, game_id="aeb1")
    channel = FakeChannel()
    start_discs = game.get_player(1)["influence_discs"]
    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_dreadnought_103_1_q0_all", player_helper(game, "blue")))
    state = reload(game)
    assert state.gamestate["board"]["103"]["player_ships"] == ["blue-drd"]
    menu = buttons(channel)
    assert "FCIDblue_carrierMove_101_102" in menu
    assert "FCIDblue_carrierMove_101_103" in menu
    assert "FCIDblue_carrierMove_102_103" in menu
    assert "FCIDblue_carrierDone" in menu
    offer = state.get_player(1)["carrierOffer"]
    assert offer["path"] == ["101", "102", "103"] and offer["max"] == 2

    press(channel, 1, "FCIDblue_carrierMove_102_103")
    assert reload(game).gamestate["board"]["103"]["player_ships"].count("blue-int") == 1
    press(channel, 1, "FCIDblue_carrierMove_101_102")
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"] == ["blue-int"]
    assert state.gamestate["board"]["103"]["player_ships"] == ["blue-drd", "blue-int"]
    assert state.get_player(1)["influence_discs"] == start_discs - 1
    menu = buttons(channel)
    assert "FCIDblue_finishAction" in menu
    assert "carrierOffer" not in state.get_player(1)


def test_carrier_stops_the_dread_before_an_opponent_sector(make_game):
    parts = ["elc", "ioc", "ioc", "empty", "nus", "hul", "hul", "nod"]
    board = {
        "101": {"owner": 0, "sector": 101, "disctile": 0, "player_ships": ["blue-drd"],
                "adjacent": ["102"]},
        "102": {"owner": 0, "sector": 102, "disctile": 0, "player_ships": ["blue-cru", "red-int"],
                "adjacent": ["101", "103"]},
        "103": {"owner": 0, "sector": 103, "disctile": 0, "player_ships": [], "adjacent": ["102"]},
    }
    dwarf_game = make_game({"players": {"1": player_stats("dwa", color="blue", dread_parts=parts)},
                            "board": board})
    assert MoveButtons.getShipDestinations(dwarf_game, dwarf_game.get_player(1), "101", "dreadnought") == {"102"}
    hyd_game = make_game({"players": {"1": player_stats("hyd", color="blue", dread_parts=parts)},
                          "board": board})
    assert MoveButtons.getShipDestinations(hyd_game, hyd_game.get_player(1), "101", "dreadnought") == {"102", "103"}


def test_salvagers_waits_for_everyone_to_pass(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(owned_tiles=["101"], salvagersSectors=["101"], passed=False)},
        "board": {
            "201": {"owner": "blue", "sector": "275", "disctile": 0, "player_ships": ["blue-int"]},
            "101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []},
        },
    })
    channel = FakeChannel()
    run_inter = FakeInteraction(channel)
    run(DwarvesButtons.startSalvagers(game, game.get_player(1), run_inter))
    assert any("requires everyone to have passed" in str(content) for content, _ in run_inter.followup.sent)
    assert not any("_buildIn_" in cid for cid in _all_offered_ids(channel))

    state = reload(game)
    state.get_player(1)["passed"] = True
    state.update()
    run(DwarvesButtons.startSalvagers(reload(game), reload(game).get_player(1), FakeInteraction(channel)))
    assert "FCIDblue_buildIn_101_salvage" in _all_offered_ids(channel)


@pytest.mark.parametrize("pending", ["claim", "resolution", "choice", "influence", "steal", "reputation", "ready"])
def test_salvagers_and_harvest_allow_other_end_of_combat_choices(make_game, run, pending):
    game = make_game({
        "player_count": 3,
        "players": {"1": _dwarf(owned_tiles=["309"], salvagersSectors=["309"], passed=True),
                    "2": player_stats("heg", color="yellow", passed=True),
                    "3": player_stats("hiv", color="green", passed=True)},
        "board": {
            "201": {"owner": "yellow", "sector": "276", "player_ships": []},
            "203": {"owner": "green", "sector": "239", "player_ships": ["green-sb"]},
            "207": {"owner": "blue", "sector": "275", "player_ships": []},
            "309": {"owner": "blue", "sector": "308", "player_ships": []},
            "302b": {"owner": 0, "sector": "395", "type": "nebula", "nebula_parent": "302",
                     "nebula_internal": ["302", "302c"], "disctile": 0, "player_ships": ["yellow-int"]},
        },
    })
    if pending == "claim":
        game.gamestate["board"]["302b"]["disctile"] = 1
    else:
        key, value = {
            "resolution": ("pendingDiscoveryResolutions", {"302b": "yellow"}),
            "choice": ("pendingDiscChoices", {"302b": ["som", "jud"]}),
            "influence": ("influenceOffers", {"309": {"colors": ["blue"]}}),
            "steal": ("stealOffers", {"309-yellow": {"color": "yellow"}}),
            "reputation": ("reputationOffers", {"308-1-yellow": {"answered": False}}),
            "ready": ("peopleToCheckWith", ["yellow"]),
        }[pending]
        game.gamestate[key] = value
    channel = FakeChannel()
    interaction = FakeInteraction(channel)
    run(DwarvesButtons.startSalvagers(game, game.get_player(1), interaction))
    assert "FCIDblue_buildIn_309_salvage" in _all_offered_ids(channel)
    assert not interaction.followup.sent
    assert Hive.harvest_sectors(game, game.get_player(3)) == ["203"]
    assert game.get_player(1)["salvagersSectors"] == ["309"]


@pytest.mark.parametrize("phase", ["actions", "battle", "bombing"])
def test_salvagers_and_harvest_reject_unfinished_combat_and_stale_menus(start_game, run, phase):
    game, channel = start_game(factions=["dwa", "hiv"])
    game.add_tile("309", 0, "308", "blue")
    game.get_player(1)["salvagersSectors"] = ["309"]
    for player in game.gamestate["players"].values():
        player["passed"] = True
    run(DwarvesButtons.startSalvagers(game, game.get_player(1), FakeInteraction(channel)))
    assert channel.message_with("FCIDblue_buildIn_309_salvage") is not None
    assert Hive.harvest_sectors(game, game.get_player(2)) == ["203"]

    if phase == "actions":
        game.get_player(1)["passed"] = False
    else:
        game.add_tile("101", 0, "101")
        tile = game.gamestate["board"]["101"]
        tile["player_ships"] = ["blue-int", "red-int"] if phase == "battle" else ["red-int"]
        tile["owner"] = 0 if phase == "battle" else "blue"
        tile["money_pop"] = [1]
    assert salvagers_sectors(game, game.get_player(1)) == []
    assert Hive.harvest_sectors(game, game.get_player(2)) == []
    interaction = FakeInteraction(channel)
    run(BuildButtons.buildIn(game, game.get_player(1), interaction, "buildIn_309_salvage"))
    assert "That sector can no longer use Salvagers and Miners" in channel.sent[-1][0]


def test_salvagers_orbital_pop_offer_is_bound_to_sector_round_and_message(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(materials=10, colony_ships=3, material_pop_cubes=11,
                                money_pop_cubes=11, science_pop_cubes=12,
                                owned_tiles=["101"], salvagersSectors=["101"])},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []}},
    })
    channel = FakeChannel()
    state = _salvage_build_via_flow(game, run, channel, "Orbital")
    message = channel.message_with("FCIDblue_salvagersPop_101_material")
    assert message is not None

    state = reload(game)
    state.gamestate["board"]["101"]["owner"] = "red"
    state.update()
    inter = FakeInteraction(channel, message=message)
    run(DwarvesButtons.populateOrbital(state, state.get_player(1), inter, "salvagersPop_101_material"))
    assert any("no longer available" in str(content) for content, _ in inter.followup.sent)
    assert "orbital_pop" not in reload(game).gamestate["board"]["101"]

    state = reload(game)
    state.gamestate["board"]["101"]["owner"] = "blue"
    state.gamestate["roundNum"] = 2
    state.update()
    inter = FakeInteraction(channel, message=message)
    run(DwarvesButtons.populateOrbital(state, state.get_player(1), inter, "salvagersPop_101_material"))
    assert any("no longer available" in str(content) for content, _ in inter.followup.sent)
    assert "orbital_pop" not in reload(game).gamestate["board"]["101"]


def test_dwarf_draws_no_cruiser_from_the_ancient_cruiser_discovery_tile(make_game, run):
    game = make_game({
        "player_count": 1, "players": {"1": _dwarf()},
        "board": {"101": {"owner": 0, "sector": 101, "disctile": 1, "player_ships": ["blue-int"]}},
    })
    channel = FakeChannel()
    inter = FakeInteraction(channel)
    run(DiscoveryTileButtons.sendDiscoveryTileOptions(game, "101", inter, game.get_player(1), "cru"))
    offered = [child.custom_id for content, kwargs in channel.sent
               for child in getattr(kwargs.get("view"), "children", [])]
    assert offered == ["FCIDblue_keepDiscForPoints_101"]
    assert any("no Cruisers" in str(content) for content, _ in channel.sent)

    state = reload(game)
    message = channel.messages[-1]
    result = run(DiscoveryTileButtons.usedDiscForAbility(
        state, player_helper(state, "blue"), FakeInteraction(channel, message=message),
        "usedDiscForAbility_cru_101", state.get_player(1)))
    state = reload(game)
    assert result is True
    assert "blue-cru" not in state.gamestate["board"]["101"]["player_ships"]
    assert state.get_player(1)["ship_stock"][1] == 0
    assert state.get_player(1)["disc_tiles_for_points"] == 1


def test_no_drive_restores_the_printed_drive_through_empty_for_free(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _dwarf(upgradeActionActive=True)},
                      "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                                        "player_ships": ["blue-int"]}}})
    channel = FakeChannel()
    run(UpgradeButtons.upgradeShip(game, game.get_player(1), FakeInteraction(channel),
                                   "upgradeShip_2_interceptor_dummy", player_helper(game, "blue")))
    run(UpgradeButtons.chooseUpgrade(
        reload(game), reload(game).get_player(1), FakeInteraction(channel),
        "chooseUpgrade_2_interceptor_nud_empty_2_dummy", player_helper(game, "blue")))
    state = reload(game)
    assert state.get_player(1)["interceptor_parts"][2] == "empty"
    start_discs = state.get_player(1)["influence_discs"]

    inter = FakeInteraction(channel)
    run(UpgradeButtons.upgradeShip(state, state.get_player(1), inter,
                                   "upgradeShip_2_interceptor_dummy", player_helper(state, "blue")))
    assert "FCIDblue_selectOldPart_2_interceptor_empty_dummy_2" in _view_ids(inter)
    run(UpgradeButtons.selectOldPart(state, state.get_player(1), inter,
                                     "selectOldPart_2_interceptor_empty_dummy_2",
                                     player_helper(state, "blue")))
    restore = next(cid for cid in _view_ids(inter)
                   if cid == "FCIDblue_chooseUpgrade_2_interceptor_empty_empty_2_dummy")
    result = run(UpgradeButtons.chooseUpgrade(
        state, state.get_player(1), FakeInteraction(channel),
        restore.removeprefix("FCIDblue_"), player_helper(state, "blue")))
    assert result is True
    state = reload(game)
    assert state.get_player(1)["interceptor_parts"] == ["ioc", "nus", "nud", "empty"]
    assert state.get_player(1)["influence_discs"] == start_discs
    assert state.get_player(1).get("upgrade_action_counters", 0) == 0


def test_no_drive_interceptor_retreats_with_a_carrier_that_moves_first_in_its_speed_group(
        make_game, run, quiet_combat):
    game = _combat_game(make_game, ["blue-drd", "blue-int", "red-cru"],
                        ["ioc", "nus", "empty", "empty"], blue_extra={"base_dread_speed": 0})
    assert Combat.can_retreat_at_speed(game, "101", "blue", 1)
    game.gamestate["board"]["102"] = {"owner": "blue", "sector": 102, "player_ships": []}
    game.update()
    run(Combat.completeRetreat(game, FakeInteraction(), "101", "blue", 1, "102"))
    state = reload(game)
    assert "blue-drd" in state.gamestate["board"]["102"]["player_ships"]
    assert "blue-int" in state.gamestate["board"]["102"]["player_ships"]


def test_dwarf_non_research_payment_credits_both_resources_of_the_three_for_two_trade(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _dwarf(materials=3, money=0, science=0)},
                      "board": {}})
    player = game.get_player(1)
    run(ResearchButtons.payAtRatio(game, player, PlayerHelper("1", player), FakeInteraction(),
                                   "payAtRatio_materials_3_money"))
    state = reload(game).get_player(1)
    assert (state["materials"], state["money"]) == (0, 2)


def test_salvagers_is_not_blocked_by_a_declined_unowned_sector_offer(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(owned_tiles=["101"], salvagersSectors=["101"], passed=True)},
        "board": {
            "101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []},
            "302": {"owner": 0, "sector": 302, "disctile": 0, "player_ships": ["blue-int"]},
        },
    })
    channel = FakeChannel()
    run(DwarvesButtons.startSalvagers(game, game.get_player(1), FakeInteraction(channel)))
    assert "FCIDblue_buildIn_101_salvage" in _all_offered_ids(channel)


def test_stale_salvage_build_in_is_refused_before_the_menu(make_game, run):
    game = make_game({
        "player_count": 1,
        "players": {"1": _dwarf(materials=10, owned_tiles=["101"], salvagersSectors=[])},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []}},
    })
    channel = FakeChannel()
    run(BuildButtons.buildIn(game, game.get_player(1), FakeInteraction(channel), "buildIn_101_salvage"))
    assert any("can no longer use Salvagers" in str(content) for content, _ in channel.sent)
    assert not any("_buildShip_" in cid for cid in _all_offered_ids(channel))


def test_carrier_dread_pinned_first_cannot_leave_an_opponent_sector(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int", "blue-int", "red-int"])
    player = game.get_player(1)
    assert MoveButtons.getMovableShipTypes(game, player, "101", "1", "all") == ["interceptor"]
    channel = FakeChannel()
    run(MoveButtons.moveTo(game, player, FakeInteraction(channel),
                           "moveTo_101_dreadnought_102_1_q0_all", player_helper(game, "blue")))
    inter = FakeInteraction(channel)
    run(MoveButtons.moveTo(game, player, inter, "moveTo_101_dreadnought_102_1_q0_all",
                           player_helper(game, "blue")))
    assert any("first ship pinned" in str(content) for content, _ in inter.followup.sent)
    assert "blue-drd" in reload(game).gamestate["board"]["101"]["player_ships"]


def test_no_drive_restores_printed_drive_through_plain_nuclear_drive_for_free(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _dwarf(upgradeActionActive=True)},
                      "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                                        "player_ships": ["blue-int"]}}})
    channel = FakeChannel()
    inter = FakeInteraction(channel)
    run(UpgradeButtons.upgradeShip(game, game.get_player(1), inter,
                                   "upgradeShip_2_interceptor_dummy", player_helper(game, "blue")))
    run(UpgradeButtons.selectOldPart(game, game.get_player(1), inter,
                                     "selectOldPart_2_interceptor_nud_dummy_2",
                                     player_helper(game, "blue")))
    run(UpgradeButtons.chooseUpgrade(
        game, game.get_player(1), FakeInteraction(channel),
        "chooseUpgrade_2_interceptor_nud_empty_2_dummy", player_helper(game, "blue")))
    state = reload(game)
    start_discs = state.get_player(1)["influence_discs"]
    assert state.get_player(1)["interceptor_parts"][2] == "empty"

    inter = FakeInteraction(channel)
    run(UpgradeButtons.upgradeShip(state, state.get_player(1), inter,
                                   "upgradeShip_2_interceptor_dummy", player_helper(state, "blue")))
    run(UpgradeButtons.selectOldPart(state, state.get_player(1), inter,
                                     "selectOldPart_2_interceptor_empty_dummy_2",
                                     player_helper(state, "blue")))
    result = run(UpgradeButtons.chooseUpgrade(
        state, state.get_player(1), FakeInteraction(channel),
        "chooseUpgrade_2_interceptor_empty_nud_2_dummy", player_helper(state, "blue")))
    assert result is True
    state = reload(game)
    assert state.get_player(1)["interceptor_parts"] == ["ioc", "nus", "nud", "empty"]
    assert state.get_player(1)["influence_discs"] == start_discs
    assert state.get_player(1).get("upgrade_action_counters", 0) == 0


def test_no_drive_rift_only_interceptor_roll_is_explained(make_game, run, quiet_combat):
    game = _combat_game(make_game, ["blue-int", "red-cru"], ["rican", "nus", "empty", "empty"])
    channel = FakeChannel("aeb1-actions")
    run(Combat.rollDice(game, "rollDice_101_blue_1_deleteMsg", FakeInteraction(channel)))
    assert any("Rift Weapons" in str(content) and "no dice are rolled" in str(content)
               for content, _ in channel.sent if content)


def test_pulsar_move_continuation_does_not_promise_another_ship(make_game, run):
    game = _move_game(make_game, ["blue-drd", "blue-int"])
    game.get_player(1)["pulsarMove"] = True
    game.update()
    channel = FakeChannel()
    run(MoveButtons.sendMoveContinuation(game, game.get_player(1), FakeInteraction(channel), 8, 0, "101",
                                         "dreadnought", "_all", "102", "102", reaver_offer=False))
    content = channel.sent[-1][0]
    assert "finish the action" in content and "additional ship" not in content


def test_carrier_path_is_shortest_and_simple(make_game):
    player = _dwarf(dread_parts=["elc", "ioc", "ioc", "empty", "nus", "hul", "hul", "nod"])
    game = make_game({
        "player_count": 1, "players": {"1": player},
        "board": {
            "101": {"owner": 0, "sector": 101, "disctile": 0, "player_ships": ["blue-drd"],
                    "adjacent": ["102", "103"]},
            "102": {"owner": 0, "sector": 102, "disctile": 0, "player_ships": [],
                    "adjacent": ["101", "103"]},
            "103": {"owner": 0, "sector": 103, "disctile": 0, "player_ships": [],
                    "adjacent": ["101", "102"]},
        },
    })
    assert MoveButtons.getMovePath(game, player, "101", "103", "dreadnought") == ["101", "103"]


def test_no_drive_rift_note_is_not_added_when_the_interceptor_keeps_its_drive(make_game, run, quiet_combat):
    game = _combat_game(make_game, ["blue-int", "red-cru"], ["rican", "nus", "nud", "empty"])
    channel = FakeChannel("aeb1-actions")
    run(Combat.rollDice(game, "rollDice_101_blue_2_deleteMsg", FakeInteraction(channel)))
    assert not any("No Drive" in str(content) for content, _ in channel.sent if content)


def test_non_research_owed_payment_settles_cost_without_overcredit(make_game, run):
    game = make_game({"player_count": 1,
                      "players": {"1": _dwarf(materials=6, money=0, paymentOwed={"money": 4})},
                      "board": {}})
    player = game.get_player(1)
    channel = FakeChannel()
    run(ResearchButtons.payAtRatio(game, player, PlayerHelper("1", player), FakeInteraction(channel),
                                   "payAtRatio_materials_3_money_owed"))
    state = reload(game).get_player(1)
    assert (state["materials"], state["money"], state["paymentOwed"]) == (3, 0, {"money": 2})
    run(ResearchButtons.payAtRatio(game, reload(game).get_player(1), player_helper(game, "blue"),
                                   FakeInteraction(channel), "payAtRatio_materials_3_money_owed"))
    state = reload(game).get_player(1)
    assert (state["materials"], state["money"]) == (0, 0)
    assert "paymentOwed" not in state
    extra = FakeInteraction(channel)
    run(ResearchButtons.payAtRatio(game, state, PlayerHelper("1", state), extra,
                                   "payAtRatio_materials_3_money_owed"))
    assert any("already complete" in str(content) for content, _ in extra.followup.sent)
