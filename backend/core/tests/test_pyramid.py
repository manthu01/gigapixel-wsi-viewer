"""Tests for the DZI pyramid geometry (SPEC.md 4.3).

Pure math, no database — but run under Django's test runner for one command.
"""
import math
import random

from django.test import SimpleTestCase

from core.ingest import pyramid


class MaxLevelTests(SimpleTestCase):
    def test_single_pixel(self):
        self.assertEqual(pyramid.max_level(1, 1), 0)

    def test_power_of_two(self):
        # 256 -> log2 = 8 exactly
        self.assertEqual(pyramid.max_level(256, 256), 8)
        self.assertEqual(pyramid.max_level(256, 1), 8)

    def test_non_power_of_two_rounds_up(self):
        # max(46000, 32914) = 46000; log2(46000) ~= 15.49 -> 16
        self.assertEqual(pyramid.max_level(46000, 32914), 16)

    def test_rejects_degenerate(self):
        with self.assertRaises(ValueError):
            pyramid.max_level(0, 100)


class LevelSizeTests(SimpleTestCase):
    def test_max_level_is_full_res(self):
        W, H = 46000, 32914
        mx = pyramid.max_level(W, H)
        self.assertEqual(pyramid.level_size(W, H, mx), (W, H))

    def test_level_zero_is_one_pixel(self):
        W, H = 46000, 32914
        mx = pyramid.max_level(W, H)
        self.assertEqual(pyramid.level_size(W, H, 0, mx), (1, 1))

    def test_each_level_halves_rounding_up(self):
        W, H = 5000, 3000
        mx = pyramid.max_level(W, H)
        for level in range(1, mx + 1):
            w_hi, h_hi = pyramid.level_size(W, H, level, mx)
            w_lo, h_lo = pyramid.level_size(W, H, level - 1, mx)
            self.assertEqual(w_lo, math.ceil(w_hi / 2))
            self.assertEqual(h_lo, math.ceil(h_hi / 2))


class TileGridTests(SimpleTestCase):
    def test_grid_matches_ceil_div(self):
        W, H, T = 46000, 32914, 256
        mx = pyramid.max_level(W, H)
        w_l, h_l = pyramid.level_size(W, H, mx, mx)
        cols, rows = pyramid.tile_grid(W, H, mx, T, mx)
        self.assertEqual(cols, math.ceil(w_l / T))
        self.assertEqual(rows, math.ceil(h_l / T))

    def test_total_tiles_near_four_thirds_estimate(self):
        W, H, T = 46000, 32914, 256
        exact = pyramid.total_tiles(W, H, T)
        estimate = (4 / 3) * (W * H) / (T * T)
        self.assertLess(abs(exact - estimate) / estimate, 0.05)
        # Sanity: CMU-1-sized slide is roughly 30k tiles.
        self.assertGreater(exact, 20_000)
        self.assertLess(exact, 40_000)

    def test_iter_tiles_count_matches_total(self):
        W, H, T = 4000, 2500, 256
        self.assertEqual(
            sum(1 for _ in pyramid.iter_tiles(W, H, T)),
            pyramid.total_tiles(W, H, T),
        )


class TileBoundsTests(SimpleTestCase):
    def test_interior_tile_has_full_overlap_skirt(self):
        W, H, T, V = 4000, 4000, 256, 1
        tb = pyramid.tile_bounds(W, H, pyramid.max_level(W, H), 1, 1, T, V)
        self.assertEqual(tb.stored_width, T + 2 * V)
        self.assertEqual(tb.stored_height, T + 2 * V)

    def test_origin_tile_has_no_top_left_overlap(self):
        W, H, T, V = 4000, 4000, 256, 1
        mx = pyramid.max_level(W, H)
        tb = pyramid.tile_bounds(W, H, mx, 0, 0, T, V, mx)
        self.assertEqual(tb.stored_x0, 0)
        self.assertEqual(tb.stored_y0, 0)
        self.assertEqual(tb.stored_x1, T + V)  # neighbour to the right

    def test_content_tiles_tile_the_level_exactly(self):
        W, H, T = 3000, 1800, 256
        mx = pyramid.max_level(W, H)
        cols, rows = pyramid.tile_grid(W, H, mx, T, mx)
        w_l, h_l = pyramid.level_size(W, H, mx, mx)
        covered = 0
        for row in range(rows):
            for col in range(cols):
                tb = pyramid.tile_bounds(W, H, mx, col, row, T, 1, mx)
                covered += (tb.content_x1 - tb.content_x0) * (
                    tb.content_y1 - tb.content_y0
                )
        self.assertEqual(covered, w_l * h_l)

    def test_rejects_out_of_grid(self):
        W, H, T = 3000, 1800, 256
        with self.assertRaises(ValueError):
            pyramid.tile_bounds(W, H, pyramid.max_level(W, H), 9999, 0, T)


class PropertyTests(SimpleTestCase):
    def test_random_slides_are_internally_consistent(self):
        rng = random.Random(42)
        for _ in range(50):
            W = rng.randint(1, 120_000)
            H = rng.randint(1, 120_000)
            T = rng.choice([256, 512])
            mx = pyramid.max_level(W, H)
            self.assertEqual(pyramid.level_size(W, H, mx, mx), (W, H))
            # total_tiles equals the sum over levels of the grid areas
            by_level = sum(
                c * r
                for L in range(mx + 1)
                for c, r in [pyramid.tile_grid(W, H, L, T, mx)]
            )
            self.assertEqual(by_level, pyramid.total_tiles(W, H, T))
