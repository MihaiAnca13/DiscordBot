"""Reavers: Reaver free Interceptor move, Pirate-Lord, Steal, dread limit and trade."""
import json

import pytest
from discord.ui import View

from Buttons.Build import BuildButtons
from Buttons.Move import MoveButtons
from Buttons.Research import ResearchButtons
from Buttons.Turn import TurnButtons
from Buttons.Upgrade import UpgradeButtons
from commands.player_commands import PlayerCommands
from helpers import FactionData, Reavers
from helpers.CombatHelper import Combat
from helpers.DrawHelper import DrawHelper
from helpers.PlayerHelper import DISCOVERY_PART_IDS, PlayerHelper
from helpers.ShipHelper import PlayerShip
from tests.fakes import (FACTIONS, FakeChannel, FakeInteraction, buttons, offered_ids,
                         player_helper, player_stats, reload)


def _rea(**overrides):
    return player_stats("rea", color="blue", **overrides)


def _tile(ships=(), adjacent=None, **extra):
    tile = {"owner": 0, "sector": 101, "disctile": 0, "player_ships": list(ships)}
    if adjacent is not None:
        tile["adjacent"] = list(adjacent)
        tile["orientation"] = 0
    tile.update(extra)
    return tile


def _move_game(make_game, ships=("blue-cru", "blue-int"), adjacent=True, **stats):
    player = _rea(move_apt=2, **stats)
    board = {
        "101": _tile(ships, adjacent=["102"] if adjacent else []),
        "102": _tile((), adjacent=["101"] if adjacent else []),
    }
    return make_game({"player_count": 2, "players": {"1": player}, "board": board})


# ---- Reaver: free Interceptor move whenever another ship moves ----

def test_move_messages_use_an_interceptor(make_game, run):
    game = _move_game(make_game, ships=("blue-int",))
    channel = FakeChannel()
    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_1_q0_all", player_helper(game, "blue")))
    assert any("Moved an interceptor from 101 to 102." in str(content)
               for content, _ in channel.sent)
    assert not any("a interceptor" in str(content) for content, _ in channel.sent)
    assert reload(game).get_player(1)["detailsOflastAction"].startswith("Moved an interceptor from 101 to 102.")


def test_reaver_free_int_move_follows_a_other_ship_move_once(make_game, run):
    game = _move_game(make_game, ships=("blue-cru", "blue-cru", "blue-int"))
    channel = FakeChannel()
    start_discs = game.get_player(1)["influence_discs"]

    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_cruiser_102_1_q0_all", player_helper(game, "blue")))
    state = reload(game)
    assert "blue-cru" in state.gamestate["board"]["102"]["player_ships"]
    assert any("Moved a cruiser from 101 to 102." in str(content) for content, _ in channel.sent)
    assert state.get_player(1)["influence_discs"] == start_discs - 1
    assert state.get_player(1)["move_action_counters"] == 1
    menu = buttons(channel)
    assert menu.get("FCIDblue_reaverFreeMove_1") == "Reaver: Move 1 Interceptor (free)"
    assert "FCIDblue_startMove_2" in menu and "FCIDblue_finishAction" in menu

    game = reload(game)
    run(MoveButtons.reaverFreeMove(game, game.get_player(1), FakeInteraction(channel),
                                   player_helper(game, "blue"), "reaverFreeMove_1"))
    assert reload(game).get_player(1)["reaverFreeMove"] == 1
    assert "FCIDblue_moveFrom_101_0_int" in buttons(channel)

    run(MoveButtons.moveFrom(game, game.get_player(1), FakeInteraction(channel), "moveFrom_101_0_int"))
    ship_menu = buttons(channel)
    assert "FCIDblue_moveThisShip_101_interceptor_0_int" in ship_menu
    assert not any("cruiser" in cid or "dreadnought" in cid for cid in ship_menu)

    run(MoveButtons.moveThisShip(game, game.get_player(1), FakeInteraction(channel),
                                 "moveThisShip_101_interceptor_0_int"))
    assert "FCIDblue_moveTo_101_interceptor_102_0_q0_int" in buttons(channel)

    before_free = reload(game).get_player(1)
    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_0_q0_int", player_helper(game, "blue")))
    after = reload(game)
    assert after.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1
    assert after.gamestate["board"]["102"]["player_ships"].count("blue-cru") == 1
    player = after.get_player(1)
    assert player["influence_discs"] == before_free["influence_discs"]
    assert player["move_action_counters"] == before_free["move_action_counters"] == 1
    assert "reaverFreeMove" not in player
    menu = buttons(channel)
    assert "FCIDblue_finishAction" in menu and "FCIDblue_startMove_2" in menu
    assert not any("reaverFreeMove" in cid for cid in menu)

    # A second ship move is a new Move activation and may again bring one free Interceptor.
    run(MoveButtons.moveTo(after, after.get_player(1), FakeInteraction(channel),
                           "moveTo_101_cruiser_102_2_q0_all", player_helper(after, "blue")))
    second_menu = buttons(channel)
    assert "FCIDblue_reaverFreeMove_2" in second_menu
    assert "FCIDblue_finishAction" in second_menu
    assert "FCIDblue_startMove_3" not in second_menu


@pytest.mark.parametrize("updates,ships,ship_type,move_count,expected", [
    ({}, ("blue-cru", "blue-int"), "cruiser", 1, "FCIDblue_reaverFreeMove_1"),
    ({}, ("blue-cru", "blue-int"), "cruiser", 2, "FCIDblue_reaverFreeMove_2"),
    ({}, ("blue-cru", "blue-int"), "interceptor", 1, None),
    ({"passed": True}, ("blue-cru", "blue-int"), "cruiser", 1, None),
    ({"pulsarMove": True}, ("blue-cru", "blue-int"), "cruiser", 1, None),
    ({}, ("blue-cru",), "cruiser", 1, None),
])
def test_reaver_free_button_is_only_offered_after_another_ship(
        make_game, run, updates, ships, ship_type, move_count, expected):
    player = _rea(move_apt=2, **updates)
    game = make_game({"players": {"1": player},
                      "board": {"101": _tile(ships, adjacent=["102"]),
                                "102": _tile((), adjacent=["101"])}})
    channel = FakeChannel()
    run(MoveButtons.sendMoveContinuation(game, game.get_player(1), FakeInteraction(channel),
                                         move_count, 0, "101", ship_type, "_all", "102", "102"))
    offered = buttons(channel)
    hits = [cid for cid in offered if cid.startswith("FCIDblue_reaverFreeMove_")]
    assert hits == ([expected] if expected else [])


