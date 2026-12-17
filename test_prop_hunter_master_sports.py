import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from hashlib import sha256
from PIL import Image, ImageDraw
import prop_hunter_master_cards as M
import prop_hunter_master_sports as S


def _crest(c):
    im = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((10, 10, 190, 190), fill=c)
    return im


def _photo():
    im = Image.new("RGBA", (500, 600), (120, 150, 200, 255))
    ImageDraw.Draw(im).ellipse((150, 60, 350, 300), fill=(220, 180, 150, 255))
    return im


class MasterSportsTests(unittest.TestCase):
    teams = [("Giants", _crest((20, 60, 200, 255))), ("Colts", _crest((240, 240, 240, 255)))]

    def test_single_and_ladder_verified_for_nfl_and_nhl(self):
        row = dict(name="A PLAYER", label="OVER 10.5", odds="1.83", photo=_photo(), form="L5 5/5 L10 8/9")
        for sport in ("nfl", "nhl"):
            png = S.render(sport, "single", "So 29.11.2026 · 19:00", self.teams, [row], "", "OFFEN", title="RECEIVING YARDS")
            self.assertTrue(M.is_master_card(png)[0])
            png = S.render(sport, "ladder", "So 29.11.2026 · 19:00", self.teams, [row, dict(row, label="OVER 12.5", odds="2.2")])
            self.assertTrue(M.is_master_card(png)[0])

    def test_list_without_photos_and_total(self):
        rows = [dict(name=f"P{i}", label="Under 1 points", odds="2.10") for i in range(3)]
        png = S.render("nhl", "builder", "So 29.11.2026 · 01:00", self.teams, rows, "Berechnet 9.26", "OFFEN")
        self.assertTrue(M.is_master_card(png)[0])

    def test_fail_closed_without_real_photo_or_quote(self):
        row = dict(name="A", label="OVER 1.5", odds="1.8", photo=None)
        with self.assertRaises(ValueError):
            S.render("nfl", "single", "", self.teams, [row])
        with self.assertRaises(ValueError):
            S.render("nfl", "single", "", self.teams, [dict(row, photo=_photo(), odds=None)])

    def test_parallel_sports_keep_their_own_background_and_photo_policy(self):
        sports = ("nba", "nfl", "nhl")
        expected = {sport: sha256(M._sport_bytes(sport)).hexdigest() for sport in sports}
        self.assertEqual(len(set(expected.values())), len(sports))
        ready, checked = Barrier(len(sports)), Barrier(len(sports))

        def draw(sport):
            def probe():
                ready.wait(timeout=10)
                canvas = M._canvas()
                bg = sha256(canvas.tobytes()).hexdigest()
                try:
                    M._cutout(canvas, _photo(), (90, 100, 240, 280))
                    opaque_allowed = True
                except ValueError as exc:
                    if str(exc) != "Player photo must be a real transparent cutout":
                        raise
                    opaque_allowed = False
                checked.wait(timeout=10)
                return bg, opaque_allowed
            return M.render_for_sport(sport, probe)

        with ThreadPoolExecutor(max_workers=len(sports)) as pool:
            results = tuple(pool.map(draw, sports))
        self.assertEqual(results, tuple((expected[sport], sport != "nba") for sport in sports))
        self.assertEqual(sha256(M._canvas().tobytes()).hexdigest(), expected["nba"])

    def test_nested_sport_context_restores_after_exception(self):
        def canvas_hash():
            return sha256(M._canvas().tobytes()).hexdigest()
        expected = {sport: sha256(M._sport_bytes(sport)).hexdigest() for sport in M.SPORTS}

        def fail():
            self.assertEqual(canvas_hash(), expected["nhl"])
            raise RuntimeError("synthetic render failure")

        def outer():
            self.assertEqual(canvas_hash(), expected["nfl"])
            with self.assertRaisesRegex(RuntimeError, "synthetic render failure"):
                M.render_for_sport("nhl", fail)
            self.assertEqual(canvas_hash(), expected["nfl"])

        M.render_for_sport("nfl", outer)
        self.assertEqual(canvas_hash(), expected["nba"])

    def test_unknown_sport_rejected_and_context_restored(self):
        with self.assertRaises(ValueError):
            M.render_for_sport("cricket", M.render_single)
        self.assertEqual(M._SPORT.get(), "nba")


if __name__ == "__main__":
    unittest.main()
