"""Tests for :mod:`jobradar.http.limiter`."""

from __future__ import annotations

import asyncio
import random
import time
import unittest

from jobradar.http.limiter import CircuitOpen, RateLimiter


def make_limiter(**overrides) -> RateLimiter:
    limiter = RateLimiter(rng=random.Random(0), max_wait=overrides.pop("max_wait", 75.0))
    limiter.configure(
        "portal",
        base_delay=overrides.pop("base_delay", 4.0),
        max_delay=overrides.pop("max_delay", 60.0),
        jitter=overrides.pop("jitter", 0.0),
        circuit_threshold=overrides.pop("circuit_threshold", 4),
        circuit_cooldown=overrides.pop("circuit_cooldown", 120.0),
    )
    return limiter


class ConfigureTest(unittest.TestCase):
    def test_state_starts_at_base_delay(self):
        state = make_limiter(base_delay=5.0).state("portal")
        self.assertEqual(state.current_delay, 5.0)
        self.assertFalse(state.in_backoff)
        self.assertEqual(state.backoff_factor, 1.0)

    def test_configure_is_idempotent(self):
        limiter = make_limiter(base_delay=3.0)
        limiter.configure(
            "portal",
            base_delay=3.0,
            max_delay=60.0,
            jitter=0.0,
            circuit_threshold=4,
            circuit_cooldown=120.0,
        )
        self.assertIs(limiter.state("portal"), limiter.state("portal"))


class ThrottleTest(unittest.TestCase):
    def test_each_throttle_doubles_and_caps(self):
        limiter = make_limiter(base_delay=2.0, max_delay=10.0)
        state = limiter.state("portal")
        limiter.on_throttle("portal")
        self.assertEqual(state.current_delay, 4.0)
        limiter.on_throttle("portal")
        self.assertEqual(state.current_delay, 8.0)
        limiter.on_throttle("portal")
        self.assertEqual(state.current_delay, 10.0)  # capped at max_delay
        self.assertEqual(state.throttled, 3)
        self.assertEqual(state.backoff_factor, 5.0)

    def test_retry_after_wins_when_larger(self):
        limiter = make_limiter(base_delay=2.0, max_delay=300.0)
        limiter.on_throttle("portal", retry_after=100.0)
        self.assertAlmostEqual(limiter.state("portal").current_delay, 115.0, delta=0.01)

    def test_throttle_pushes_the_next_slot_out(self):
        limiter = make_limiter(base_delay=2.0, max_delay=60.0)
        limiter.on_throttle("portal")
        self.assertGreater(limiter.state("portal").next_allowed, time.monotonic())

    def test_success_decays_back_to_base(self):
        limiter = make_limiter(base_delay=4.0)
        state = limiter.state("portal")
        limiter.on_throttle("portal")
        self.assertEqual(state.current_delay, 8.0)
        for _ in range(8):
            limiter.on_success("portal")
        self.assertEqual(state.current_delay, 4.0)  # never drops below base


class CircuitTest(unittest.TestCase):
    def test_consecutive_failures_open_the_breaker(self):
        limiter = make_limiter(circuit_threshold=2, circuit_cooldown=120.0)
        limiter.on_failure("portal", 500)
        limiter.on_failure("portal", 500)
        state = limiter.state("portal")
        self.assertGreater(state.circuit_open_until, time.monotonic())
        self.assertEqual(state.failures, 2)

    def test_open_circuit_raises_instead_of_hanging(self):
        limiter = make_limiter(circuit_threshold=2, circuit_cooldown=120.0, max_wait=0.0)
        limiter.on_failure("portal", 500)
        limiter.on_failure("portal", 500)
        with self.assertRaises(CircuitOpen):
            asyncio.run(limiter.acquire("portal"))

    def test_success_clears_consecutive_failures(self):
        limiter = make_limiter(circuit_threshold=2)
        limiter.on_failure("portal", 500)
        limiter.on_success("portal")
        limiter.on_failure("portal", 500)
        self.assertEqual(limiter.state("portal").circuit_open_until, 0.0)

    def test_penalize_forces_cooldown(self):
        limiter = make_limiter()
        limiter.penalize("portal", 30.0)
        self.assertGreater(limiter.state("portal").circuit_open_until, time.monotonic())

    def test_reset_circuits(self):
        limiter = make_limiter(circuit_threshold=2, circuit_cooldown=60.0)
        limiter.on_failure("portal", 500)
        limiter.on_failure("portal", 500)
        limiter.reset_circuits()
        self.assertEqual(limiter.state("portal").circuit_open_until, 0.0)


class AcquireTest(unittest.TestCase):
    def test_acquire_spaces_requests(self):
        limiter = make_limiter(base_delay=5.0, jitter=0.0)
        asyncio.run(limiter.acquire("portal"))
        state = limiter.state("portal")
        self.assertEqual(state.requests, 1)
        # The next slot is reserved one base_delay into the future.
        self.assertAlmostEqual(state.next_allowed - time.monotonic(), 5.0, delta=1.0)

    def test_snapshot_serialises_every_domain(self):
        limiter = make_limiter()
        limiter.on_throttle("portal")
        snapshot = limiter.snapshot()
        self.assertIn("portal", snapshot)
        for key in ("domain", "requests", "throttled", "current_delay", "backoff_factor"):
            self.assertIn(key, snapshot["portal"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