def test_free_int_move_respects_normal_range_and_rejects_forged_tile(make_game, run):
    player = _rea(move_apt=2, reaverFreeMove=1)
    board = {
        "101": _tile(("blue-int",), adjacent=["102"]),
        "102": _tile((), adjacent=["101", "103"]),
        "103": _tile((), adjacent=["102", "104"]),
        "104": _tile((), adjacent=["103"]),
    }
    game = make_game({"players": {"1": player}, "board": board})
    channel = FakeChannel()

    run(MoveButtons.moveThisShip(game, game.get_player(1), FakeInteraction(channel),
                                 "moveThisShip_101_interceptor_0_int"))
    destinations = [cid for cid in buttons(channel)
                    if cid.startswith("FCIDblue_moveTo_101_interceptor_")]
    assert destinations == ["FCIDblue_moveTo_101_interceptor_102_0_q0_int"]

    for forbidden in ("103", "104"):
        interaction = FakeInteraction(channel)
        run(MoveButtons.moveTo(game, game.get_player(1), interaction,
                               f"moveTo_101_interceptor_{forbidden}_0_q0_int",
                               player_helper(game, "blue")))
        assert any("cannot move" in str(content) for content, _ in interaction.followup.sent)
        assert "blue-int" in reload(game).gamestate["board"]["101"]["player_ships"]
        assert "blue-int" not in reload(game).gamestate["board"][forbidden]["player_ships"]
        assert reload(game).get_player(1)["reaverFreeMove"] == 1

    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_0_q0_int", player_helper(game, "blue")))
    state = reload(game)
    assert state.gamestate["board"]["102"]["player_ships"] == ["blue-int"]
    assert "reaverFreeMove" not in state.get_player(1)


def test_stale_and_forged_reaver_free_moves_are_refused(make_game, run):
    # A second press of a used free move must not move a second Interceptor for free.
    game = _move_game(make_game, ships=("blue-cru", "blue-int", "blue-int"), reaverFreeMove=1)
    channel = FakeChannel()
    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_0_q0_int", player_helper(game, "blue")))
    assert reload(game).gamestate["board"]["102"]["player_ships"] == ["blue-int"]
    state = reload(game)
    stale = FakeInteraction(channel)
    run(MoveButtons.moveTo(state, state.get_player(1), stale,
                           "moveTo_101_interceptor_102_0_q0_int", player_helper(state, "blue")))
    assert any("no longer available" in str(content) for content, _ in stale.followup.sent)
    after = reload(game)
    assert after.gamestate["board"]["102"]["player_ships"] == ["blue-int"]
    assert after.gamestate["board"]["101"]["player_ships"].count("blue-int") == 1

    # A free move cannot be used for a non-Interceptor.
    game = _move_game(make_game, ships=("blue-cru", "blue-int"), reaverFreeMove=1)
    channel = FakeChannel()
    inter = FakeInteraction(channel)
    run(MoveButtons.moveTo(game, game.get_player(1), inter, "moveTo_101_cruiser_102_0_q0_all",
                           player_helper(game, "blue")))
    assert any("only an Interceptor" in str(content) for content, _ in inter.followup.sent)
    state = reload(game)
    assert "blue-cru" in state.gamestate["board"]["101"]["player_ships"]
    assert state.gamestate["board"]["102"]["player_ships"] == []
    assert state.get_player(1)["reaverFreeMove"] == 1

    # A stale Reaver button pressed after the action finished must not arm a free move.
    game = _move_game(make_game)
    channel = FakeChannel()
    run(TurnButtons.finishAction(game.get_player(1), game, FakeInteraction(channel),
                                 player_helper(game, "blue")))
    inter = FakeInteraction(channel)
    run(MoveButtons.reaverFreeMove(game, game.get_player(1), inter, player_helper(game, "blue"),
                                   "reaverFreeMove_1"))
    assert any("already finished" in str(content) for content, _ in inter.followup.sent)
    assert "reaverFreeMove" not in reload(game).get_player(1)


# ---- Pirate-Lord: free Dreadnought activation in an Upgrade action ----

def _pirate_game(make_game):
    return make_game({"player_count": 2, "players": {"1": _rea()}, "board": {}}, game_id="aeb1")


def _edited_buttons(interaction):
    return {child.custom_id: child.label
            for child in interaction.message.edited["view"].children}


def _normal_interceptor_swap(press, channel, actions):
    ui = press(channel, 1, f"FCIDblue_upgradeShip_{actions}_interceptor_dummy")
    old = f"FCIDblue_selectOldPart_{actions}_interceptor_empty_dummy_3"
    chosen = press(channel, 1, old, message=ui.message)
    new = f"FCIDblue_chooseUpgrade_{actions}_interceptor_empty_hul_3_dummy"
    return press(channel, 1, new, message=chosen.message)


def _pirate_dread_swap(press, channel, actions, message=None):
    ui = press(channel, 1, f"FCIDblue_upgradeShip_{actions}_dread_pirate", message=message)
    old = f"FCIDblue_selectOldPart_{actions}_dread_ioc_pirate_1"
    chosen = press(channel, 1, old, message=ui.message)
    new = f"FCIDblue_chooseUpgrade_{actions}_dread_ioc_hul_1_pirate"
    return press(channel, 1, new, message=chosen.message)


def test_pirate_lord_menu_and_back_without_consuming_the_free_activation(make_game, press):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")

    press(channel, 1, "FCIDblue_startUpgrade")
    state = reload(game)
    assert state.get_player(1)["pirateLordAvailable"] is True
    menu = buttons(channel)
    assert menu.get("FCIDblue_pirateLordUpgrade_2") == "Pirate-Lord: Dreadnought (free)"

    press(channel, 1, "FCIDblue_pirateLordUpgrade_2")
    assert reload(game).get_player(1)["pirateLordAvailable"] is True
    menu = buttons(channel)
    assert [cid for cid in menu if "upgradeShip" in cid] == ["FCIDblue_upgradeShip_2_dread_pirate"]
    assert "FCIDblue_backToUpgrade_2_dummy" in menu

    press(channel, 1, "FCIDblue_backToUpgrade_2_dummy")
    state = reload(game)
    assert state.get_player(1)["pirateLordAvailable"] is True
    menu = buttons(channel)
    assert "FCIDblue_pirateLordUpgrade_2" in menu
    assert "FCIDblue_upgradeShip_2_interceptor_dummy" in menu


