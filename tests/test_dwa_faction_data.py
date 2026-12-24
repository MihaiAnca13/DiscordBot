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


def test_dwarves_faction_stats_match_printed_info_and_board():
    dwa = FACTIONS["dwa"]
    assert dwa["name"] == "Dwarves"
    assert dwa["artwork"] == "dwarves"
    assert dwa["setup_color"] == "brown"
    assert dwa["community"] is True
    assert dwa["portrait_image"] is True
    assert dwa["abilities"] == ["carrier", "no_drive", "salvagers_and_miners"]
    assert (dwa["materials"], dwa["science"], dwa["money"]) == (3, 3, 3)
    assert (dwa["colony_ships"], dwa["base_colony_ships"]) == (3, 3)
    assert dwa["home_planet"] == "275"
    assert [dwa[key] for key in ("explore_apt", "research_apt", "upgrade_apt",
                                 "build_apt", "move_apt", "influence_apt")] == [1, 1, 2, 2, 1, 2]
    assert (dwa["military_tech"], dwa["grid_tech"], dwa["nano_tech"]) == ([], [], ["orb"])
    assert (dwa["trade_value"], dwa["materials_trade_ratio"]) == (3, 2)
    assert "science_trade_ratio" not in dwa and "money_trade_ratio" not in dwa
    assert dwa["influence_discs"] == 12
    assert dwa["influence_track"] == [30, 25, 21, 17, 13, 10, 7, 5, 3, 2, 1, 0, 0]
    assert (dwa["money_pop_cubes"], dwa["material_pop_cubes"],
            dwa["science_pop_cubes"]) == (11, 11, 12)
    assert dwa["population_track"] == [28, 24, 21, 18, 15, 12, 10, 8, 6, 4, 3, 2, 0]
    assert dwa["tech_track"] == [-8, -6, -4, -3, -2, -1, 0, 0]
    assert dwa["reputation_track"] == ["amb", "mixed", "mixed", "mixed"]
    assert dwa.get("reputation_only_slots", []) == []
    assert [dwa[key] for key in ("cost_orbital", "cost_monolith", "cost_interceptor",
                                 "cost_cruiser", "cost_dread", "cost_starbase")] == [4, 10, 4, 6, 9, 4]
    assert dwa["ship_stock"] == [7, 0, 2, 4]
    assert dwa.get("starting_ships", ["int"]) == ["int"]


def test_dwarves_blueprints_and_base_stats():
    dwa = FACTIONS["dwa"]
    assert dwa["interceptor_parts"] == ["ioc", "nus", "nud", "empty"]
    assert dwa["dread_parts"] == ["elc", "ioc", "ioc", "empty", "nus", "hul", "hul", "nud"]
    assert dwa["starbase_parts"] == ["elc", "ioc", "hul", "empty", "hul"]
    assert "cruiser_parts" not in dwa
    assert [dwa[f"base_{ship}_speed"] for ship in ("interceptor", "cruiser", "dread", "starbase")] == [1, 0, -1, 3]
    assert [dwa[f"base_{ship}_nrg"] for ship in ("interceptor", "cruiser", "dread", "starbase")] == [0, 0, 0, 3]
    assert [dwa[f"base_{ship}_comp"] for ship in ("interceptor", "cruiser", "dread", "starbase")] == [0, 0, 0, 0]
    assert [dwa[f"base_{ship}_hull"] for ship in ("interceptor", "cruiser", "dread", "starbase")] == [1, 1, 1, 1]


@pytest.mark.parametrize("ship,expected", [
    # hull, energy, range, computer, initiative, cost
    ("interceptor", (1, 1, 1, 0, 2, 4)),
    ("dread", (3, 0, 1, 1, 0, 9)),
    ("starbase", (3, 2, 0, 1, 3, 4)),
])
def test_dwarves_ship_stats(ship, expected):
    model = PlayerShip(player_stats("dwa"), ship)
    assert (model.hull, model.energy, model.range, model.computer,
            model.speed, model.cost) == expected
    assert model.check_valid_ship()


def test_dwarves_dreadnought_base_minus_one_plus_nuclear_drive_is_zero_speed():
    dwa = FACTIONS["dwa"]
    assert dwa["base_dread_speed"] == -1 and dwa["dread_parts"].count("nud") == 1
    assert PlayerShip(player_stats("dwa"), "dread").speed == 0


def test_dwarves_have_no_cruiser_blueprint_in_build_menu(make_game):
    game = make_game({
        "players": {"1": player_stats("dwa", color="blue", materials=30,
                                      military_tech=["stb"], nano_tech=["orb"])},
        "board": {"101": {"owner": "blue", "sector": 101, "disctile": 0, "player_ships": []}},
    })
    player = game.get_player(1)

    def build_labels():
        view = BuildButtons.buildBuildButtonsView(
            FakeInteraction(), "none", 0, "101", View(), player, game)
        return [child.label.split(" ")[0] for child in view.children
                if (child.custom_id or "").split("_")[1:2] == ["buildShip"]]

    assert build_labels() == ["Interceptor", "Dreadnought", "Starbase", "Orbital"]
    assert "cruiser_parts" not in player
    player["ship_stock"][2] = 0
    assert build_labels() == ["Interceptor", "Starbase", "Orbital"]


