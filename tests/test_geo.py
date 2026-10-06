"""Tests for :mod:`jobradar.geo` and the bundled gazetteer."""

from __future__ import annotations

import unittest

from jobradar.geo import (
    Gazetteer,
    LocationMatch,
    annotate_distance,
    default_gazetteer,
    haversine_km,
    nearby_areas,
)
from jobradar.models import Job

CENTER = (-6.2430, 106.8680)  # Cawang, Jakarta Timur


def make_job(location: str = "") -> Job:
    return Job(source="test", source_id="1", title="Staff Export Import", location_raw=location)


class HaversineTest(unittest.TestCase):
    def test_zero_distance(self):
        self.assertEqual(haversine_km(*CENTER, *CENTER), 0.0)

    def test_one_degree_of_longitude_at_the_equator(self):
        self.assertAlmostEqual(haversine_km(0.0, 0.0, 0.0, 1.0), 111.195, delta=0.5)

    def test_is_symmetric(self):
        a = haversine_km(-6.2430, 106.8680, -6.2900, 107.1500)
        b = haversine_km(-6.2900, 107.1500, -6.2430, 106.8680)
        self.assertAlmostEqual(a, b, places=9)


class GazetteerResolveTest(unittest.TestCase):
    def setUp(self):
        self.gaz = Gazetteer()

    def assert_close(self, match: LocationMatch, expected_km: float, delta: float = 0.4):
        self.assertTrue(match.matched, f"{match!r} should have matched")
        dist = haversine_km(*CENTER, match.lat, match.lon)
        self.assertAlmostEqual(dist, expected_km, delta=delta)

    def test_known_areas(self):
        self.assert_close(self.gaz.resolve("Cawang"), 0.0, delta=0.01)
        self.assert_close(self.gaz.resolve("MT Haryono"), 0.9)
        self.assert_close(self.gaz.resolve("Tebet, Jakarta Selatan"), 2.2)
        self.assert_close(self.gaz.resolve("Kuningan"), 4.6)
        self.assert_close(self.gaz.resolve("Cikarang"), 31.6, delta=0.6)

    def test_specific_key_beats_generic_city(self):
        match = self.gaz.resolve("Tebet, Jakarta Selatan")
        self.assertEqual(match.kind, "kec")
        self.assertGreater(match.confidence, 0.9)

    def test_vague_city_is_low_confidence(self):
        match = self.gaz.resolve("Jakarta")
        self.assertTrue(match.matched)
        self.assertEqual(match.kind, "city")
        self.assertTrue(match.is_vague)
        self.assertLess(match.confidence, 0.8)

    def test_noise_tokens_are_stripped(self):
        self.assertTrue(self.gaz.resolve("Kel. Tebet, Kecamatan Tebet").matched)

    def test_unknown_and_empty(self):
        for value in ("Atlantis", "Timbuktu", "", "   ", None):
            match = self.gaz.resolve(value)
            self.assertFalse(match.matched, f"{value!r} should not match")

    def test_out_of_region_cities_resolve_far(self):
        """Bandung/Surabaya used to be unmatched, leaving distance null so the
        radius filter could not drop them."""
        for value, min_km in (("Bandung", 100.0), ("Surabaya", 600.0)):
            match = self.gaz.resolve(value)
            self.assertTrue(match.matched, value)
            distance = haversine_km(*CENTER, match.lat, match.lon)
            self.assertGreater(distance, min_km)

    def test_alias_resolves(self):
        self.assertTrue(self.gaz.resolve("Tanjung Priuk").matched)

    def test_singleton_is_shared(self):
        self.assertIs(default_gazetteer(), default_gazetteer())


class AnnotateDistanceTest(unittest.TestCase):
    def test_known_location_fills_geo_fields(self):
        job = make_job("Tebet, Jakarta Selatan")
        annotate_distance(job, *CENTER)
        self.assertTrue(job.area)
        self.assertAlmostEqual(job.distance_km, 2.2, delta=0.4)
        self.assertGreaterEqual(job.geo_confidence, 0.9)
        self.assertIsNotNone(job.lat)

    def test_unknown_location_keeps_raw_text(self):
        job = make_job("Timbuktu")
        annotate_distance(job, *CENTER)
        self.assertIsNone(job.distance_km)
        self.assertEqual(job.area, "Timbuktu")
        self.assertEqual(job.geo_confidence, 0.0)

    def test_far_city_gets_a_real_distance(self):
        job = make_job("Bandung")
        annotate_distance(job, *CENTER)
        self.assertIsNotNone(job.distance_km)
        self.assertGreater(job.distance_km, 100.0)


class NearbyAreasTest(unittest.TestCase):
    def test_nearest_first_and_within_radius(self):
        areas = nearby_areas(*CENTER, 12.0)
        self.assertTrue(areas)
        labels = [label for label, _ in areas]
        self.assertIn("Cawang, Jakarta Timur", labels)
        self.assertAlmostEqual(areas[0][1], 0.0, delta=0.01)
        distances = [distance for _, distance in areas]
        self.assertEqual(distances, sorted(distances))
        self.assertTrue(all(distance <= 12.0 for distance in distances))
        self.assertNotIn("Cikarang", " ".join(labels))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
