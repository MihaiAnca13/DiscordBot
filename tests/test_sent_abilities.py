"""The Sentinels: Mobile Monasteries and Favour of the Fates."""
import pytest

from Buttons.Upgrade import UpgradeButtons
from helpers.CombatHelper import Combat
from tests.fakes import (FakeInteraction, POS, buttons, offered_ids, player_helper, player_stats,
                         reload)


@pytest.fixture
def monastery(start_game):
    """The Sentinels at 201 with an owned neighbour 301 and an unowned neighbour 302."""
    game, channel = start_game(factions=["sent", "eri"])
    game.add_tile("301", 0, "102", "blue")
    game.add_tile("302", 0, "103")
    return game, channel


def destinations(channel, ship):
    return {cid.split("_")[4] for cid in buttons(channel) if cid.startswith(f"FCIDblue_moveTo_201_{ship}_")}


@pytest.mark.parametrize("ship, expected", [("starbase", {"301"}), ("cruiser", {"301", "302"})])
def test_only_the_starbase_is_kept_to_controlled_sectors(monastery, press, ship, expected):
    game, channel = monastery
    game.gamestate["board"]["201"]["player_ships"].append("blue-cru")
    game.update()
    press(channel, 1, "FCIDblue_startMove")
    press(channel, 1, "FCIDblue_moveFrom_201_1")
    press(channel, 1, f"FCIDblue_moveThisShip_201_{ship}_1_all")
    assert destinations(channel, ship) == expected


def test_a_starbase_in_a_sector_you_do_not_control_cannot_move(monastery, press):
    game, channel = monastery
    game.gamestate["board"]["201"]["owner"] = 0
    game.update()
    press(channel, 1, "FCIDblue_startMove")
    press(channel, 1, "FCIDblue_moveFrom_201_1")
    press(channel, 1, "FCIDblue_moveThisShip_201_starbase_1_all")
    assert destinations(channel, "starbase") == set()


def test_a_react_move_adds_one_starbase_only_activation(monastery, press):
    game, channel = monastery
    game.gamestate["board"]["201"]["player_ships"].append("blue-cru")
    game.get_player(1)["passed"] = True
    game.update()
    press(channel, 1, "FCIDblue_startMove")
    press(channel, 1, "FCIDblue_moveFrom_201_1")
    press(channel, 1, "FCIDblue_moveThisShip_201_cruiser_1_all")
    press(channel, 1, "FCIDblue_moveTo_201_cruiser_302_1_q0_all")
    assert "FCIDblue_startMove_2_sb" in buttons(channel)
    assert not any(cid.startswith("FCIDblue_startMove_") and not cid.endswith("_sb") for cid in buttons(channel))

    press(channel, 1, "FCIDblue_startMove_2_sb")
    press(channel, 1, "FCIDblue_moveFrom_201_2_sb")
    assert [label for label in buttons(channel).values() if "Range" in label] == ["Starbase (Range: 1)"]
    press(channel, 1, "FCIDblue_moveThisShip_201_starbase_2_sb")
    press(channel, 1, "FCIDblue_moveTo_201_starbase_301_2_q0_sb")
    state = reload(game)
    assert "blue-sb" in state.gamestate["board"]["301"]["player_ships"]
    assert not any(cid.startswith("FCIDblue_startMove") for cid in buttons(channel))
    assert state.get_player(1)["move_action_counters"] == 1  # one disc for the whole react


def test_other_factions_get_no_react_bonus(start_game, press):
    game, channel = start_game(factions=["tur", "eri"])
    game.add_tile("301", 0, "102", "blue")
    game.get_player(1)["passed"] = True
    game.update()
    press(channel, 1, "FCIDblue_startMove")
    press(channel, 1, "FCIDblue_moveFrom_201_1")
    press(channel, 1, "FCIDblue_moveThisShip_201_starbase_1_all")
    press(channel, 1, "FCIDblue_moveTo_201_starbase_301_1_q0_all")
    assert "FCIDblue_startMove_2_sb" not in buttons(channel)


@pytest.mark.parametrize("faction, second, allowed", [
    ("sent", "Starbase", True), ("sent", "Cruiser", False), ("tur", "Starbase", False)])
def test_a_react_build_adds_one_starbase_unit(start_game, press, faction, second, allowed):
    game, channel = start_game(factions=[faction, "eri"])
    game.get_player(1)["passed"] = True
    game.update()
    first = press(channel, 1, "FCIDblue_buildShip_none_0_201_Interceptor")
    assert "Total cost so far of 3" in first.message.edited["content"]
    inter = press(channel, 1, f"FCIDblue_buildShip_blue-int_3_201_{second}")
    assert ("Total cost so far" in inter.message.edited["content"]) == allowed


def test_a_react_build_never_takes_a_third_unit(start_game, press):
    game, channel = start_game(factions=["sent", "eri"])
    game.get_player(1)["passed"] = True
    game.update()
    third = press(channel, 1, "FCIDblue_buildShip_blue-int;blue-sb_6_201_Starbase")
    assert "cannot build any more" in third.message.edited["content"]


