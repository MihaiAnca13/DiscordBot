import json
from pathlib import Path

import pytest
from discord.ui import View
from PIL import Image

from Buttons.Build import BuildButtons
from helpers import FactionData
from helpers.ShipHelper import PlayerShip
from tests.fakes import FACTIONS, FakeInteraction, player_stats, reload

ART = Path("images/resources/components")


def test_reavers_faction_stats_match_printed_info_and_board():
    rea = FACTIONS["rea"]
    assert rea["name"] == "Reavers"
    assert rea["artwork"] == "reavers"
    assert rea["setup_color"] == "red"
    assert rea["community"] is True
    assert rea["portrait_image"] is True
    assert rea["abilities"] == ["reaver", "pirate_lord", "steal"]
    assert (rea["materials"], rea["science"], rea["money"]) == (2, 3, 3)
    assert (rea["colony_ships"], rea["base_colony_ships"]) == (2, 2)
    assert rea["home_planet"] == "259"
    assert rea["starting_ships"] == ["int", "int"]
    assert [rea[key] for key in ("explore_apt", "research_apt", "upgrade_apt",
                                 "build_apt", "move_apt", "influence_apt")] == [1, 1, 2, 2, 2, 2]
    assert (rea["military_tech"], rea["grid_tech"], rea["nano_tech"]) == (["stb"], [], [])
    assert (rea["trade_value"], rea["science_trade_ratio"]) == (3, 2)
    assert "materials_trade_ratio" not in rea and "money_trade_ratio" not in rea
    assert rea["influence_discs"] == 12
    assert rea["influence_track"] == [30, 25, 21, 17, 13, 10, 7, 5, 3, 2, 1, 0, 0]
    assert (rea["money_pop_cubes"], rea["material_pop_cubes"],
            rea["science_pop_cubes"]) == (11, 12, 11)
    assert rea["population_track"] == [28, 24, 21, 18, 15, 12, 10, 8, 6, 4, 3, 2, 0]
    assert rea["tech_track"] == [-7, -5, -4, -3, -2, -1, 0, 0]
    assert rea["reputation_track"] == ["amb", "mixed", "mixed", "mixed", "rep"]
    assert rea.get("reputation_only_slots") == [4]
    assert [rea[key] for key in ("cost_orbital", "cost_monolith", "cost_interceptor",
                                 "cost_cruiser", "cost_dread", "cost_starbase")] == [4, 10, 3, 5, 5, 3]
    assert rea["ship_stock"] == [6, 4, 1, 4]


def test_reavers_blueprints_and_base_stats():
    rea = FACTIONS["rea"]
    assert rea["interceptor_parts"] == ["ioc", "nus", "nud", "empty"]
    assert rea["cruiser_parts"] == ["elc", "ioc", "empty", "nus", "hul", "nud"]
    assert rea["dread_parts"] == ["elc", "ioc", "ioc", "nus", "nus", "hul", "hul", "nud"]
    assert rea["starbase_parts"] == ["elc", "ioc", "hul", "empty", "hul"]
    assert [rea[f"base_{ship}_speed"] for ship in ("interceptor", "cruiser", "dread", "starbase")] == [3, 2, 1, 5]
    assert [rea[f"base_{ship}_nrg"] for ship in ("interceptor", "cruiser", "dread", "starbase")] == [-1, -1, -1, 2]
    assert [rea[f"base_{ship}_comp"] for ship in ("interceptor", "cruiser", "dread", "starbase")] == [0, 0, 0, 0]


@pytest.mark.parametrize("ship,expected", [
    # hull, energy, range, computer, initiative, cost
    ("interceptor", (0, 0, 1, 0, 4, 3)),
    ("cruiser", (1, 0, 1, 1, 3, 5)),
    ("dread", (2, 2, 1, 1, 2, 5)),
    ("starbase", (2, 1, 0, 1, 5, 3)),
])
def test_reavers_ship_stats(ship, expected):
    model = PlayerShip(player_stats("rea"), ship)
    assert (model.hull, model.energy, model.range, model.computer,
            model.speed, model.cost) == expected
    assert model.check_valid_ship()


def test_reavers_dreadnought_has_two_nuclear_sources_and_only_one_can_exist(make_game):
    rea = FACTIONS["rea"]
    assert rea["dread_parts"].count("nus") == 2
    assert rea["ship_stock"][2] == 1
    assert rea["ship_stock"][0] + rea["starting_ships"].count("int") == 8
    game = make_game({
        "players": {"1": player_stats("rea", color="blue", materials=30, military_tech=["stb"])},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []}},
    })
    player = game.get_player(1)

    def build_labels():
        view = BuildButtons.buildBuildButtonsView(
            FakeInteraction(), "none", 0, "101", View(), player, game)
        return [child.label.split(" ")[0] for child in view.children
                if (child.custom_id or "").split("_")[1:2] == ["buildShip"]]

    assert build_labels() == ["Interceptor", "Cruiser", "Dreadnought", "Starbase"]
    player["ship_stock"][2] = 0
    assert build_labels() == ["Interceptor", "Cruiser", "Starbase"]