def test_pirate_lord_free_dreadnought_swap_keeps_normal_activations_and_undo_restores(make_game, press):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    initial_dread_parts = list(reload(game).get_player(1)["dread_parts"])

    press(channel, 1, "FCIDblue_startUpgrade")
    press(channel, 1, "FCIDblue_pirateLordUpgrade_2")
    _pirate_dread_swap(press, channel, 2)

    state = reload(game)
    player = state.get_player(1)
    assert player["dread_parts"][1] == "hul"
    assert player["pirateLordAvailable"] is False
    assert player.get("upgradeActivationsUsed", 0) == 0
    menu = buttons(channel)
    assert "FCIDblue_undoUpgrade_2_pirate" in menu
    assert "FCIDblue_upgradeShip_2_interceptor_dummy" in menu
    assert "FCIDblue_finishAction" in menu
    assert not any("pirateLordUpgrade" in cid for cid in menu)

    press(channel, 1, "FCIDblue_undoUpgrade_2_pirate")
    state = reload(game)
    player = state.get_player(1)
    assert player["dread_parts"] == initial_dread_parts
    assert player["pirateLordAvailable"] is True
    assert player.get("upgradeActivationsUsed", 0) == 0
    menu = buttons(channel)
    assert "FCIDblue_upgradeShip_2_dread_pirate" in menu
    assert "FCIDblue_backToUpgrade_2_dummy" in menu

    press(channel, 1, "FCIDblue_backToUpgrade_2_dummy")
    assert "FCIDblue_pirateLordUpgrade_2" in buttons(channel)


def test_pirate_lord_non_dreadnought_and_stale_choices_are_refused(make_game, press, run):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    press(channel, 1, "FCIDblue_startUpgrade")
    state = reload(game)
    before = json.loads(json.dumps(state.get_player(1)))

    interaction = FakeInteraction(channel)
    run(UpgradeButtons.upgradeShip(state, state.get_player(1), interaction,
                                   "upgradeShip_2_cruiser_pirate", player_helper(state, "blue")))
    assert any("not available" in str(content) for content, _ in interaction.followup.sent)
    assert reload(game).get_player(1)["cruiser_parts"] == before["cruiser_parts"]

    interaction = FakeInteraction(channel)
    run(UpgradeButtons.chooseUpgrade(state, state.get_player(1), interaction,
                                     "chooseUpgrade_2_cruiser_ioc_hul_1_pirate",
                                     player_helper(state, "blue")))
    assert any("not available" in str(content) for content, _ in interaction.followup.sent)
    assert reload(game).get_player(1)["cruiser_parts"] == before["cruiser_parts"]

    press(channel, 1, "FCIDblue_pirateLordUpgrade_2")
    _pirate_dread_swap(press, channel, 2)
    state = reload(game)
    assert state.get_player(1)["pirateLordAvailable"] is False
    parts_after = list(state.get_player(1)["dread_parts"])

    stale = FakeInteraction(channel)
    run(UpgradeButtons.pirateLordUpgrade(state, state.get_player(1), stale, "pirateLordUpgrade_2"))
    assert any("no longer available" in str(content) for content, _ in stale.followup.sent)
    stale = FakeInteraction(channel)
    run(UpgradeButtons.upgradeShip(state, state.get_player(1), stale,
                                   "upgradeShip_2_dread_pirate", player_helper(state, "blue")))
    assert any("not available" in str(content) for content, _ in stale.followup.sent)
    assert reload(game).get_player(1)["dread_parts"] == parts_after


@pytest.mark.parametrize("order", ["before", "after"])
def test_pirate_lord_free_can_be_used_before_or_after_a_normal_activation(make_game, press, order):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    start_discs = reload(game).get_player(1)["influence_discs"]
    press(channel, 1, "FCIDblue_startUpgrade")

    if order == "after":
        _normal_interceptor_swap(press, channel, 2)
        state = reload(game)
        assert state.get_player(1)["upgradeActivationsUsed"] == 1
        assert state.get_player(1)["influence_discs"] == start_discs - 1
        assert "FCIDblue_pirateLordUpgrade_1" in buttons(channel)
        press(channel, 1, "FCIDblue_pirateLordUpgrade_1")
        _pirate_dread_swap(press, channel, 1)
        state = reload(game)
        assert state.get_player(1)["upgradeActivationsUsed"] == 1
        assert state.get_player(1)["influence_discs"] == start_discs - 1
        assert state.get_player(1)["dread_parts"][1] == "hul"
        assert state.get_player(1)["pirateLordAvailable"] is False
        menu = buttons(channel)
        assert "FCIDblue_upgradeShip_1_cruiser_dummy" in menu
        assert "FCIDblue_finishAction" in menu
        assert not any("pirateLordUpgrade" in cid for cid in menu)
    else:
        press(channel, 1, "FCIDblue_pirateLordUpgrade_2")
        _pirate_dread_swap(press, channel, 2)
        state = reload(game)
        assert state.get_player(1).get("upgradeActivationsUsed", 0) == 0
        assert state.get_player(1)["pirateLordAvailable"] is False
        assert "FCIDblue_upgradeShip_2_interceptor_dummy" in buttons(channel)
        _normal_interceptor_swap(press, channel, 2)
        state = reload(game)
        assert state.get_player(1)["upgradeActivationsUsed"] == 1
        assert state.get_player(1)["interceptor_parts"][3] == "hul"
        assert state.get_player(1)["dread_parts"][1] == "hul"
        assert state.get_player(1)["influence_discs"] == start_discs - 1
        assert state.get_player(1)["pirateLordAvailable"] is False
        menu = buttons(channel)
        assert "FCIDblue_upgradeShip_1_cruiser_dummy" in menu
        assert not any("pirateLordUpgrade" in cid for cid in menu)


def test_pirate_lord_finish_action_clears_availability(make_game, press, run):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    press(channel, 1, "FCIDblue_startUpgrade")
    assert reload(game).get_player(1)["pirateLordAvailable"] is True

    state = reload(game)
    run(TurnButtons.finishAction(state.get_player(1), state, FakeInteraction(channel),
                                 player_helper(state, "blue")))
    state = reload(game)
    assert "pirateLordAvailable" not in state.get_player(1)
    stale = FakeInteraction(channel)
    run(UpgradeButtons.pirateLordUpgrade(state, state.get_player(1), stale, "pirateLordUpgrade_2"))
    assert any("no longer available" in str(content) for content, _ in stale.followup.sent)
    assert "pirateLordAvailable" not in reload(game).get_player(1)


@pytest.mark.parametrize("mode,mode_action,button", [
    ("gas", "dum", False),       # stolen/discovery part placement
    ("hiveq", "dum", False),     # Queen harvest
    ("phase", "1", True),        # Phase Technology swap
    ("dummy", "dum", False),     # Pulsar's free upgrade/other non-Action menu
])
def test_pirate_lord_is_not_offered_on_non_upgrade_flows(make_game, run, mode, mode_action, button):
    player = _rea(ancient_parts=["gas"] if mode == "gas" else [])
    game = make_game({"players": {"1": player}, "board": {}})
    channel = FakeChannel()
    run(UpgradeButtons.startUpgrade(game, game.get_player(1), FakeInteraction(channel),
                                    button, mode, mode_action))
    assert "pirateLordAvailable" not in reload(game).get_player(1)
    assert not any("pirateLordUpgrade" in cid for cid in buttons(channel))


