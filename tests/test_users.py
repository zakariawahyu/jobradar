"""Tests for :mod:`jobradar.users`."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jobradar.users import UserStore, Workspace, hash_password, verify_password


class PasswordTest(unittest.TestCase):
    def test_round_trip(self):
        encoded = hash_password("s3cret-password")
        self.assertTrue(verify_password("s3cret-password", encoded))
        self.assertFalse(verify_password("wrong", encoded))

    def test_same_password_gets_distinct_salts(self):
        self.assertNotEqual(hash_password("same"), hash_password("same"))

    def test_malformed_hash_is_rejected(self):
        self.assertFalse(verify_password("x", "not-a-hash"))
        self.assertFalse(verify_password("x", "md5$1$aa$bb"))


class UserStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = UserStore(Path(self._tmp.name) / "users.db")
        self.addCleanup(self.store.close)

    def test_create_and_verify(self):
        user = self.store.create_user("A@Example.com", "password1", "Ada")
        self.assertEqual(user["email"], "a@example.com")
        found = self.store.verify("a@example.com", "password1")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], user["id"])
        self.assertIsNone(self.store.verify("a@example.com", "nope"))

    def test_duplicate_email_is_rejected(self):
        self.store.create_user("dup@example.com", "password1")
        with self.assertRaises(ValueError):
            self.store.create_user("dup@example.com", "password2")

    def test_invalid_email_and_short_password(self):
        with self.assertRaises(ValueError):
            self.store.create_user("not-an-email", "password1")
        with self.assertRaises(ValueError):
            self.store.create_user("ok@example.com", "123")

    def test_sessions_live_and_die(self):
        user = self.store.create_user("s@example.com", "password1")
        token = self.store.create_session(user["id"])
        self.assertEqual(self.store.session(token)["id"], user["id"])
        self.store.destroy_session(token)
        self.assertIsNone(self.store.session(token))

    def test_expired_session_is_dropped(self):
        user = self.store.create_user("e@example.com", "password1")
        token = self.store.create_session(user["id"], ttl=-1)
        self.assertIsNone(self.store.session(token))
        self.assertIsNone(self.store.session("unknown-token"))


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.config = self.base / "config"
        self.config.mkdir()
        (self.config / "profile.yaml").write_text(
            "name: Test User\ntitles_primary: [staff export import]\n", encoding="utf-8"
        )
        (self.config / "sources.yaml").write_text(
            "app:\n  cache_path: data/shared.sqlite3\n  output_dir: data/out\n"
            "sources:\n  - id: kalibrr\n    name: Kalibrr\n",
            encoding="utf-8",
        )
        self.ws = Workspace(self.base / "data", "user1").ensure(self.config)

    def test_seeds_profile_and_rewrites_paths(self):
        self.assertTrue(self.ws.profile_path.exists())
        text = self.ws.sources_path.read_text(encoding="utf-8")
        self.assertNotIn("data/shared.sqlite3", text)
        self.assertIn(self.ws.cache_path.as_posix(), text)
        self.assertIn(self.ws.out_dir.as_posix(), text)

    def test_profile_round_trip(self):
        self.ws.save_profile({"name": "Baru", "titles_primary": ["admin logistik"]})
        self.assertEqual(self.ws.profile_dict()["name"], "Baru")

    def test_paths_are_isolated_per_user(self):
        other = Workspace(self.base / "data", "user2")
        self.assertNotEqual(other.cache_path, self.ws.cache_path)
        self.assertNotEqual(other.out_dir, self.ws.out_dir)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