def test_a_react_upgrade_adds_one_starbase_only_activation(start_game, run):
    game, channel = start_game(factions=["sent", "eri"])
    game.get_player(1)["passed"] = True
    game.update()
    state = reload(game)
    run(UpgradeButtons.chooseUpgrade(state, state.get_player(1), FakeInteraction(channel),
                                    "chooseUpgrade_2_interceptor_empty_hul_3_dummy",
                                    player_helper(state, "blue")))
    assert [label for cid, label in buttons(channel).items() if "upgradeShip" in cid] == ["Starbase"]
    state = reload(game)
    run(UpgradeButtons.chooseUpgrade(state, state.get_player(1), FakeInteraction(channel),
                                    "chooseUpgrade_1_starbase_empty_hul_3_dummy",
                                    player_helper(state, "blue")))
    assert not any("upgradeShip" in cid for cid in buttons(channel))


def test_other_factions_react_upgrade_stays_a_single_activation(start_game, run):
    game, channel = start_game(factions=["tur", "eri"])
    game.get_player(1)["passed"] = True
    game.update()
    state = reload(game)
    run(UpgradeButtons.chooseUpgrade(state, state.get_player(1), FakeInteraction(channel),
                                    "chooseUpgrade_2_cruiser_empty_hul_1_dummy",
                                    player_helper(state, "blue")))
    assert not any("upgradeShip" in cid for cid in buttons(channel))


def fates_game(make_game, no_random, rolls, ships=("blue-int",), faction="sent", extra=None):
    blue = player_stats(faction, color="blue", interceptor_parts=["ioc", "hul"], base_interceptor_speed=4,
                        colony_ships=3)
    red = player_stats("hyd", color="red", interceptor_parts=["ioc", "hul"], base_interceptor_speed=4)
    tile = {"owner": 0, "sector": 101, "disctile": 0, "player_ships": [*ships, "red-int"],
            "attacker": "blue", "defender": "red", "combatants": ["blue", "red"]}
    tile.update(extra or {})
    game = make_game({"advanced_ai": 0, "wa_ai": 0, "player_count": 2, "rift_cannon": 1,
                      "players": {"1": blue, "2": red}, "board": {POS: tile}})
    no_random(rolls)
    return game


def roll(game, run, inter=None):
    inter = inter or FakeInteraction()
    run(Combat.rollDice(game, f"rollDice_{POS}_blue_4_deleteMsg", inter))
    return inter


def test_a_missed_die_is_offered_one_free_reroll(make_game, no_random, quiet_combat, run):
    game = fates_game(make_game, no_random, [2, 6])
    inter = roll(game, run)
    pending = game.gamestate["board"][POS]["lyraRerollPending"]
    assert len(pending) == 1 and next(iter(pending.values()))["fates"]

    run(Combat.resolveLyraReroll(game, inter, POS, next(iter(pending))))

    board = game.gamestate["board"][POS]
    assert board["damage_tracker"]["red-int"] == 1
    assert board["fatesUsed"] == {"blue": "1"}
    assert game.getPlayerObjectFromColor("blue")["colony_ships"] == 3  # unlike Lyra, it costs nothing


def test_one_reroll_per_round_voids_the_other_prompts(make_game, no_random, quiet_combat, run):
    game = fates_game(make_game, no_random, [2, 2, 2], ships=("blue-int", "blue-int"))
    inter = roll(game, run)
    pending = game.gamestate["board"][POS]["lyraRerollPending"]
    first, second = list(pending)

    run(Combat.resolveLyraReroll(game, inter, POS, first))

    assert not game.gamestate["board"][POS]["lyraRerollPending"]
    run(Combat.resolveLyraReroll(game, inter, POS, second))
    assert "already resolved" in inter.followup.sent[-1][0]


def test_the_reroll_comes_back_next_round_and_in_the_missile_round(make_game, no_random, quiet_combat, run):
    used = {"fatesUsed": {"blue": "1"}, "engagementRound": 1}
    game = fates_game(make_game, no_random, [2], extra=used)
    roll(game, run)
    assert not game.gamestate["board"][POS].get("lyraRerollPending")

    game = fates_game(make_game, no_random, [2], extra={**used, "engagementRound": 2})
    roll(game, run)
    assert game.gamestate["board"][POS]["lyraRerollPending"]
    assert Combat.fatesRound({"engagementRound": 4}, 99 + 2) == "missile"
    assert Combat.fatesRound({"engagementRound": 4}, 2) == "4"


def test_only_the_sentinels_get_the_free_reroll(make_game, no_random, quiet_combat, run):
    game = fates_game(make_game, no_random, [2], faction="hyd")
    roll(game, run)
    assert not game.gamestate["board"][POS].get("lyraRerollPending")


def test_bombing_is_not_a_round(make_game, no_random, quiet_combat, run):
    game = fates_game(make_game, no_random, [2])
    assert not Combat.fatesAvailable(game, POS, "blue", 1000)
    assert Combat.fatesAvailable(game, POS, "blue", 4)