def test_pirate_lord_is_offered_by_the_upgrade_slash_command(make_game, run):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    cog = PlayerCommands(None)
    run(cog.upgrade.callback(cog, FakeInteraction(channel, user_id=1)))
    state = reload(game)
    assert state.get_player(1)["pirateLordAvailable"] is True
    assert any(cid.startswith("FCIDblue_pirateLordUpgrade_") for cid in buttons(channel))


# ---- Steal: copy one non-Ancient ship part after a victory ----

def _declared_winner(game, channel, pos="101"):
    return Combat.declareAWinner(game, FakeInteraction(channel), pos)


def test_steal_prompts_for_unique_non_ancient_player_ship_parts(make_game, run):
    red = player_stats("hyd", color="red", name="Hydran Progress",
                       cruiser_parts=["plc", "gas", "hul", "socha", "axc", "iot", "som", "anm", "hul", "nud"],
                       interceptor_parts=["elc", "nud", "anm"])
    game = make_game({
        "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": _rea(), "2": red},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                          "player_ships": ["blue-int", "red-cru", "red-int"]}},
    }, game_id="aeb1")
    game.destroy_ship("red-cru", "101", "blue")
    game.destroy_ship("red-int", "101", "blue")
    channel = FakeChannel("aeb1-actions")
    run(_declared_winner(game, channel))

    state = reload(game)
    offer = state.gamestate["stealOffers"]["101-blue"]
    assert offer["position"] == "101" and offer["color"] == "blue"
    assert offer["parts"] == ["plc", "gas", "hul", "nud", "elc"]
    assert len(offer["parts"]) == len(set(offer["parts"]))
    assert not set(offer["parts"]) & DISCOVERY_PART_IDS
    assert "plc" in offer["parts"] and "gas" in offer["parts"]
    prompt_buttons = [cid for cid in offered_ids(FakeInteraction(channel))
                      if cid.startswith("FCIDblue_stealPart_101_") or cid == "FCIDblue_stealDecline_101"]
    assert "FCIDblue_stealPart_101_gas" in prompt_buttons
    assert "FCIDblue_stealPart_101_socha" not in prompt_buttons
    assert "FCIDblue_stealDecline_101" in prompt_buttons
    assert any("Steal: choose 1 non-Ancient ship part" in str(content)
               and "in tile 101" in str(content) and "destroyed:" in str(content)
               for content, _ in channel.sent)


@pytest.mark.parametrize("kind,expected", [
    ("ai-anc", ["ioc", "elc", "hul", "nud"]),
    ("ai-ancadv", ["plc", "elc", "hul", "nud"]),
    ("ai-ancwa", ["ioc", "elc", "hul", "nud"]),
    ("ai-grd", ["ioc", "elc", "hul", "nud"]),
    ("ai-grdadv", ["anc", "plm", "elc", "hul", "nud"]),
    ("ai-grdwa", ["plc", "elc", "hul", "gas", "nud"]),
    ("ai-gcds", ["ioc", "elc", "hul"]),
    ("ai-gcdsadv", ["anc", "flm", "elc", "hul", "nud"]),
    ("ai-gcdswa", ["plc", "elc", "hul", "gas", "nud"]),
])
def test_steal_from_destroyed_ai_ship_offers_mapped_standard_parts(make_game, run, kind, expected):
    game = make_game({
        "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": _rea(), "2": player_stats("hyd", color="red")},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                          "player_ships": ["blue-int", kind]}},
    }, game_id="aeb1")
    game.destroy_ship(kind, "101", "blue")
    channel = FakeChannel("aeb1-actions")
    run(_declared_winner(game, channel))
    offer = reload(game).gamestate["stealOffers"]["101-blue"]
    assert offer["parts"] == expected
    assert not set(offer["parts"]) & DISCOVERY_PART_IDS


@pytest.mark.parametrize("case", ["reaver_lost", "nothing_destroyed", "no_reaver"])
def test_no_steal_prompt_without_a_surviving_reaver_or_destroyed_ships(make_game, run, case):
    blue = _rea()
    red = player_stats("hyd", color="red")
    if case == "reaver_lost":
        owner = "red"
        ships = ["blue-int", "red-cru"]
    elif case == "nothing_destroyed":
        owner = "blue"
        ships = ["blue-int"]
    else:
        blue = player_stats("hyd", color="blue")
        owner = "blue"
        ships = ["blue-int", "red-cru"]
    game = make_game({
        "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": blue, "2": red},
        "board": {"101": {"owner": owner, "sector": 101, "disctile": 0,
                          "player_ships": ships}},
    }, game_id="aeb1")
    if case == "reaver_lost":
        game.destroy_ship("blue-int", "101", "red")
    elif case == "no_reaver":
        game.destroy_ship("red-cru", "101", "blue")
    channel = FakeChannel("aeb1-actions")
    run(_declared_winner(game, channel))
    state = reload(game)
    assert "stealOffers" not in state.gamestate
    assert not [cid for cid in offered_ids(FakeInteraction(channel)) if "steal" in cid.lower()]
    assert not any("Steal:" in str(content) for content, _ in channel.sent)


def test_declining_steal_clears_the_offer_and_refuses_a_second_answer(make_game, press, run):
    game = make_game({
        "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": _rea(), "2": player_stats("hyd", color="red", cruiser_parts=["gas", "hul"])},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                          "player_ships": ["blue-int", "red-cru"]}},
    }, game_id="aeb1")
    game.destroy_ship("red-cru", "101", "blue")
    channel = FakeChannel("aeb1-actions")
    run(_declared_winner(game, channel))
    assert "101-blue" in reload(game).gamestate["stealOffers"]
    press(channel, 1, "FCIDblue_stealDecline_101")
    state = reload(game)
    assert "stealOffers" not in state.gamestate
    assert state.get_player(1).get("ancient_parts", []) == []

    # A second decline/choice on the spent offer is refused.
    decline = FakeInteraction(channel)
    run(Combat.stealDecline(state, state.get_player(1), decline, "stealDecline_101"))
    assert any("no longer available" in str(content) for content, _ in decline.followup.sent)
    choice = FakeInteraction(channel)
    run(Combat.stealPart(state, state.get_player(1), choice, player_helper(state, "blue"),
                         "stealPart_101_gas"))
    assert any("no longer available" in str(content) for content, _ in choice.followup.sent)


