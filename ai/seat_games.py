"""Whole games on the fake Discord channel: AI seats against seats that play random engine-legal moves.

    python -m ai.seat_games --games 8 --seed 1 --ai 1 --jobs 8

Every press goes through the real handlers. "Random" seats choose among the engine's legal moves rather than
among raw buttons, which dead-end into "restart turn".
"""
import argparse
import asyncio
import multiprocessing
import random
import tempfile
import time
import traceback
from collections import Counter

import config
from ai import bridge, parity, seat
from helpers.GamestateHelper import GamestateHelper
from tests.fakes import FakeChannel, FakeClient, FakeGuild, FakeRole


class HumanTable(seat.LiveTable):
    def still_playing(self, user_id):
        return True


class RandomBrain(seat.Brain):
    """The human seats: the same prompts and presses, random choices."""

    def __init__(self, table, humans, rng):
        super().__init__(table)
        self.humans, self.rng = humans, rng

    def seats(self, gamestate):
        return self.humans

    def no_humans(self, gamestate):
        return True

    def search(self, actions):
        if not actions:
            raise seat.NothingLegal([])
        weights = {"PASS": 3, "DIPLOMACY_ACCEPT": 8}
        return self.rng.choices(actions, [weights.get(n, 0.3 if n.startswith("TRADE_") else 1)
                                          for _, n in actions])[0]

    def run(self):
        """One decision; True if something was pressed. Failures reach the harness."""
        try:
            return self.step()
        finally:
            if self.engine:
                self.engine.close()
                self.engine = None


def new_game(folder, number, factions, options=()):
    """A set-up game on a fake channel: players 101 and up."""
    config.gamestate_path, config.game_number = folder, number
    table = parity.Table(folder, number, factions, options)
    game = GamestateHelper(None, table.game_id)
    players = game.gamestate["players"]
    game.gamestate["players"] = {str(100 + int(i)): p for i, p in players.items()}
    for seat_id, player in game.gamestate["players"].items():
        player["player_name"] = f"<@{seat_id}>"
    for task in game.gamestate.get("pre_game", {}).get("tasks", []):
        task[0] = str(100 + int(task[0]))
    game.update()
    table.loop.close()
    return table.game_id, table.channel


async def play(game_id, channel, ai_seats, rng, steps=4000):
    guild = FakeGuild([game_id])
    guild.channels = [channel]
    client = FakeClient()
    game = GamestateHelper(None, game_id)
    ids = list(game.gamestate["players"])
    for index in ai_seats:
        game = GamestateHelper(None, game_id)
        if reason := seat.add(game, ids[index]):
            return f"refused: {reason}"
    loop = asyncio.get_running_loop()
    humans = [i for i in range(len(ids)) if i not in ai_seats]
    for _ in range(steps):
        await seat.wake(channel, guild, client)
        gamestate = GamestateHelper(None, game_id).gamestate
        if reason := gamestate.get("ai_stopped"):
            return f"AI stopped: {reason}"
        if gamestate.get("roundNum", 1) > 8:
            return "finished"
        if gamestate.get("winner"):
            return "finished"
        if not humans:
            return "stalled: " + describe(gamestate)
        table = HumanTable(game_id, channel, guild, client, loop)
        try:
            pressed = await asyncio.to_thread(RandomBrain(table, humans, rng).run)
        except Exception as error:
            return f"random seat: {type(error).__name__}: {str(error)[:300]} {traceback.format_exc()[-500:]}"
        if not pressed and GamestateHelper(None, game_id).gamestate == gamestate:
            return "stalled: " + describe(gamestate)
    return "too long: " + describe(GamestateHelper(None, game_id).gamestate)


def describe(gamestate):
    return str({k: gamestate.get(k) for k in ("roundNum", "activePlayerColor", "peopleToCheckWith",
                                             "influenceOffers", "pendingDiscoveryResolutions")}
               | {"passed": [p.get("passed") for p in gamestate["players"].values()],
                  "battles": {pos: (t.get("currentRoller"), t.get("currentSpeed"), t.get("player_ships"))
                              for pos, t in gamestate["board"].items()
                              if len({s.split("-")[0] for s in t.get("player_ships", [])}) > 1}})


def one(job):
    seed, ai, players, options = job
    random.seed(seed)
    rng = random.Random(seed)
    parity.quiet_rendering()
    if options == {"random"}:
        options = {o for o in ("galactic_events", "community_parts", "community_rep_mod", "rift_off",
                               "no_pass_order", "hyperlanes") if rng.random() < 0.5}
        options.add(rng.choice(("ai_def", "ai_adv", "ai_wa", "ai_random")))
    if players not in (4, 5):
        options = options - {"hyperlanes"}  # the maps exist for 4 and 5
    factions = parity.draw_factions(rng, players)
    ai_seats = rng.sample(range(players), min(ai, players))
    result = {"seed": seed, "factions": factions, "ai": sorted(ai_seats), "options": sorted(options)}
    started = time.time()
    channel = None
    with tempfile.TemporaryDirectory() as folder:
        try:
            game_id, channel = new_game(folder, seed, factions, options)
            result["end"] = asyncio.run(play(game_id, channel, ai_seats, rng))
            result["round"] = GamestateHelper(None, game_id).gamestate.get("roundNum")
        except Exception:
            result["end"] = "harness: " + traceback.format_exc()[-800:]
    result["seconds"] = round(time.time() - started)
    if channel and result["end"] != "finished":
        result["last"] = [c[:200] for c, _ in channel.sent if c][-3:]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--games", type=int, default=1)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--ai", type=int, default=1, choices=range(1, 7))
    parser.add_argument("--players", type=int, default=4, choices=range(2, 7))
    parser.add_argument("--options", default="", help="as parity's, comma-separated, or random")
    parser.add_argument("--jobs", type=int, default=1, choices=range(1, 17))
    args = parser.parse_args()
    jobs = [(seed, args.ai, args.players, set(filter(None, args.options.split(","))))
            for seed in range(args.seed, args.seed + args.games)]
    results = []
    with multiprocessing.Pool(args.jobs, maxtasksperchild=1) as pool:
        for r in pool.imap_unordered(one, jobs):
            results.append(r)
            print(r["seed"], r["factions"], r["options"], "ai", r["ai"], "round", r.get("round"), f"{r['seconds']}s",
                  r["end"][:900], flush=True)
            if r.get("last"):
                print("   last:", r["last"], flush=True)
    ends = Counter(r["end"].split(":")[0] for r in results)
    print(f"\n{len(results)} games: {dict(ends)}")


if __name__ == "__main__":
    main()
