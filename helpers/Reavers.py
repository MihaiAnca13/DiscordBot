"""Reavers' Steal: a non-Ancient ship part copied from a destroyed ship."""
import json

from helpers.PlayerHelper import DISCOVERY_PART_IDS

WEAPON_BY_DIE = {"yellow": "ioc", "orange": "plc", "blue": "socan", "red": "anc"}
MISSILE_BY_DIE = {"yellow": "flm", "orange": "plm"}
SHIP_KEYS = {"int": "interceptor", "cru": "cruiser", "drd": "dread", "sb": "starbase"}


def _part_names():
    with open("data/parts.json") as f:
        return json.load(f)


def stealable(parts):
    """Unique non-Ancient ship parts from a destroyed ship's blueprint."""
    if not parts:
        return []
    known = _part_names()
    out = []
    for part in parts:
        part = "iotexile" if part == "iot_exile" else part
        if (part in known and part not in DISCOVERY_PART_IDS
                and part not in ("empty", "lck", "shp") and part not in out):
            out.append(part)
    return out


def ai_parts(kind, advanced=False, worldsafar=False):
    """The standard ship parts behind an Ancient/Guardian/GCDS stat line."""
    raw = kind.removeprefix("ai-")
    advanced = advanced or "adv" in raw
    worldsafar = worldsafar or "wa" in raw
    raw = raw.replace("adv", "").replace("wa", "")
    base = "gcds" if raw.startswith("gcds") else raw[:3]
    if base not in ("anc", "grd", "gcds"):
        return []
    suffix = "adv" if advanced else "wa" if worldsafar else ""
    with open("data/AI_ships.json") as f:
        ai_ships = json.load(f)
    stats = ai_ships.get(f"ai-{base}{suffix}") or ai_ships.get(f"ai-{base}")
    if not stats:
        return []
    parts = [WEAPON_BY_DIE.get(die) for die in stats.get("dice", [])]
    parts += [MISSILE_BY_DIE.get(die) for die in stats.get("missile", [])]
    if stats.get("computer", 0) > 0:
        parts.append("elc")
    if stats.get("hull", 0) > 0:
        parts.append("hul")
    if stats.get("shield", 0) > 0:
        parts.append("gas")
    if stats.get("speed", 0) > 0:
        parts.append("nud")
    return [part for part in parts if part]


def ai_parts_for(game, kind):
    """Resolve the AI variant the game is actually using for this ship class."""
    if kind.endswith("adv") or kind.endswith("wa"):
        return ai_parts(kind)
    base = "gcds" if kind.startswith("gcds") else kind[:3]
    override = game.gamestate.get(f"{base}_type")
    if override:
        return ai_parts(kind, advanced="adv" in override, worldsafar="wa" in override)
    return ai_parts(kind, advanced=bool(game.gamestate.get("advanced_ai")),
                    worldsafar=bool(game.gamestate.get("wa_ai")))


def steal_choices(destroyed_ships):
    """All unique non-Ancient parts offered by one battle's destroyed ships."""
    choices = []
    for entry in destroyed_ships:
        parts = entry.get("parts")
        if parts is None:
            parts = ai_parts(entry.get("kind", ""))
        for part in stealable(parts):
            if part not in choices:
                choices.append(part)
    return choices


def part_name(part):
    return _part_names().get(part, {}).get("name", part)


SHIP_DISPLAY = {"int": "Interceptor", "cru": "Cruiser", "drd": "Dreadnought", "sb": "Starbase"}
AI_DISPLAY = {"anc": "Ancient", "grd": "Guardian", "gcds": "GCDS"}


def source_label(game, entry):
    """The destroyed ship as players read it: owner + class, or Ancient/Guardian/GCDS."""
    kind = str(entry.get("kind", ""))
    owner = entry.get("owner")
    if owner == "ai" or kind.startswith("ai-"):
        base = kind.replace("ai-", "").replace("adv", "").replace("wa", "")
        return AI_DISPLAY.get(base, base or "AI ship")
    player = game.getPlayerObjectFromColor(owner)
    owner_name = (player or {}).get("name", str(owner or "unknown player"))
    return f"{owner_name} {SHIP_DISPLAY.get(kind, kind or 'ship')}"


def destroyed_descriptions(game, destroyed_ships):
    """Part -> first destroyed source label, and the unique labels that offered parts."""
    sources, labels = {}, []
    for entry in destroyed_ships:
        parts = entry.get("parts")
        if parts is None:
            parts = ai_parts(entry.get("kind", ""))
        parts = stealable(parts)
        if not parts:
            continue
        label = source_label(game, entry)
        if label not in labels:
            labels.append(label)
        for part in parts:
            sources.setdefault(part, label)
    return sources, labels