def test_steal_choice_is_single_use_and_opens_free_placement_or_save(make_game, press, run):
    def fresh(game_id, channel_name):
        game = make_game({
            "player_count": 2, "activePlayerColor": ["blue"],
            "players": {"1": _rea(),
                        "2": player_stats("hyd", color="red",
                                          cruiser_parts=["gas", "plc", "socha", "hul", "nus", "nud"])},
            "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                              "player_ships": ["blue-int", "red-cru"]}},
        }, game_id=game_id)
        game.destroy_ship("red-cru", "101", "blue")
        channel = FakeChannel(channel_name)
        run(_declared_winner(game, channel))
        assert "101-blue" in reload(game).gamestate["stealOffers"]
        return game, channel

    game, channel = fresh("aeb1", "aeb1-actions")
    press(channel, 1, "FCIDblue_stealPart_101_gas")
    state = reload(game)
    assert "stealOffers" not in state.gamestate
    assert state.get_player(1)["ancient_parts"] == ["gas"]
    menu = buttons(channel)
    save_id = next(cid for cid in menu if cid.startswith("FCIDblue_saveDiscoveryPart"))
    assert save_id == "FCIDblue_saveDiscoveryPart_gas"
    assert menu[save_id] == "Save For Future Upgrade Action"
    assert "FCIDblue_upgradeShip_1_interceptor_gas" in menu
    assert "gas" in PlayerHelper("1", state.get_player(1)).getAvailableShipParts()
    assert any(f"copied the {Reavers.part_name('gas')} from a destroyed" in str(content)
               and "tile 101" in str(content) for content, _ in channel.sent)

    # The same offer cannot be answered twice.
    state = reload(game)
    second = FakeInteraction(channel)
    run(Combat.stealPart(state, state.get_player(1), second, player_helper(state, "blue"),
                         "stealPart_101_plc"))
    assert any("no longer available" in str(content) for content, _ in second.followup.sent)
    assert reload(game).get_player(1)["ancient_parts"] == ["gas"]

    # Save keeps the part without installing it and posts a confirmation naming it.
    parts_before = list(reload(game).get_player(1)["interceptor_parts"])
    press(channel, 1, save_id)
    state = reload(game)
    assert state.get_player(1)["ancient_parts"] == ["gas"]
    assert state.get_player(1)["interceptor_parts"] == parts_before
    assert any(f"saved the {Reavers.part_name('gas')} for a future Upgrade Action" in str(content)
               for content, _ in channel.sent)

    # A fresh offer can be installed for free and leaves ancient_parts.
    game2, channel2 = fresh("aeb2", "aeb2-actions")
    press(channel2, 1, "FCIDblue_stealPart_101_gas")
    ui = press(channel2, 1, "FCIDblue_upgradeShip_1_interceptor_gas")
    slot = "FCIDblue_selectOldPart_1_interceptor_empty_gas_3"
    assert slot in _edited_buttons(ui)
    chosen = press(channel2, 1, slot, message=ui.message)
    # Choosing the slot in part mode installs that copied part immediately for free.
    assert "FCIDblue_selectOldPart_1_interceptor_empty_gas_3" in _edited_buttons(ui)
    assert chosen.message.id in channel2.deleted
    state = reload(game2)
    player = state.get_player(1)
    assert player["interceptor_parts"] == ["ioc", "nus", "nud", "gas"]
    assert player["ancient_parts"] == []
    assert player.get("upgrade_action_counters", 0) == 0
    assert "gas" not in PlayerHelper("1", player).getAvailableShipParts()


def test_run_upkeep_blocks_while_steal_offers_wait(start_game, run):
    game, channel = start_game(factions=["rea", "eri"])
    for player in game.gamestate["players"].values():
        player["passed"] = True
    game.gamestate["roundNum"] = 1
    game.gamestate["stealOffers"] = {
        "202-blue": {"parts": ["gas"], "position": "202", "color": "blue"}}
    game.update()

    run(TurnButtons.runUpkeep(game, FakeInteraction(channel)))
    state = reload(game)
    assert state.gamestate["roundNum"] == 1
    assert any("Reaver Steal offers still have to be answered or declined" in str(content)
               for content, _ in channel.sent)
    assert "202-blue" in state.gamestate["stealOffers"]

    run(Combat.stealDecline(state, state.get_player(1), FakeInteraction(channel), "stealDecline_202"))
    state = reload(game)
    assert "stealOffers" not in state.gamestate
    run(TurnButtons.runUpkeep(state, FakeInteraction(channel)))
    assert reload(game).gamestate["roundNum"] == 2


def test_multiple_battles_create_separate_steal_offers(make_game, run):
    game = make_game({
        "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": _rea(),
                    "2": player_stats("hyd", color="red",
                                      cruiser_parts=["plc", "gas", "hul", "nus", "nud"],
                                      interceptor_parts=["elc", "ioc", "nud"])},
        "board": {
            "101": {"owner": "blue", "sector": 101, "disctile": 0,
                    "player_ships": ["blue-int", "red-cru"]},
            "102": {"owner": "blue", "sector": 102, "disctile": 0,
                    "player_ships": ["blue-int", "red-int"]},
        },
    }, game_id="aeb1")
    game.destroy_ship("red-cru", "101", "blue")
    game.destroy_ship("red-int", "102", "blue")
    channel = FakeChannel("aeb1-actions")
    run(_declared_winner(game, channel, "101"))
    run(_declared_winner(game, channel, "102"))
    state = reload(game)
    offers = state.gamestate["stealOffers"]
    assert set(offers) == {"101-blue", "102-blue"}
    assert set(offers["101-blue"]["parts"]) == {"plc", "gas", "hul", "nus", "nud"}
    assert set(offers["102-blue"]["parts"]) == {"elc", "ioc", "nud"}

    run(Combat.stealPart(state, state.get_player(1), FakeInteraction(channel),
                         player_helper(state, "blue"), "stealPart_101_gas"))
    state = reload(game)
    assert list(state.gamestate["stealOffers"]) == ["102-blue"]
    assert state.get_player(1)["ancient_parts"] == ["gas"]
    # The second battle's offer is still answerable.
    run(Combat.stealPart(state, state.get_player(1), FakeInteraction(channel),
                         player_helper(state, "blue"), "stealPart_102_ioc"))
    state = reload(game)
    assert "stealOffers" not in state.gamestate
    assert state.get_player(1)["ancient_parts"] == ["gas", "ioc"]


# ---- Dreadnought limit, ship stats, trade and setup ----

def _build_options(game, build="none", location="101"):
    view = BuildButtons.buildBuildButtonsView(FakeInteraction(), build, 0, location, View(),
                                              game.get_player(1), game)
    return [child.label.split(" ")[0] for child in view.children
            if (child.custom_id or "").split("_")[1:2] == ["buildShip"]]


