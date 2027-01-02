"""An Ancient Cruiser claimed after the battles starts no fight until the next round."""
import itertools

from helpers.CombatHelper import Combat
from tests.fakes import buttons, reload

P1, P2 = 1, 2


def _ids(channel):
    return [c.custom_id for _, kw in channel.sent for c in getattr(kw.get("view"), "children", [])]


def _in_conflict(game):
    return [pos for _, pos in Combat.findTilesInConflict(reload(game))]


def _draco_sector(game):
    """Red (Draco) controls a populated Ancient sector; its Discovery Tile is an Ancient Cruiser."""
    game.add_tile("202", 0, "101")
    game.add_control("red", "202")
    game.gamestate["board"]["202"]["money_pop"] = [1]
    game.gamestate["board"]["202"]["player_ships"] += ["blue-drd", "blue-drd"]
    game.gamestate["discTiles"].append("cru")
    game.update()


def test_cruiser_claimed_after_battles_fights_next_round(start_game, press, no_random):
    game, ch = start_game(factions=["eri", "dra"])
    _draco_sector(game)

    press(ch, P1, "FCIDblue_passForRound")
    press(ch, P2, "FCIDred_passForRound")
    assert _in_conflict(game) == ["202"]  # a real, unfinished battle
    n = len(ch.sent)
    press(ch, P1, "runUpkeep")
    assert "still in conflict" in ch.sent[n][0]

    no_random(itertools.repeat(6))
    thread, = ch.threads
    for _ in range(10):
        roll = next((cid for cid in buttons(thread) if "rollDice_" in cid and "_1000" not in cid), None)
        if roll is None:
            break
        press(thread, P1, roll)
    for cid in _ids(thread):
        if "_dontDrawReputation_" in cid:
            press(thread, P1, cid)

    press(ch, P1, "readyForUpkeep")
    press(ch, P2, "readyForUpkeep")
    press(ch, P1, "runUpkeep")
    press(ch, P2, "FCIDred_exploreDiscoveryTile_202_deleteMsg")
    press(ch, P2, "FCIDred_usedDiscForAbility_cru_202")
    assert reload(game).gamestate["board"]["202"]["player_ships"] == ["red-cru", "blue-drd", "blue-drd"]
    assert _in_conflict(game) == []

    press(ch, P1, "runUpkeep")
    assert reload(game).gamestate["roundNum"] == 2
    assert _in_conflict(game) == ["202"]


def test_cruiser_claimed_in_action_phase_fights_this_round(start_game, press, run):
    game, ch = start_game(factions=["eri", "dra"])
    _draco_sector(game)
    game.gamestate["board"]["202"]["player_ships"].remove("ai-anc")
    game.update()

    run(Combat.settleDiscoveryTiles(reload(game), ch))
    press(ch, P2, "FCIDred_exploreDiscoveryTile_202_deleteMsg")
    press(ch, P2, "FCIDred_usedDiscForAbility_cru_202")
    assert _in_conflict(game) == ["202"]
