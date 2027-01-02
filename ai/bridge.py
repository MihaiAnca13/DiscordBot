"""Lockstep bridge between the bot's game JSON and the C++ Eclipse engine (az/serve.cc).

Seats "1".."4" are C++ players 0..3. Anything without a known C++ counterpart raises.
"""
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from helpers import FactionData
from helpers.ShipHelper import PlayerShip, ship_damage_slots

CXX = Path(os.environ.get("ECLIPSE_CXX", Path(__file__).resolve().parents[2] / "open_spiel_eclipse"))
ENGINE = CXX / "open_spiel/games/eclipse"


def norm(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _source(name):
    return (ENGINE / name).read_text()


# Names, bit positions and tile slots come from the C++ headers, so they cannot drift.
_tech_h = _source("tech.h")
CXX_TECHS = re.findall(r'\{ TechBit::\w+,\s*"([^"]+)"', _tech_h)  # table index i is bit i+1
CXX_PARTS = ["None"] + re.findall(r'\{ ShipPartId::\w+,\s*"([^"]+)"', _tech_h)
SECTORS = {int(i): (kind, int(mask, 2), re.findall(r"PlanetType::(\w+)", slots))
           for i, kind, mask, slots in re.findall(
               r'\{ "[^"]*", (\d+), SectorType::(\w+), \d+, 0b([01]+), \w+, \w+, \{(.*?)\}, \d+,',
               _source("sectors.h"))}
SECTORS[390] = ("WARP", 0, [])  # the Exploded Supernova, written without a 0b mask
RINGS = {kind: [i for i, s in SECTORS.items() if s[0] == kind] for kind in ("INNER", "MIDDLE", "OUTER")}

PRODUCTION = [int(n) for n in re.search(r"POPULATION_PRODUCTION_TABLE\[\] = \{(.*?)\}",
                                       _source("state.h"))[1].split(",")]
with open("data/techs.json") as f:
    BOT_TECHS = json.load(f)
with open("data/parts.json") as f:
    BOT_PARTS = json.load(f)
with open("data/discoverytiles.json") as f:  # ship buttons of a tile's part carry its code
    TILE_PARTS = "|".join(tile["part"] for tile in json.load(f).values() if tile["part"])
with open("data/factions.json") as f:
    FACTIONS = json.load(f)

_CXX_TECH_INDEX = {norm(n): i for i, n in enumerate(CXX_TECHS)}
_CXX_PART_INDEX = {norm(n): i for i, n in enumerate(CXX_PARTS)}

# Official factions and their double-sided board; two factions on one board never share a game.
BOARDS = {name: int(board) for name, board in
          re.findall(r'\{"([A-Z][^"]+)",.*?\}\}, (\d+)\},', _source("species.h"), re.S)}
# Influence discs a Species Board starts short of (species.h: home sector, then penalty).
PENALTY = {name: int(penalty) for name, penalty in
           re.findall(r'\{"([A-Z][^"]+)", \{[^}]*\}, \{[^}]*\}, \d+, (\d+),', _source("species.h"))}
# C++ calls the Directorate by its old catch-all name.
SPECIES = {f["name"]: {"Terran Directorate": "Terran Factions"}.get(f["name"], f["name"])
           for f in FACTIONS.values() if not f.get("community")}
DISCOVERY = {  # bot tile id -> DiscoveryBit number
    "mon": 1, "orb": 2, "tec": 3, "cru": 4, "mus": 5, "anm": 6, "axc": 7, "cod": 8, "fls": 9, "hyg": 10,
    "ins": 11, "iod": 12, "iom": 13, "iot": 14, "jud": 15, "mos": 16, "nod": 17, "plt": 18, "shh": 19,
    "socha": 20, "som": 21, "ricon": 22, "mix": 23, "all": 24, "mat": 25, "sci": 26, "mog": 27, "rep": 28,
    "art": 29, "wap": 30}
MINOR = ["Point Per Reputation Tile", "Dreadnought Discount", "Point Per Ambassador", "Orbital Discount",
         "Three Points", "Monolith Discount", "Population Cube", "Tech Discount", "Cruiser Discount"]
CXX_MINOR = ("Reputation Savants", "Dreadnought Allies", "Ambassador Glyphs", "Orbital Architects", "Neutron Star Cult", "Monolith Patrons", "Populous Traders", "Quantum Sages", "Cruiser Cartel")  # same order, C++ names
SHIPS = ["interceptor", "cruiser", "dread", "starbase"]
UNIT_TYPES = {"int": "Interceptor", "cru": "Cruiser", "drd": "Dreadnought", "sb": "Starbase",
              "anc": "Ancient", "grd": "Guardian", "gcds": "GCDS"}
SHIP_ABBREVIATIONS = {kind: short for short, kind in UNIT_TYPES.items()}
DICE = ["yellow", "orange", "blue", "red", "pink"]
TRACKS = {"MONEY": "money", "SCIENCE": "science", "MATERIALS": "material"}
PLANETS = {"MONEY": "money", "SCIENCE": "science", "MATERIALS": "material", "ADV_MONEY": "moneyadv",
           "ADV_SCIENCE": "scienceadv", "ADV_MATERIALS": "materialadv", "ANY": "neutral",
           "ADV_ANY": "neutraladv", "ORBITAL": "orbital"}


DISCS = int(re.search(r"total_influence_discs = (\d+)", _source("state.h"))[1])


def tech_index(bot_id):
    return _CXX_TECH_INDEX[norm(BOT_TECHS[bot_id.removesuffix("mod")]["name"])]  # modded tech, same C++ tech


def tech_bit(bot_id):
    if bot_id == "clo":
        bot_id = "cld"
    return 1 << (tech_index(bot_id) + 1)


def part_name(bot_id):
    return "None" if bot_id == "empty" else CXX_PARTS[_CXX_PART_INDEX[norm(BOT_PARTS[bot_id.removesuffix("mod")]["name"])]]


# ---------------------------------------------------------------- geometry

def _positions():
    """Bot board position -> axial (q, r). Adjacency slot i (clockwise from north) is C++ direction 1-i."""
    directions = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]
    adjacent = dict(line.strip().split("=") for line in Path("data/tileAdjacencies.properties").read_text()
                    .splitlines() if "=" in line)
    found, queue = {"000": (0, 0)}, ["000"]
    for position in queue:
        q, r = found[position]
        for slot, other in enumerate(adjacent.get(position, "").split(",")):
            dq, dr = directions[(1 - slot) % 6]
            if other in adjacent and other not in found and max(abs(q + dq), abs(r + dr)) <= 7:
                found[other] = (q + dq, r + dr)
                queue.append(other)
    return found