def test_dreadnought_stock_limits_and_destroying_returns_it(make_game, run):
    game = make_game({
        "players": {"1": _rea(materials=30)},
        "board": {"101": _tile(owner="blue")},
    })
    player = game.get_player(1)
    assert player["ship_stock"][2] == 1
    assert "Dreadnought" in _build_options(game)
    assert "Dreadnought" not in _build_options(game, "blue-drd")

    player["buildSpendOpen"] = True
    game.update()
    inter = FakeInteraction()
    run(BuildButtons.finishSpendForBuild(game, player, inter,
                                         "finishSpendForBuild_blue-drd_101_24_0_0",
                                         player_helper(game, "blue")))
    state = reload(game)
    assert state.gamestate["board"]["101"]["player_ships"] == ["blue-drd"]
    assert state.get_player(1)["ship_stock"][2] == 0
    assert "Dreadnought" not in _build_options(state)

    state.destroy_ship("blue-drd", "101", "red")
    state = reload(game)
    assert state.get_player(1)["ship_stock"][2] == 1
    assert "Dreadnought" in _build_options(state)

    player = state.get_player(1)
    player["buildSpendOpen"] = True
    state.update()
    run(BuildButtons.finishSpendForBuild(state, player, FakeInteraction(),
                                         "finishSpendForBuild_blue-drd_101_18_0_0",
                                         player_helper(state, "blue")))
    state = reload(game)
    assert state.gamestate["board"]["101"]["player_ships"].count("blue-drd") == 1
    assert state.get_player(1)["ship_stock"][2] == 0


@pytest.mark.parametrize("ship,expected", [
    # hull, energy left, range, computer, initiative (base + Nuclear Drive), cost
    ("interceptor", (0, 0, 1, 0, 4, 3)),
    ("cruiser", (1, 0, 1, 1, 3, 5)),
    ("dread", (2, 2, 1, 1, 2, 5)),
    ("starbase", (2, 1, 0, 1, 5, 3)),
])
def test_reavers_ship_stats(ship, expected):
    rea = FACTIONS["rea"]
    assert [rea[f"base_{s}_speed"] for s in ("interceptor", "cruiser", "dread", "starbase")] == [3, 2, 1, 5]
    assert [rea[f"base_{s}_nrg"] for s in ("interceptor", "cruiser", "dread", "starbase")] == [-1, -1, -1, 2]
    assert rea["dread_parts"].count("nus") == 2
    assert rea["interceptor_parts"] == ["ioc", "nus", "nud", "empty"]
    model = PlayerShip(player_stats("rea"), ship)
    assert (model.hull, model.energy, model.range, model.computer,
            model.speed, model.cost) == expected
    assert model.check_valid_ship()


def test_reavers_trade_science_is_three_for_two_and_other_resources_three_for_one(make_game, run):
    game = make_game({"players": {"1": _rea(science=6, money=0, materials=0)}, "board": {}})
    player = game.get_player(1)
    assert FactionData.trade_ratio_text(player) == "3:1, science 3:2"
    assert FactionData.trade_ratio_text({"name": "Reavers", "trade_value": 3}) == "3:1, science 3:2"

    # Buying science with money or materials still costs 3 per 1.
    buyer = _rea(science=0, money=6, materials=6)
    assert ResearchButtons.getPlayerTotalAvailableScience(buyer, game) == 4

    # Selling science pays 3 science for 2 money/resources.
    run(TurnButtons.tradeAtRatio(game, player, player_helper(game, "blue"), FakeInteraction(),
                                 "tradeAtRatio_science_money"))
    state = reload(game).get_player(1)
    assert (state["science"], state["money"]) == (3, 2)


def test_build_science_trade_and_spend_label_use_three_for_two(make_game, run):
    game = make_game({"players": {"1": _rea(science=5, money=0, materials=0)}, "board": {}},
                     game_id="t1")
    inter = FakeInteraction()
    run(BuildButtons.convertResource(game, game.get_player(1), inter,
                                     "convertResource_int_5_201_0_5_0_0_Science"))
    content = inter.message.edited["content"]
    assert "Science-2" in content and "Resources spent: 2" in content

    # The second material of a 3:2 trade stays with the player when the cost is odd.
    game = make_game({"players": {"1": _rea(science=3, money=0, materials=0)}, "board": {}},
                     game_id="t2")
    inter = FakeInteraction()
    run(BuildButtons.convertResource(game, game.get_player(1), inter,
                                     "convertResource_int_4_201_0_3_0_3_Science"))
    content = inter.message.edited["content"]
    assert "Materials-1" in content and "Science-0" in content
    assert "Resources spent: 4" in content

    view = BuildButtons.buildBuildSpendButtonsView(
        game, FakeInteraction(), game.get_player(1), "int", "4", "101", View(),
        "0", "3", "0", "0")
    assert "Science (3:2)" in [child.label for child in view.children]


def test_reavers_setup_home_and_starting_state(start_game):
    game, _channel = start_game(factions=["rea", "eri"])
    state = reload(game)
    player = state.get_player(1)
    assert player["name"].startswith("Reavers")
    assert player["home_planet"] == "259"
    assert player["military_tech"] == ["stb"]
    assert player["reputation_track"] == ["amb", "mixed", "mixed", "mixed", "rep"]
    assert len(player["reputation_track"]) == 5
    assert player["ship_stock"] == [6, 4, 1, 4]
    assert (player["materials"], player["money"], player["science"]) == (2, 3, 3)
    assert (player["colony_ships"], player["base_colony_ships"]) == (2, 2)
    assert (player["money_pop_cubes"], player["material_pop_cubes"],
            player["science_pop_cubes"]) == (11, 12, 11)
    assert player["tech_track"] == [-7, -5, -4, -3, -2, -1, 0, 0]
    assert (player["cost_interceptor"], player["cost_cruiser"],
            player["cost_dread"], player["cost_starbase"]) == (3, 5, 5, 3)
    tile = state.gamestate["board"]["201"]
    assert tile["sector"] == "259"
    assert tile["player_ships"] == ["blue-int", "blue-int"]
    assert (tile["money_pop"], tile["science_pop"]) == ([1], [1])
    assert (tile["scienceadv_pop"], tile["materialadv_pop"]) == ([0], [0])


def test_reaver_free_move_preserves_queued_continuation(make_game, run):
    game = _move_game(make_game, ships=("blue-cru", "blue-cru", "blue-int"))
    channel = FakeChannel()
    run(MoveButtons.moveTo(game, game.get_player(1), FakeInteraction(channel),
                           "moveTo_101_cruiser_102_1_q1_all", player_helper(game, "blue")))
    menu = buttons(channel)
    assert "FCIDblue_moveQueueContinue_101_cruiser_102_2_1_all" in menu
    assert "FCIDblue_reaverFreeMove_1" in menu

    state = reload(game)
    run(MoveButtons.reaverFreeMove(state, state.get_player(1), FakeInteraction(channel),
                                   player_helper(state, "blue"), "reaverFreeMove_1"))
    state = reload(game)
    stale = FakeInteraction(channel)
    run(MoveButtons.moveTo(state, state.get_player(1), stale, "moveTo_101_cruiser_102_1_q0_all",
                           player_helper(state, "blue")))
    assert any("no longer available" in str(content) for content, _ in stale.followup.sent)
    assert reload(game).gamestate["board"]["102"]["player_ships"].count("blue-cru") == 1

    state = reload(game)
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_0_q0_int", player_helper(state, "blue")))
    after = reload(game)
    assert after.gamestate["board"]["102"]["player_ships"].count("blue-int") == 1
    # The queued second Cruiser activation must survive the free Interceptor move.
    assert "FCIDblue_moveQueueContinue_101_cruiser_102_2_1_all" in buttons(channel)


