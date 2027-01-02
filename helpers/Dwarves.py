"""Dwarves' Salvagers and Miners helpers."""


def is_combat_resolved(game):
    """Use the same timing window as the Hive's Harvest."""
    from helpers.CombatHelper import Combat
    return Combat.canUsePostCombatAbilities(game)


def salvagers_sectors(game, player):
    """Owned sectors this Dwarf acquired by exploring or battle this round, ready for the bonus build."""
    if not is_combat_resolved(game):
        return []
    owned = set(game.get_owned_tiles(player))
    return [pos for pos in player.get("salvagersSectors", [])
            if pos in owned and game.gamestate["board"].get(pos, {}).get("owner") == player["color"]]