POSITIONS = _positions()
BY_COORD = {coord: position for position, coord in POSITIONS.items()}


def rotation_of(orientation):
    return (int(orientation) // 60 + 2) % 6


def orientation_of(rotation):
    return (rotation - 2) % 6 * 60


def wormholes(sector_id, rotation):
    mask = SECTORS[sector_id][1]
    return (mask << rotation | mask >> (6 - rotation)) & 0x3F


# ---------------------------------------------------------------- export

def seat_of(gamestate, color):
    return next(int(seat) - 1 for seat, p in gamestate["players"].items() if p["color"] == color)


def _stats(player, ship, parts):
    """(base_stats, total_stats) of one blueprint."""
    built = PlayerShip({**player, f"{ship}_parts": parts}, ship)
    base = {"initiative": player[f"base_{ship}_speed"], "computer": player[f"base_{ship}_comp"],
            "shield": player.get(f"base_{ship}_shield", 0), "energy_net": player[f"base_{ship}_nrg"],
            "hull": player.get(f"base_{ship}_hull", 0), "movement": 0, "cannons": [0] * 5, "missiles": [0] * 5}
    total = {"initiative": built.speed, "computer": built.computer, "shield": built.shield,
             "energy_net": built.energy, "hull": built.hull, "movement": built.range,
             "cannons": [built.dice.count(c) for c in DICE], "missiles": [built.missile.count(c) for c in DICE]}
    return base, total


def _blueprints(player, templates, community):
    """`templates` are the engine's new-game blueprints: they know the printed parts."""
    blueprints = []
    for ship in SHIPS:
        if ship == "starbase" and "orb_parts" in player:  # the Exiles' fourth blueprint is the Orbital's
            ship = "orb"
        parts = player[f"{ship}_parts"]
        base, total = _stats(player, ship, parts)
        slots = [part_name(p) for p in parts if p != "mus"]  # the Muon Source sits outside the grid
        printed = [part_name(p) for p in player.get(f"old_{ship}_parts", parts) if p != "mus"]  # saved at the first upgrade
        blueprints.append({**templates[len(blueprints)], "slots": slots + ["None"] * (8 - len(slots)),
                           "printed": printed + ["None"] * (8 - len(printed)),
                           "capacity": len(slots), "community": community, "muon": "mus" in parts, "base_stats": base,
                           "total_stats": total})
    return blueprints


def _reputation(gamestate, player):
    printed = next(f for f in FACTIONS.values() if f["name"] == player["name"])["reputation_track"]
    rep_only = FactionData.of(player).get("reputation_only_slots", [])
    slots = []
    for index, tile in enumerate(player["reputation_track"]):
        kind = "rep_only" if index in rep_only else {
            "amb": "ambassador_only", "mixed": "ambassador_or_rep"}[printed[index]]
        slot = {"kind": kind, "holds_ambassador": False, "rep_value": "None", "ambassador_from": 255,
                "pending_track_choice": False}
        if isinstance(tile, int):
            slot["rep_value"] = ["One", "Two", "Three", "Four"][tile - 1]
        elif tile not in ("amb", "mixed", "rep"):
            color = tile.split("-")[-1]
            if "minor" not in tile:
                slot.update(holds_ambassador=True, ambassador_from=seat_of(gamestate, color))
            else:
                slot["holds_ambassador"] = True
        slots.append(slot)
    return slots


def _player(gamestate, seat, base):
    player = gamestate["players"][str(seat + 1)]
    species = SPECIES[player["name"]]
    techs = {track: sum(tech_bit(t) for t in player[f"{track}_tech"]) for track in ("military", "grid", "nano")}
    sectors = len(player["owned_tiles"])
    actions = sum(player.get(f"{a}_action_counters", 0)
                  for a in ("influence", "build", "move", "upgrade", "explore", "research"))
    # C++ derives the discs left on the track; extra_influence_discs carries the difference.
    extra = player["influence_discs"] + sectors + actions + PENALTY[species] - DISCS
    if not 0 <= extra < 256:
        raise ValueError(f"seat {seat + 1}: influence discs do not fit C++ (extra={extra})")
    graveyard = Counter(cube.split("_")[0] for cube in player.get("graveYard", []))
    return {
        **base, "home_sector": int(player["home_planet"]),  # base: C++-only fields
        "orbital_pending": False, "pending_wild": 0, "pending_discoveries": [],  # the bot settles these at once
        "id": seat, "score": 0, "species_id": species, "is_ai": False, "has_passed": bool(player["passed"]),
        "disks_on_sectors": sectors, "disks_on_actions": actions, "disks_on_reactions": 0,
        "resources": {"gold": player["money"], "science": player["science"], "materials": player["materials"],
                      "gold_prod": max(player["money_pop_cubes"] - 1, 0), "science_prod": max(player["science_pop_cubes"] - 1, 0),
                      "materials_prod": max(player["material_pop_cubes"] - 1, 0)},
        "colony_ships_total": player["base_colony_ships"], "colony_ships_available": player["colony_ships"],
        "orbitals": 0, "monoliths": 0, "blueprints": _blueprints(player, base["blueprints"], bool(gamestate.get("community_parts"))),
        "reputation_track": _reputation(gamestate, player), "trade_rate": player["trade_value"],
        "extra_influence_discs": extra, "graveyard_counts": [graveyard["money"] + graveyard["neutral"] + graveyard["orbital"],
                             graveyard["science"], graveyard["material"]],
        "graveyard_gray": graveyard["neutral"], "graveyard_orbital": graveyard["orbital"], "eliminated": bool(player.get("eliminated")),
        "vp_at_elimination": -1, "researched_techs_military": techs["military"],
        "researched_techs_grid": techs["grid"], "researched_techs_nano": techs["nano"],
        "ambassador_tiles_held": 0, "ambassador_tiles_pending_return": 0, "traitor_held": bool(player.get("traitor")),
        "discovery_vp_tiles_kept": player.get("disc_tiles_for_points", 0),
        "shrines_placed": sum(1 << i for i, stored in enumerate(player.get("shrine_in_storage", [])) if not stored),
        "parts_inventory": [part_name(p) for p in player["ancient_parts"]], "warp_portal_eligible": False,
        "owned_minor_species": [MINOR.index(tile.split("-minor-")[1]) for tile in player["reputation_track"]
                                if "-minor-" in str(tile)], "pending_artifact_key_chunks": 0}


def _sector(gamestate, tile, position):
    sector_id = 390 if tile["sector"] == "supernovaExploded" else int(tile["sector"])
    if "nebula_parent" in tile:  # C++ parks a Nebula's other two subsectors in grid corners
        second = "bc".index(position[-1])
        side, sector_id = (1, 296 + second) if sector_id == 295 else (-1, 391 + second)
        POSITIONS[position] = (7 * side, (7 - second) * side)
        BY_COORD[POSITIONS[position]] = position
    q, r = POSITIONS[position]
    owner = 255 if tile.get("owner", 0) == 0 else seat_of(gamestate, tile["owner"])
    cubes, mask = {}, 0
    for index, planet in enumerate(SECTORS[sector_id][2]):
        key = f"{PLANETS[planet]}_pop"
        if key not in cubes:
            cubes[key] = sum(tile.get(key, []))
        if cubes[key]:
            cubes[key] -= 1
            mask |= 1 << index
    ships = [s.split("-")[1] for s in tile.get("player_ships", [])]
    if sum(tile.get("orbital_pop", [])):
        mask |= 1 << len(SECTORS[sector_id][2])  # C++ keeps the Orbital's square after the printed ones
    return {"sector_id": sector_id, "owner_id": owner, "coords": {"q": q, "r": r},
            "rotation": rotation_of(tile["orientation"]), "points": tile["vp"], "occupied_slots_mask": mask,
            "discovery_tile_present": tile.get("disctile", 0) > 0, "discovery_tile": 0,
            "shrines": sum(1 << bit for bit, kind in enumerate(("money", "science", "material", "neutral"))
                           if f"{kind}_shrine" in tile),
            "orbital_built": "orb" in ships, "monolith_built": "mon" in ships,
            "player_warp_portal_vp": tile.get("warpPoint", 0) + tile.get("warpDisc", 0)}


def export_state(gamestate, template):
    """The C++ `Serialize()` dict for a bot game between actions.

    `template` is any dump from the engine: it supplies the fields the bot has no counterpart for.
    """
    state = json.loads(json.dumps(template))
    s = state["state"]
    s["players"] = [_player(gamestate, seat, base) for seat, base in enumerate(s["players"])]
    empty = {**s["galaxy"][0][0], "sector_id": 0, "owner_id": 255, "discovery_tile_present": False}
    galaxy = [[dict(empty) for _ in range(15)] for _ in range(15)]
    units = []
    for position, tile in gamestate["board"].items():
        if "back" in tile["sector"]:
            continue
        sector = _sector(gamestate, tile, position)
        q, r = POSITIONS[position]
        galaxy[q + 7][r + 7] = sector
        entry = tile.get("entryOrder", [])
        damage = {}
        for ship in sorted(tile["player_ships"], key=lambda s: entry.index(s.split("-")[0])
                           if s.split("-")[0] in entry else len(entry)):
            owner, kind = ship.split("-")
            holder = tile.get("owner")  # an Orbital's side is whoever holds the Sector (CombatHelper)
            if kind == "orb" and holder and sum(tile.get("orbital_pop", [])) \
                    and s["players"][seat_of(gamestate, holder)]["species_id"] == "The Exiles":
                kind, owner = "sb", holder  # C++ keeps the Exiles' populated Orbital as a Starbase unit
            if kind in ("orb", "mon"):
                continue
            if ship not in damage:
                damage[ship] = [d for d in ship_damage_slots(tile, ship) if d is not None]
            units.append({"player_id": 255 if owner == "ai" else seat_of(gamestate, owner),
                          "type": UNIT_TYPES[kind.removesuffix("adv")], "sector_id": sector["sector_id"],
                          "damage": damage[ship].pop(0), "arrival_order": len(units) + 1})
    for seat, player in enumerate(gamestate["players"][str(i)] for i in range(1, len(s["players"]) + 1)):
        for entry in player.get("blackHoleReturn", []):  # "<bh|bhborder>_<colour>-<kind>_<round>"
            hole, ship, back = entry.split("_")
            units.append({"player_id": seat, "type": UNIT_TYPES[ship.split("-")[1].removesuffix("adv")],
                          "sector_id": 997 if "border" in hole else 998, "damage": 0, "return_round": int(back),
                          "arrival_order": len(units) + 1})
    s["galaxy"], s["unit_registry"], s["next_arrival_order"] = galaxy, units, len(units)
    for i, sector in enumerate(("393", "394")):  # what each Pulsar gave its owner last, and who used it
        position, tile = next(((p, t) for p, t in gamestate["board"].items() if t["sector"] == sector), (None, {}))
        user = seat_of(gamestate, tile["owner"]) if tile.get("owner") and "currentAction" in tile else 255
        s["pulsar_user"][i] = user
        s["pulsar_action"][i] = ("build", "move", "upgrade").index(tile.get("currentAction", "move"))
        s["pulsar_used"][i] = sum(1 << seat for seat in range(len(s["players"]))
                                  if position in gamestate["players"][str(seat + 1)].get("activatedPulsars", []))
    tray = Counter(CXX_TECHS[tech_index(t)] for t in gamestate["available_techs"])
    s["tech_tray"] = {name: {"count": count} for name, count in tray.items()}
    s["tech_bag"] = [tech_bit(t) for t in gamestate["tech_deck"]]
    s["discovery_bag"] = [1 << DISCOVERY[d] for d in gamestate["discTiles"]]
    s["reputation_tiles"] = [["One", "Two", "Three", "Four"][v - 1] for v in gamestate["reputation_tiles"]]
    for ring, suffix, key in (("INNER", "inner", "100"), ("MIDDLE", "middle", "200"), ("OUTER", "outer", "300")):
        for field, deck in (("bag", f"tile_deck_{key}"), ("discard", f"tile_discard_deck_{key}")):
            s[f"sector_{field}_{suffix}"] = sum(1 << RINGS[ring].index(int(t)) for t in gamestate.get(deck, []))
    s["minor_species_pool"] = [MINOR.index(n) for n in gamestate.get("minor_species", [])]
    homes = {tile["sector"]: position for position, tile in gamestate["board"].items()}
    order = sorted(range(len(s["players"])),
                   key=lambda seat: homes[gamestate["players"][str(seat + 1)]["home_planet"]])
    names = {p["player_name"]: int(seat) - 1 for seat, p in gamestate["players"].items()}
    if gamestate.get("turnsInPassingOrder") and gamestate.get("turn_order"):
        order = [names[n] for n in gamestate["turn_order"]]
    s["turn_order"] = order + [255] * (6 - len(order))
    # the bot does not store the Galactic Events option; its Sectors are in the game only with it
    events = {"295", "393", "394", "395", "396", "397", "398", "399", "supernovaExploded"}
    tiles = {t["sector"] for t in gamestate["board"].values()}.union(
        *(gamestate.get(f"tile_{kind}_{ring}00", []) for kind in ("deck", "discard_deck") for ring in (2, 3)))
    options = {"hyperlanes": bool(gamestate.get("5playerhyperlane")),
               "rift_cannon": bool(gamestate.get("rift_cannon", True)),
               "community_parts": bool(gamestate.get("community_parts")),
               "community_rep_mod": bool(gamestate.get("community_rep_mod")),
               "galactic_events": bool(events & tiles),
               "pass_turn_order": bool(gamestate.get("turnsInPassingOrder"))}
    s["options"] = state["setup_config"]["options"] = options
    for kind, field in (("grd", "guardian"), ("anc", "ancient"), ("gcds", "gcds")):
        default = "wa" if gamestate.get("wa_ai") else "adv" if gamestate.get("advanced_ai") else "normal"
        level = gamestate.get(f"{kind}_type", default)
        s[f"{field}_difficulty"] = {"normal": "Easy", "wa": "Medium", "adv": "Hard"}[level]  # by the printed ship stats
    s["current_player"] = (seat_of(gamestate, gamestate["activePlayerColor"][0])
                           if gamestate["activePlayerColor"] else order[0])  # nobody's turn in combat
    s["current_round"] = gamestate.get("roundNum", 1)
    s["current_phase"] = "action"
    s["pass_order"] = [names[n] for n in gamestate.get("pass_order", [])
                       if gamestate["players"][str(names[n] + 1)]["passed"]]  # eliminated players drop out in view()
    state["setup_config"]["staged_players"] = [{"species": p["species_id"], "is_ai": False} for p in s["players"]]
    state["pending_random_event"] = 0
    return state


# ---------------------------------------------------------------- comparison

def view(state):
    """The comparable part of a serialized state, with meaningless order removed."""
    s = state["state"]
    players = {}
    for p in s["players"]:
        res = p["resources"]
        players[f"seat{p['id'] + 1}"] = {
            "money": res["gold"], "science": res["science"], "materials": res["materials"],
            "money_cubes": res["gold_prod"], "science_cubes": res["science_prod"],
            "material_cubes": res["materials_prod"],
            "discs": DISCS + p["extra_influence_discs"] - PENALTY[p["species_id"]] - p["disks_on_sectors"]
            - p["disks_on_actions"] - p["disks_on_reactions"],
            "action_discs": p["disks_on_actions"] + p["disks_on_reactions"],
            "colony_ships": p["colony_ships_available"], "passed": p["has_passed"],
            "eliminated": p["eliminated"], "graveyard": p["graveyard_counts"], "traitor": p["traitor_held"], "vp_tiles": p["discovery_vp_tiles_kept"],
            "parts_inventory": sorted(p["parts_inventory"]),
            **{f"{track}_tech": sorted(CXX_TECHS[i] for i in range(len(CXX_TECHS))
                                       if p[f"researched_techs_{track}"] >> (i + 1) & 1)
               for track in ("military", "grid", "nano")},
            **{ship: {"parts": sorted(p["blueprints"][i]["slots"][:p["blueprints"][i]["capacity"]]),
                      "muon": p["blueprints"][i]["muon"],
                      **p["blueprints"][i]["total_stats"]} for i, ship in enumerate(SHIPS)},
            # which slot of a kind holds a tile does not matter
            "reputation": sorted((slot["kind"], slot["holds_ambassador"], slot["rep_value"])
                                 for slot in p["reputation_track"]),
        }
    sectors = {}
    for i, row in enumerate(s["galaxy"]):
        for j, sector in enumerate(row):
            if sector["sector_id"]:
                planets = SECTORS[sector["sector_id"]][2] + ["ORBITAL"]
                sectors[BY_COORD[(i - 7, j - 7)]] = {
                    "sector": sector["sector_id"], "owner": sector["owner_id"],
                    "wormholes": wormholes(sector["sector_id"], sector["rotation"]),
                    "cubes": sorted(Counter(p for n, p in enumerate(planets)
                                            if sector["occupied_slots_mask"] >> n & 1).items()),
                    "discovery": sector["discovery_tile_present"], "orbital": sector["orbital_built"],
                    "monolith": sector["monolith_built"], "warp": sector["player_warp_portal_vp"]}
    for p in s["players"]:
        if p["eliminated"]:  # nothing an eliminated player still holds is in play
            players[f"seat{p['id'] + 1}"] = {"eliminated": True}
    at = {sector["sector"]: position for position, sector in sectors.items()}
    ships = {}
    for u in s["unit_registry"]:
        if u["sector_id"] in at:  # the rest are in the graveyard
            owner = "npc" if u["player_id"] == 255 else f"seat{u['player_id'] + 1}"
            ships.setdefault(f"{owner} {u['type']} at {at[u['sector_id']]}", []).append(u["damage"])
    decks = {}
    for ring in ("inner", "middle", "outer"):
        bag, discard = s[f"sector_bag_{ring}"], s[f"sector_discard_{ring}"]
        # an empty deck is its reshuffled discard pile; the two sides reshuffle at different moments
        decks[f"sector_bag_{ring}"], decks[f"sector_discard_{ring}"] = (bag, discard) if bag else (discard, 0)
    return {
        "round": s["current_round"], "phase": s["current_phase"], "current_player": s["current_player"],
        "pass_order": [seat for seat in s["pass_order"] if not s["players"][seat]["eliminated"]],
        "players": players, "sectors": sectors,
        "ships": {key: sorted(damage) for key, damage in ships.items()},
        "tech_tray": {name: entry["count"] for name, entry in s["tech_tray"].items()},
        "tech_bag": {CXX_TECHS[bit.bit_length() - 2]: n for bit, n in Counter(s["tech_bag"]).items()},
        "reputation_bag": dict(Counter(s["reputation_tiles"])),
        **decks,
    }


def differences(bot, cxx, path=""):
    """[(path, bot value, C++ value)] of everything that differs between two views."""
    if isinstance(bot, dict) and isinstance(cxx, dict):
        return [d for key in sorted(bot.keys() | cxx.keys())
                for d in differences(bot.get(key), cxx.get(key), f"{path}.{key}" if path else key)]
    return [] if bot == cxx else [(path, bot, cxx)]


# ---------------------------------------------------------------- engine process

class Engine:
    """The az/serve process. Dies loudly with the last request when the engine aborts."""

    def __init__(self, binary=CXX / "az/build/serve"):
        self.dump = None
        self.process = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True)

    def ask(self, cmd, **fields):
        if cmd not in ("dump", "legal", "score"):
            self.dump = None
        elif cmd == "dump" and self.dump:  # nothing changed since; parsed again, as callers may edit it
            return json.loads(self.dump)
        request = json.dumps({"cmd": cmd, **fields})
        try:
            self.process.stdin.write(request + "\n")
            self.process.stdin.flush()
        except BrokenPipeError:
            pass
        reply = self.process.stdout.readline()
        if not reply:
            raise RuntimeError(f"engine died on {request[:300]}: {self.process.stderr.read()[-800:]}")
        text, reply = reply, json.loads(reply)
        if "error" in reply:
            raise RuntimeError(f"engine refused {request[:300]}: {reply['error']}")
        if cmd == "dump":
            self.dump = text
        return reply

    def close(self):
        self.process.stdin.close()
        self.process.wait()