def test_reavers_trade_science_at_three_for_two():
    rea = player_stats("rea")
    assert FactionData.trade_ratio(rea, "science") == 2
    assert FactionData.trade_ratio(rea, "materials") == 1
    assert FactionData.trade_ratio(rea, "money") == 1
    assert FactionData.trade_ratio_text(rea) == "3:1, science 3:2"
    plain = {"name": "Reavers", "trade_value": 3}
    assert FactionData.trade_ratio(plain, "science") == 2
    assert FactionData.trade_ratio_text(plain) == "3:1, science 3:2"


def test_reavers_home_sector_data():
    with open("data/sectors.json") as sector_file:
        sector = json.load(sector_file)["259"]
    assert (sector["name"], sector["type"]) == ("Station X", "home")
    assert (sector["ring"], sector["vp"], sector["artifact"]) == (2, 3, 1)
    assert sector["wormholes"] == [0, 1, 3, 4]
    assert (sector["money_pop"], sector["science_pop"]) == ([1], [1])
    assert (sector["scienceadv_pop"], sector["materialadv_pop"]) == ([0], [0])
    assert sector["material_pop"] == [] and sector["moneyadv_pop"] == []
    assert sector["neutral_pop"] == [] and sector["neutraladv_pop"] == []
    for key, coords in sector.items():
        if key.endswith("_snap") and coords:
            assert len(coords) == 2, f"{key} {coords} is not a point"
            assert 0 <= coords[0] <= 1024 and 0 <= coords[1] <= 890, f"{key} {coords} is off the tile"


def test_reavers_home_tile_art():
    for path in ("images/resources/hexes/259.png",
                 "images/resources/hexes/numberless/259.png"):
        with Image.open(path) as tile:
            assert tile.size == (1024, 890) and tile.mode == "RGBA", path
            rgba = tile.convert("RGBA")
            for corner in ((0, 0), (1023, 0), (0, 889), (1023, 889)):
                assert rgba.getpixel(corner)[3] == 0, (path, corner)
            assert rgba.getpixel((512, 445))[3] == 255, path
            tile.load()


def test_reavers_artwork_exists_at_the_sizes_the_game_uses():
    for name in ("factions/reavers_board.png", "factions/reavers_info.png"):
        with Image.open(ART / name) as image:
            assert image.width > 1000 and image.height > 500, name
            assert image.mode in ("RGB", "RGBA"), name
            image.load()
    for name, size in (
        ("factions/reavers_ambassador.png", (512, 512)),
        ("layouts/factionImages/reavers_image.png", (512, 512)),
        ("layouts/blueprints/classes/reavers_interceptor_class.png", (300, 115)),
        ("layouts/blueprints/classes/reavers_cruiser_class.png", (300, 115)),
        ("layouts/blueprints/classes/reavers_dreadnought_class.png", (315, 148)),
        ("layouts/blueprints/classes/reavers_starbase_class.png", (300, 115)),
    ):
        with Image.open(ART / name) as image:
            assert image.size == size and image.mode == "RGBA", name
            assert image.getchannel("A").getextrema()[1] > 0, name
            image.load()
    with Image.open(ART / "layouts/faction_titles/name_trade_reavers.png") as title:
        assert title.width == 1186 and title.mode in ("RGB", "RGBA")
        title.load()


def test_reavers_setup_loads_its_data(start_game):
    game, _channel = start_game(factions=["rea", "eri"])
    state = reload(game)
    player = state.get_player(1)
    assert player["name"].startswith("Reavers")
    assert player["home_planet"] == "259"
    assert (player["military_tech"], player["grid_tech"], player["nano_tech"]) == (["stb"], [], [])
    assert [player[key] for key in ("explore_apt", "research_apt", "upgrade_apt",
                                    "build_apt", "move_apt", "influence_apt")] == [1, 1, 2, 2, 2, 2]
    assert player["reputation_track"] == ["amb", "mixed", "mixed", "mixed", "rep"]
    assert (player["materials"], player["science"], player["money"]) == (2, 3, 3)
    assert (player["colony_ships"], player["base_colony_ships"]) == (2, 2)
    assert (player["money_pop_cubes"], player["material_pop_cubes"],
            player["science_pop_cubes"]) == (11, 12, 11)
    assert player["ship_stock"] == [6, 4, 1, 4]
    assert state.getShipsWithParts(player) == ["interceptor", "cruiser", "dread", "starbase"]
    home = state.gamestate["board"]["201"]
    assert home["sector"] == "259"
    assert home["player_ships"] == ["blue-int", "blue-int"]
    assert (home["money_pop"], home["science_pop"]) == ([1], [1])
    assert (home["scienceadv_pop"], home["materialadv_pop"]) == ([0], [0])
    assert home["material_pop"] == [] and home["moneyadv_pop"] == []
