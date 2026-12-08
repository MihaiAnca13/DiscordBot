"""dev/play.py smoke test: new -> show -> press -> img, on real renders."""
import asyncio

import pytest

from dev.play import Msg, Session, main


@pytest.mark.render
def test_play_new_show_press_img(tmp_path, capsys, games_dir):
    root = str(tmp_path / "games")
    main(["new", "--factions", "swa,hiv", "--community", "--seed", "1"], root)
    game = capsys.readouterr().out.split()[0]
    main(["show", game, "1"], root)
    assert "preGameOrbital_money" in capsys.readouterr().out
    main(["press", game, "1", "money"], root)  # case-insensitive label
    assert "started their turn" in capsys.readouterr().out
    main(["press", game, "1", "explore"], root)  # "Explore (1)" without its count
    assert "exploreTile" in capsys.readouterr().out
    main(["show", game, "1"], root)
    live = capsys.readouterr().out
    main(["show", game, "1", "--all"], root)
    assert len(live) < len(capsys.readouterr().out)  # stale posts hidden by default
    thread = asyncio.run(Msg(Session(game).log, Session(game).main, 2).create_thread("T, Combat"))
    asyncio.run(thread.send("hi"))
    main(["show", game, "1"], root)
    assert "[T, Combat] hi" in capsys.readouterr().out  # thread posts are logged and shown
    main(["img", game, "player", "1"], root)
    assert (tmp_path / "games" / game / "out" / "player_1.png").stat().st_size > 0