# ---------------------------------------------------------------- C++ actions -> bot buttons

def position_of(q, r):
    return BY_COORD[(int(q), int(r))]


def to_presses(name, gamestate, context):
    """Bot button patterns for one C++ action, in press order.

    A pattern is a regex matched against the offered custom_ids (FCID prefix removed). `context` is a dict
    kept for the whole C++ action chain: the open build system, the move number, the explored tile.
    """
    seat = gamestate["players"][str(context["seat"] + 1)]
    if context.get("system") and name.startswith(("COLONY_SHIP", "TRADE_", "DIPLOMACY_", "MINOR_")):
        yield from close_build(context)  # queued ships are neither on the board nor paid for until now
    if name in ("PASS",):
        yield "passForRound"
    elif name.startswith("PULSAR_"):  # PULSAR_<sector>_<BUILD|MOVE|UPGRADE>
        _, sector, what = name.split("_")
        context["verb"] = what.capitalize()
        position = next(p for p, tile in gamestate["board"].items() if tile["sector"] == sector)
        yield f"pulsarAction_{position}_{what.lower()}"
    elif name.startswith("BLACK_HOLE_RETURN_"):
        position = BY_COORD[tuple(int(v) for v in name.split("_")[3:])]
        kind = context["returning"]  # C++'s ship; the bot lets the player pick, and keeps used buttons up
        waiting = [k for k in seat.get("blackHoleReturn", []) if k.split("_")[1].endswith(f"-{kind}")]
        if waiting:  # empty when a ship that returns at once has had its button pressed
            yield rf"?blackHoleReturnStart_(?:{'|'.join(waiting)})_\d+"
        yield rf"blackHoleFinish_[a-z]+-{kind}_{position}(_.*)?"
    elif name in ("RESEARCH", "REACTION_UPGRADE", "UPGRADE", "REACTION_BUILD", "BUILD", "REACTION_MOVE", "MOVE",
                  "INFLUENCE", "EXPLORE"):
        verb = name.removeprefix("REACTION_").capitalize()
        context["verb"] = verb
        yield f"start{verb}"
        if verb == "Influence":
            yield "refreshPopShips"  # C++ refreshes the colony ships as the action begins
    elif name.startswith("RESEARCH_") and name != "RESEARCH_STOP":
        tech, _, tray = name.removeprefix("RESEARCH_").partition("_ON_")
        bot_id = next(k for k, v in BOT_TECHS.items() if norm(v["name"]) == norm(tech))
        tray = tray.lower() or BOT_TECHS[bot_id]["track"]
        if BOT_TECHS[bot_id]["track"] == "any":
            yield rf"getTech_{bot_id}(mod)?_any"
        yield rf"getTech_{bot_id}(mod)?_{tray}"
    elif name.startswith("BUILD_") and name != "BUILD_STOP":
        _, kind, q, r = name.split("_")
        position = position_of(q, r)
        if context.get("system") != position:
            if context.get("system"):
                yield from close_build(context)
            if context.pop("built", False):
                yield "startBuild2_deleteMsg"
            yield f"buildIn_{position}"
            context["system"] = position
        yield rf"buildShip_.*_{position}_{kind.capitalize()}"
    elif name.startswith("UPGRADE_") and name != "UPGRADE_STOP":
        _, ship, slot, part = name.split("_", 3)
        ship = "dread" if ship == "DREADNOUGHT" else ship.lower()
        if ship == "starbase" and "orb_parts" in seat:
            ship = "orb"
        slot = int(slot.removeprefix("SLOT"))
        if part == "Muon Source":  # outside the grid: C++ says slot 0, the bot wants any slot it can list
            slot = next(i for i, p in enumerate(seat[f"{ship}_parts"]) if p not in ("mus", "shp", "lck"))
        old = seat[f"{ship}_parts"][slot]
        new = "empty" if part == "REMOVE" else next(
            k for k, v in BOT_PARTS.items() if k != "empty" and norm(v["name"]) == norm(part))
        # outside a discovery, leave alone the buttons still on screen from an earlier tile
        other = "" if context.get("discovery") else rf"(?!(?:{TILE_PARTS})(?:_|$))"
        yield rf"upgradeShip_\d+_{ship}_{other}[a-z]+(_partsShown)?"
        if part == "Muon Source" and context.get("discovery"):
            return  # claimed from its tile: choosing the ship installs it
        yield rf"selectOldPart_\d+_{ship}_{old}_[a-z]+_{slot}(_partsShown)?"
        optional = "?" if context.get("discovery") else ""  # a Discovery part installs on slot selection
        yield optional + rf"chooseUpgrade_\d+_{ship}_{old}_{new}(mod)?_{slot}_[a-z]+"
    elif name.startswith("ARTIFACT_KEY_"):
        yield f"gain5resource_{name.rsplit('_', 1)[1].lower()}"
    elif name.startswith("INFLUENCE_TO_"):
        yield "addInfluenceStart"
        yield f"addInfluenceFinish_{position_of(*name.split('_')[2:])}"
    elif name.startswith("RECLAIM_FROM_"):
        yield "removeInfluenceStart"
        yield f"removeInfluenceFinish_{position_of(*name.split('_')[2:])}_normal"
    elif name.startswith("RETURN_CUBE_TO_"):
        yield f"addCubeToTrack_{TRACKS[name.removeprefix('RETURN_CUBE_TO_')]}"
    elif name == "EXPLORE_DISCOVERY_REWARD":
        yield r"usedDiscForAbility_[a-z]+_\d+"
    elif name.startswith("SHRINE_"):  # SHRINE_<board space>[_GRAY]_CELL_<galaxy cell>
        words = name.split("_")
        space, cell = int(words[1]), int(words[-1])
        kinds = gamestate["players"][str(context["seat"] + 1)]["shrine_type"]
        planet = "neutral" if "GRAY" in words else kinds[space]
        position = BY_COORD[cell // 15 - 7, cell % 15 - 7]
        yield f"placeShrineInitial_{planet}_{position}"
        yield f"placeShrineFinal_{planet}_{position}_{space}"
    elif name == "EXPLORE_DISCOVERY_VP":  # a discovery won outside exploring (Ancient Labs)
        yield r"keepDiscForPoints_\d+"
    elif name.startswith("DIPLOMACY_PROPOSE_"):
        yield "!startDiplomaticRelations"
        yield f"offerRelationsTo_{gamestate['players'][str(int(name.rsplit('_', 1)[1]) + 1)]['color']}"
    elif name in ("DIPLOMACY_ACCEPT", "DIPLOMACY_DECLINE"):
        proposer = gamestate["players"][str(context["seat"] + 1)]["color"]
        yield f"{name.removeprefix('DIPLOMACY_').lower()}RelationsWith_{proposer}"
    elif name.startswith(("DIPLOMACY_PICK_TRACK_", "MINOR_SPECIES_PLACE_POP_")):
        yield f"reducePopFor_{ {'GOLD': 'money', 'MONEY': 'money', 'SCIENCE': 'science', 'MATERIALS': 'material'}[name.rsplit('_', 1)[1]]}"
    elif name.startswith("MINOR_SPECIES_FORM_"):
        yield "!startMinorRelations"
        yield f"formMinorRelations_{MINOR[CXX_MINOR.index(name.removeprefix('MINOR_SPECIES_FORM_'))]}"
    elif name.startswith("GAIN_3_"):
        yield rf"gain3resource_{name.removeprefix('GAIN_3_').lower()}_\d+"
    elif name.startswith("TRADE_"):
        _, source, _, target = name.split("_")
        words = {"GOLD": "money", "SCIENCE": "science", "MATERIALS": "materials"}
        yield f"!tradeAtRatio_{words[source]}_{words[target]}"  # ! = not an offered button
    elif name.startswith("COLONY_SHIP_FOR_"):
        kind = name.removeprefix("COLONY_SHIP_FOR_").lower()
        yield f"!magColShipForResource_{'money' if kind == 'gold' else kind}"
    elif name.startswith("COLONY_SHIP_"):
        q, r, slot, track = name.removeprefix("COLONY_SHIP_").split("_")
        position = position_of(q, r)
        planets = SECTORS[int(gamestate["board"][position]["sector"])][2] + ["ORBITAL"]
        planet = PLANETS[planets[int(slot.removeprefix("SLOT"))]]
        yield "!startPopDrop"  # C++ allows it at any point of a turn; the bot only shows the button at times
        yield rf"fillPopulation_{position}_{planet}_\d+"
        if planet.startswith("neutral") or planet == "orbital":
            # "?": with one cube type left the bot places it without asking
            yield rf"?fillPopulation_{position}_{planet}_\d+_{TRACKS[track]}(adv)?"
    else:
        raise ValueError(f"no bot mapping for C++ action {name}")


def close_build(context):
    """Pay for the open build system with materials."""
    yield r"finishBuild_.*"
    yield r"spendMaterial_.*"
    yield r"finishSpendForBuild_.*"
    context.pop("system")
    context["built"] = True


def tech_button(name, track):
    """The bot's free-tech button for a tech C++ granted by itself (Ancient Tech)."""
    bot_id = next(k for k, v in BOT_TECHS.items() if norm(v["name"]) == norm(name))
    return rf"?getTech_{bot_id}(mod)?_{track}(_free)?|getFreeTech_{bot_id}(mod)?_.*"


def move_presses(activation, origin, destination, unit_type):
    ship = {"Interceptor": "interceptor", "Cruiser": "cruiser", "Dreadnought": "dreadnought",
            "Starbase": "starbase"}[unit_type]
    if activation > 1:
        yield f"?startMove_{activation}"  # ? = press only if offered
    yield rf"moveFrom_{origin}_{activation}(_.*)?"
    yield rf"moveThisShip_{origin}_{ship}_{activation}(_.*)?"
    yield rf"?moveQueueDone_{origin}_{ship}_{activation}_1_.*"  # asked when two such ships share the tile
    yield rf"moveTo_{origin}_{ship}_{destination}_{activation}(_.*)?"