@pytest.mark.render
def test_player_area_renders_a_kept_stolen_regular_part(make_game, monkeypatch):
    from PIL import Image

    loaded = []

    def fake_image(self, filename):
        loaded.append(filename)
        return Image.new("RGBA", (512, 512), (255, 255, 255, 255))

    def fake_resized(self, filename, size):
        loaded.append(filename)
        return Image.new("RGBA", size, (255, 255, 255, 255))

    monkeypatch.setattr(DrawHelper, "use_image", fake_image)
    monkeypatch.setattr(DrawHelper, "use_resized_image", fake_resized)
    player = _rea(ancient_parts=["gas"])
    game = make_game({"players": {"1": player}, "board": {}})
    image = DrawHelper(game.gamestate).player_area(game.get_player(1))
    assert image.size == (5000, 800)
    assert "images/resources/components/upgrades/gauss_shield.png" in loaded
    assert Reavers.part_name("gas") == "Gauss Shield"
    assert "gas" in PlayerHelper("1", game.get_player(1)).getAvailableShipParts()


def test_pirate_lord_free_only_upgrade_spends_the_action_disc(make_game, press):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    start_discs = reload(game).get_player(1)["influence_discs"]
    press(channel, 1, "FCIDblue_startUpgrade")
    press(channel, 1, "FCIDblue_pirateLordUpgrade_2")
    _pirate_dread_swap(press, channel, 2)
    player = reload(game).get_player(1)
    assert player["dread_parts"][1] == "hul"
    assert player["influence_discs"] == start_discs - 1
    assert player["upgrade_action_counters"] == 1
    assert player["upgradeActionCharged"] is True
    assert player["pirateLordAvailable"] is False


def test_pirate_lord_is_not_offered_on_an_upgrade_reaction(make_game, press):
    game = _pirate_game(make_game)
    game.get_player(1)["passed"] = True
    game.update()
    channel = FakeChannel("aeb1-actions")
    press(channel, 1, "FCIDblue_startUpgrade")
    state = reload(game)
    assert "pirateLordAvailable" not in state.get_player(1)
    assert not any("pirateLordUpgrade" in cid for cid in buttons(channel))


def test_upgrade_slash_command_uses_full_action_count_and_does_not_rearm_pirate_lord(make_game, press, run):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    cog = PlayerCommands(None)
    run(cog.upgrade.callback(cog, FakeInteraction(channel, user_id=1)))
    state = reload(game)
    player = state.get_player(1)
    assert player["pirateLordAvailable"] is True
    assert player["upgradeActionActive"] is True
    assert "FCIDblue_upgradeShip_2_interceptor_dummy" in buttons(channel)
    assert "FCIDblue_pirateLordUpgrade_2" in buttons(channel)

    press(channel, 1, "FCIDblue_pirateLordUpgrade_2")
    _pirate_dread_swap(press, channel, 2)
    discs = reload(game).get_player(1)["influence_discs"]
    run(cog.upgrade.callback(cog, FakeInteraction(channel, user_id=1)))
    state = reload(game)
    assert state.get_player(1)["influence_discs"] == discs
    assert state.get_player(1)["pirateLordAvailable"] is False
    assert not any("pirateLordUpgrade" in cid for cid in buttons(channel))

    reaction_game = _pirate_game(make_game)
    reaction_game.get_player(1)["passed"] = True
    reaction_game.update()
    reaction_channel = FakeChannel("aeb1-actions")
    run(cog.upgrade.callback(cog, FakeInteraction(reaction_channel, user_id=1)))
    state = reload(reaction_game)
    assert "pirateLordAvailable" not in state.get_player(1)
    assert not any("pirateLordUpgrade" in cid for cid in buttons(reaction_channel))
    assert "FCIDblue_upgradeShip_1_interceptor_dummy" in buttons(reaction_channel)


def test_steal_uses_the_effective_ai_variant_from_the_game_flags(make_game, run):
    def aged(flags):
        game = make_game({
            "player_count": 2, "activePlayerColor": ["blue"], **flags,
            "players": {"1": _rea(), "2": player_stats("hyd", color="red")},
            "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                              "player_ships": ["blue-int", "ai-anc"]}},
        }, game_id="aeb1")
        game.destroy_ship("ai-anc", "101", "blue")
        channel = FakeChannel("aeb1-actions")
        run(_declared_winner(game, channel))
        return reload(game).gamestate["stealOffers"]["101-blue"]["parts"]

    assert aged({"advanced_ai": 1}) == ["plc", "elc", "hul", "nud"]
    assert aged({"advanced_ai": 1, "anc_type": "wa"}) == ["ioc", "elc", "hul", "nud"]
    assert Reavers.ai_parts("ancadvx") == ["plc", "elc", "hul", "nud"]


def test_steal_paginates_more_than_one_view_of_parts(make_game, run):
    with open("data/parts.json") as f:
        part_data = json.load(f)
    pool = [part for part in part_data
            if part not in DISCOVERY_PART_IDS and part not in ("empty", "lck", "shp")][:26]
    assert len(pool) == 26
    game = make_game({
        "player_count": 2, "activePlayerColor": ["blue"],
        "players": {"1": _rea(), "2": player_stats("hyd", color="red")},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                          "player_ships": ["blue-int"],
                          "destroyedShips": [{"owner": "red", "kind": "cru", "parts": pool}]}},
    }, game_id="aeb1")
    channel = FakeChannel("aeb1-actions")
    run(_declared_winner(game, channel))
    state = reload(game)
    offer = state.gamestate["stealOffers"]["101-blue"]
    assert offer["parts"] == pool
    first = buttons(channel)
    assert "FCIDblue_stealMore_101_1" in first
    assert sum(cid.startswith("FCIDblue_stealPart_") for cid in first) == 22
    message = channel.message_with("FCIDblue_stealMore_101_1")
    more = FakeInteraction(channel, message=message)
    run(Combat.stealMore(state, state.get_player(1), more, "stealMore_101_1"))
    second = {child.custom_id for child in more.message.edited["view"].children}
    assert "FCIDblue_stealMore_101_0" in second
    assert "FCIDblue_stealDecline_101" in second
    last_part = pool[-1]
    assert f"FCIDblue_stealPart_101_{last_part}" in second
    assert len(second) <= 25
    run(Combat.stealPart(state, state.get_player(1), FakeInteraction(channel),
                         player_helper(state, "blue"), f"stealPart_101_{last_part}"))
    state = reload(game)
    assert state.get_player(1)["ancient_parts"] == [last_part]
    assert "stealOffers" not in state.gamestate


