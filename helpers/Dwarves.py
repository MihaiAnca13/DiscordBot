"""Dwarves' Salvagers and Miners helpers."""


def combat_phase_over(game):
    """The Combat Phase is finished and its remaining answers are resolved."""
    from helpers.CombatHelper import Combat
    if not game.is_everyone_passed():
        return False
    if (Combat.findTilesInConflict(game) or Combat.findTilesInContention(game)
            or Combat.findUnownedTilesToTakeOver(game)):
        return False
    if game.gamestate.get("influenceOffers") or game.gamestate.get("stealOffers"):
        return False
    if (game.gamestate.get("pendingDiscoveryResolutions") or game.gamestate.get("peopleToCheckWith")
            or Combat.pendingDiscoveryClaims(game)):
        return False
    return True


def salvagers_sectors(game, player):
    """Owned sectors this Dwarf acquired by exploring or battle this round, ready for the bonus build."""
    if not combat_phase_over(game):
        return []
    owned = set(game.get_owned_tiles(player))
    return [pos for pos in player.get("salvagersSectors", [])
            if pos in owned and game.gamestate["board"].get(pos, {}).get("owner") == player["color"]]