def test_dwarves_trade_materials_at_three_for_two():
    dwa = player_stats("dwa")
    assert FactionData.trade_ratio(dwa, "materials") == 2
    assert FactionData.trade_ratio(dwa, "science") == 1
    assert FactionData.trade_ratio(dwa, "money") == 1
    assert FactionData.trade_ratio_text(dwa) == "3:1, materials 3:2"
    plain = {"name": "Dwarves", "trade_value": 3}
    assert FactionData.trade_ratio(plain, "materials") == 2
    assert FactionData.trade_ratio_text(plain) == "3:1, materials 3:2"


def test_dwarves_home_sector_data():
    with open("data/sectors.json") as sector_file:
        sector = json.load(sector_file)["275"]
    assert (sector["name"], sector["type"]) == ("The Rock", "home")
    assert (sector["ring"], sector["vp"], sector["artifact"]) == (2, 3, 1)
    assert sector["wormholes"] == [0, 1, 3, 4]
    assert (sector["money_pop"], sector["material_pop"]) == ([1], [1])
    assert (sector["scienceadv_pop"], sector["materialadv_pop"]) == ([0], [0])
    assert sector["science_pop"] == [] and sector["moneyadv_pop"] == []
    assert sector["neutral_pop"] == [] and sector["neutraladv_pop"] == []
    for key, coords in sector.items():
        if key.endswith("_snap") and coords:
            assert len(coords) == 2, f"{key} {coords} is not a point"
            assert 0 <= coords[0] <= 1024 and 0 <= coords[1] <= 890, f"{key} {coords} is off the tile"


def test_dwarves_home_tile_art():
    for path in ("images/resources/hexes/275.png",
                 "images/resources/hexes/numberless/275.png"):
        with Image.open(path) as tile:
            assert tile.size == (1024, 890) and tile.mode == "RGBA", path
            rgba = tile.convert("RGBA")
            for corner in ((0, 0), (1023, 0), (0, 889), (1023, 889)):
                assert rgba.getpixel(corner)[3] == 0, (path, corner)
            assert rgba.getpixel((512, 445))[3] == 255, path
            tile.load()


def test_dwarves_artwork_exists_at_the_sizes_the_game_uses():
    for name in ("factions/dwarves_board.png", "factions/dwarves_info.png"):
        with Image.open(ART / name) as image:
            assert image.width > 1000 and image.height > 500, name
            assert image.mode in ("RGB", "RGBA"), name
            image.load()
    for name, size in (
        ("factions/dwarves_ambassador.png", (512, 512)),
        ("layouts/factionImages/dwarves_image.png", (512, 512)),
        ("layouts/blueprints/classes/dwarves_interceptor_class.png", (300, 115)),
        ("layouts/blueprints/classes/dwarves_dreadnought_class.png", (315, 148)),
        ("layouts/blueprints/classes/dwarves_starbase_class.png", (300, 115)),
    ):
        with Image.open(ART / name) as image:
            assert image.size == size and image.mode == "RGBA", name
            assert image.getchannel("A").getextrema()[1] > 0, name
            image.load()
    assert not (ART / "layouts/blueprints/classes/dwarves_cruiser_class.png").exists()
    with Image.open(ART / "layouts/faction_titles/name_trade_dwarves.png") as title:
        assert title.width == 1186 and title.mode in ("RGB", "RGBA")
        title.load()


def test_dwarves_setup_loads_its_data(start_game):
    game, _channel = start_game(factions=["dwa", "eri"])
    state = reload(game)
    player = state.get_player(1)
    assert player["name"].startswith("Dwarves")
    assert player["home_planet"] == "275"
    assert (player["military_tech"], player["grid_tech"], player["nano_tech"]) == ([], [], ["orb"])
    assert [player[key] for key in ("explore_apt", "research_apt", "upgrade_apt",
                                    "build_apt", "move_apt", "influence_apt")] == [1, 1, 2, 2, 1, 2]
    assert player["reputation_track"] == ["amb", "mixed", "mixed", "mixed"]
    assert (player["materials"], player["science"], player["money"]) == (3, 3, 3)
    assert (player["colony_ships"], player["base_colony_ships"]) == (3, 3)
    assert (player["money_pop_cubes"], player["material_pop_cubes"],
            player["science_pop_cubes"]) == (11, 11, 12)
    assert player["ship_stock"] == [7, 0, 2, 4]
    assert "cruiser_parts" not in player
    assert state.getShipsWithParts(player) == ["interceptor", "dread", "starbase"]
    home = state.gamestate["board"]["201"]
    assert home["sector"] == "275"
    assert home["player_ships"] == ["blue-int"]
    assert (home["money_pop"], home["material_pop"]) == ([1], [1])
    assert (home["scienceadv_pop"], home["materialadv_pop"]) == ([0], [0])
    assert home["science_pop"] == [] and home["moneyadv_pop"] == []