def test_forged_build_spend_cannot_exceed_ship_stock(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _rea(materials=30)},
                      "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                                        "player_ships": []}}},
                     game_id="aeb1")
    player = game.get_player(1)
    player["ship_stock"][2] = 0
    player["buildSpendOpen"] = True
    game.update()
    channel = FakeChannel("aeb1-actions")
    run(BuildButtons.finishSpendForBuild(
        reload(game), reload(game).get_player(1), FakeInteraction(channel),
        "finishSpendForBuild_blue-drd_101_24_0_0", player_helper(game, "blue")))
    state = reload(game)
    assert state.gamestate["board"]["101"]["player_ships"] == []
    assert state.get_player(1)["ship_stock"][2] == 0
    assert any("enough ships in stock" in str(content) for content, _ in channel.sent)


def test_reaver_non_research_payment_credits_two_money_for_three_science(make_game, run):
    game = make_game({"players": {"1": _rea(science=3, money=0)}, "board": {}})
    player = game.get_player(1)
    run(ResearchButtons.payAtRatio(game, player, PlayerHelper("1", player), FakeInteraction(),
                                   "payAtRatio_science_3_money"))
    state = reload(game).get_player(1)
    assert (state["science"], state["money"]) == (0, 2)


def test_stale_reaver_free_button_and_submenu_are_refused(make_game, run):
    game = _move_game(make_game, ships=("blue-cru", "blue-cru", "blue-int"))
    channel = FakeChannel("aeb1-actions")
    state = reload(game)
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           "moveTo_101_cruiser_102_1_q1_all", player_helper(state, "blue")))
    assert "FCIDblue_reaverFreeMove_1" in buttons(channel)
    # Starting the second move activation invalidates the earlier free-move offer.
    state = reload(game)
    run(MoveButtons.startMove(state, state.get_player(1), FakeInteraction(channel),
                              "startMove_2", True))
    state = reload(game)
    assert "reaverFreeMoveContext" not in state.get_player(1)
    stale = FakeInteraction(channel)
    run(MoveButtons.reaverFreeMove(state, state.get_player(1), stale, player_helper(state, "blue"),
                                   "reaverFreeMove_1"))
    assert any("no longer available" in str(content) for content, _ in stale.followup.sent)
    assert "reaverFreeMove" not in reload(game).get_player(1)

    # A stale free-move menu cannot continue once the free move was spent.
    spent = reload(game)
    spent.get_player(1).pop("reaverFreeMove", None)
    spent.update()
    stale_menu = FakeInteraction(channel)
    run(MoveButtons.moveFrom(spent, spent.get_player(1), stale_menu, "moveFrom_101_0_int"))
    assert any("no longer available" in str(content) for content, _ in stale_menu.followup.sent)


def test_reaver_free_move_cannot_be_pressed_twice_and_messages_name_it(make_game, run):
    game = _move_game(make_game, ships=("blue-cru", "blue-int"))
    channel = FakeChannel("aeb1-actions")
    state = reload(game)
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           "moveTo_101_cruiser_102_1_q0_all", player_helper(state, "blue")))
    state = reload(game)
    run(MoveButtons.reaverFreeMove(state, state.get_player(1), FakeInteraction(channel),
                                   player_helper(state, "blue"), "reaverFreeMove_1"))
    offer_messages = [str(content) for content, _ in channel.sent if content]
    assert any("Reaver: moving 1 Interceptor for free" in content for content in offer_messages)
    assert any("Reaver: free Interceptor move" in content for content in offer_messages)

    state = reload(game)
    again = FakeInteraction(channel)
    run(MoveButtons.reaverFreeMove(state, state.get_player(1), again, player_helper(state, "blue"),
                                   "reaverFreeMove_1"))
    assert any("no longer available" in str(content) for content, _ in again.followup.sent)

    state = reload(game)
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           "moveTo_101_interceptor_102_0_q0_int", player_helper(state, "blue")))
    result_messages = [str(content) for content, _ in channel.sent if content]
    assert any("Reaver: moved 1 Interceptor for free" in content for content in result_messages)


def test_passed_move_reaction_wording_says_reaction_and_no_extra_activation(make_game, run):
    game = _move_game(make_game, ships=("blue-cru", "blue-int"), passed=True)
    channel = FakeChannel("aeb1-actions")
    run(MoveButtons.startMove(game, game.get_player(1), FakeInteraction(channel), "startMove", True))
    assert any("Move reaction to move" in str(content) for content, _ in channel.sent if content)
    state = reload(game)
    run(MoveButtons.moveTo(state, state.get_player(1), FakeInteraction(channel),
                           "moveTo_101_cruiser_102_1_q0_all", player_helper(state, "blue")))
    content = channel.sent[-1][0]
    assert "finish the action" in content
    assert "additional ship" not in content


def test_stealable_normalises_the_old_iot_exile_part_id():
    assert Reavers.stealable(["iot_exile", "iotexile", "hul"]) == ["iotexile", "hul"]


def test_malformed_build_spend_button_is_rejected_without_crashing(make_game, run):
    game = make_game({"player_count": 1, "players": {"1": _rea(materials=10)},
                      "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0,
                                        "player_ships": []}}})
    channel = FakeChannel()
    run(BuildButtons.finishSpendForBuild(reload(game), reload(game).get_player(1),
                                         FakeInteraction(channel), "finishSpendForBuild_none_101_0_0_0",
                                         player_helper(game, "blue")))
    assert any("no longer valid" in str(content) for content, _ in channel.sent)
    assert reload(game).gamestate["board"]["101"]["player_ships"] == []


def test_forged_or_stale_pirate_lord_part_buttons_are_refused_immediately(make_game, press, run):
    game = _pirate_game(make_game)
    channel = FakeChannel("aeb1-actions")
    press(channel, 1, "FCIDblue_startUpgrade")
    press(channel, 1, "FCIDblue_pirateLordUpgrade_2")

    inter = press(channel, 1, "FCIDblue_selectOldPart_2_interceptor_ioc_pirate_0")
    assert any("Pirate-Lord free upgrade is not available" in str(content)
               for content, _ in inter.followup.sent)
    assert not any("chooseUpgrade" in cid for cid in buttons(channel))

    _pirate_dread_swap(press, channel, 2)
    # After the swap, the old slot id (Ion Cannon on slot 1) is stale.
    state = reload(game)
    state.get_player(1)["pirateLordAvailable"] = True
    state.update()
    stale = FakeInteraction(channel)
    run(UpgradeButtons.selectOldPart(state, state.get_player(1), stale,
                                     "selectOldPart_2_dread_ioc_pirate_1", player_helper(state, "blue")))
    assert any("ship slot has changed" in str(content) for content, _ in stale.followup.sent)
