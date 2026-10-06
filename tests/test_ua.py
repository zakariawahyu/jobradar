"""Tests for :mod:`jobradar.http.ua`."""

from __future__ import annotations

import importlib.util
import unittest

from jobradar.http.ua import random_profile


class AcceptEncodingTest(unittest.TestCase):
    def test_only_advertises_decodable_encodings(self):
        encoding = random_profile().as_headers()["Accept-Encoding"]
        self.assertIn("gzip", encoding)
        self.assertIn("deflate", encoding)
        # httpx can only decode Brotli when the optional package is installed.
        # Advertising ``br`` without it makes servers send bodies we then read
        # as binary garbage -> every parser sees an empty page.
        if not (importlib.util.find_spec("brotli") or importlib.util.find_spec("brotlicffi")):
            self.assertNotIn("br", encoding)

    def test_profile_still_looks_like_a_browser(self):
        headers = random_profile().as_headers()
        self.assertIn("User-Agent", headers)
        self.assertIn("Accept-Language", headers)


if __name__ == "__main__":
    unittest.main()
