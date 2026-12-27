"""The geometry and naming mappings the bridge rests on. Needs the C++ sources next door."""
import json

import discord

from ai import bridge, parity
from helpers.DrawHelper import DrawHelper


def test_positions_keep_the_bot_adjacency_and_wormholes_match():
    directions = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]
    with open("data/tileAdjacencies.properties") as f:
        adjacent = dict(line.strip().split("=") for line in f if "=" in line)
    with open("data/sectors.json") as f:
        sectors = json.load(f)
    assert len(set(bridge.POSITIONS.values())) == len(bridge.POSITIONS)
    q, r = bridge.POSITIONS["101"]
    for slot, other in enumerate(adjacent["101"].split(",")):
        dq, dr = directions[(1 - slot) % 6]
        assert bridge.POSITIONS[other] == (q + dq, r + dr)
    # as in DrawHelper.draw_possible_oritentations: adjacency slot i carries local edge (i + orientation/60) % 6
    for sector in (224, 221, 101, 302):
        for orientation in range(0, 360, 60):
            edges = {(1 - (e - orientation // 60)) % 6 for e in sectors[str(sector)]["wormholes"]}
            mask = bridge.wormholes(sector, bridge.rotation_of(orientation))
            assert {d for d in range(6) if mask >> d & 1} == edges
            assert bridge.orientation_of(bridge.rotation_of(orientation)) == orientation


def test_every_bot_tech_and_official_faction_has_a_counterpart():
    for tech in ("neb", "fus", "socan", "wap", "clo"):
        assert bridge.tech_bit(tech)
    assert set(bridge.SPECIES.values()) <= set(bridge.BOARDS)


def test_muon_source_is_installed_from_the_menu_or_from_its_tile():
    seat = {"interceptor_parts": ["mus", "shp", "nud", "ioc", "nus"]}
    context = {"seat": 0}
    action = "UPGRADE_INTERCEPTOR_SLOT0_Muon Source"
    presses = list(bridge.to_presses(action, {"players": {"1": seat}}, context))
    assert len(presses) == 3 and presses[1].startswith(r"selectOldPart_\d+_interceptor_nud_[a-z]+_2")
    context["discovery"] = True
    assert len(list(bridge.to_presses(action, {"players": {"1": seat}}, context))) == 1
    assert list(bridge.to_presses("ARTIFACT_KEY_GOLD", {"players": {"1": seat}}, context)) == ["gain5resource_gold"]


def test_wormhole_generator_needs_a_wormhole_on_one_side_of_the_shared_edge():
    parity.quiet_rendering()
    parity.patch_bot_bugs()
    adjacent = dict(line.strip().split("=") for line in open("data/tileAdjacencies.properties") if "=" in line)
    position, own = "208", adjacent["208"].split(",")[0]
    shared = adjacent[own].split(",").index(position)  # my edge 0 faces `own`, its edge `shared` faces back
    sectors = json.load(open("data/sectors.json"))
    name, tile = next((k, t) for k, t in sectors.items() if len(t["wormholes"]) == 2 and t.get("type") != "nebula")
    player = {"color": "red", "player_name": "red", "military_tech": [], "grid_tech": [], "nano_tech": ["wog"]}

    def offered(own_wormholes):
        view = discord.ui.View(timeout=None)
        gamestate = {"board": {own: {"orientation": 0, "wormholes": own_wormholes}}}
        DrawHelper(gamestate).draw_possible_oritentations(name, position, [own], view, player)
        return {int(b.custom_id.rsplit("_", 1)[1]) // 60 for b in view.children}

    every = {turn for turn in range(6)
             if turn == next(t for t in range(6)
                             if {(w + t) % 6 for w in tile["wormholes"]} == {(w + turn) % 6 for w in tile["wormholes"]})}
    facing = {turn for turn in every if turn in tile["wormholes"]}  # edge (0 + turn) faces `own`
    assert facing and facing != every
    assert offered([]) == facing  # only the new Sector's wormhole: blank-blank rotations are refused
    assert offered([shared]) == every  # my own wormhole is enough
