"""The geometry and naming mappings the bridge rests on. Needs the C++ sources next door."""
import json

from ai import bridge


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
