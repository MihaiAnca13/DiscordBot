"""Dwarves' Salvagers and Miners helpers."""


def combat_phase_over(game):
    """The Combat Phase is finished and its mandatory answers are resolved."""
    return not combat_phase_blockers(game)


def combat_phase_blockers(game):
    """Name the outstanding steps so a Dwarf knows who or what to wait for."""
    from helpers.CombatHelper import Combat
    if not game.is_everyone_passed():
        return ["All players must pass."]
    blockers = []
    for _, pos in Combat.findTilesInConflict(game):
        blockers.append(f"Resolve the battle in {game.get_tile_label(pos)}.")
    for pos in game.gamestate.get("influenceOffers", {}):
        blockers.append(f"Place or decline the influence disc in {game.get_tile_label(pos)}.")
    if game.gamestate.get("stealOffers"):
        blockers.append("Answer or decline the Reaver Steal offers.")
    for pos in Combat.pendingDiscoveryClaims(game):
        player = game.getPlayerObjectFromColor(Combat.discoveryClaimant(game, pos))
        blockers.append(f"{player['player_name']} must claim the Discovery Tile in {game.get_tile_label(pos)}.")
    for pos, color in game.gamestate.get("pendingDiscoveryResolutions", {}).items():
        player = game.getPlayerObjectFromColor(color)
        blockers.append(f"{player['player_name']} must resolve the Discovery Tile from {game.get_tile_label(pos)}.")
    if game.gamestate.get("pendingDiscChoices"):
        blockers.append("The Atlantians must finish choosing their Discovery Tiles.")
    if any(not offer.get("answered") for offer in game.gamestate.get("reputationOffers", {}).values()):
        blockers.append("Finish the reputation choices.")
    for color in game.gamestate.get("peopleToCheckWith", []):
        player = game.getPlayerObjectFromColor(color)
        blockers.append(f"{player['player_name']} must press Ready for Upkeep.")
    return blockers


def salvagers_sectors(game, player):
    """Owned sectors this Dwarf acquired by exploring or battle this round, ready for the bonus build."""
    if not combat_phase_over(game):
        return []
    owned = set(game.get_owned_tiles(player))
    return [pos for pos in player.get("salvagersSectors", [])
            if pos in owned and game.gamestate["board"].get(pos, {}).get("owner") == player["color"]]
