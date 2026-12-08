"""dev/play.py smoke test: new -> show -> press -> img, on real renders."""
import pytest

from dev.play import main


@pytest.mark.render
def test_play_new_show_press_img(tmp_path, capsys, games_dir):
    root = str(tmp_path / "games")
    main(["new", "--factions", "swa,hiv", "--community", "--seed", "1"], root)
    game = capsys.readouterr().out.split()[0]
    main(["show", game, "1"], root)
    assert "preGameOrbital_money" in capsys.readouterr().out
    main(["press", game, "1", "Money"], root)
    assert "started their turn" in capsys.readouterr().out
    main(["img", game, "player", "1"], root)
    assert (tmp_path / "games" / game / "out" / "player_1.png").stat().st_size > 0
