import json
import unittest
from datetime import datetime, timedelta, timezone
from email.message import Message
from http import HTTPStatus
from io import BytesIO
from threading import Condition
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from src.web import web_demo


START = datetime(2026, 11, 18, tzinfo=timezone.utc)


def as_utc(value):
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


class RecordedScenario:
    """Provide prepared states and record when they are applied to the network."""

    def __init__(self):
        satellites = {
            1: SimpleNamespace(OBJECT_NAME="Satellite 1"),
            2: SimpleNamespace(OBJECT_NAME="Satellite 2"),
        }
        self.prepared_constellation = SimpleNamespace(satellites=satellites)
        self.constellation = None
        self.network = None
        self.timeline = {}
        self.applied = []
        self.condition = Condition()

    def precalculate(self, start_utc, end_utc, step):
        start, end = as_utc(start_utc), as_utc(end_utc)
        intervals = (end - start + step - timedelta(microseconds=1)) // step
        epochs = [min(start + index * step, end) for index in range(intervals + 1)]
        self.timeline = {
            utc: SimpleNamespace(
                utc=utc,
                positions_km={1: (index, 0, 0), 2: (1, 0, 0)},
                links_km={(1, 2): 5} if index % 2 else {},
            )
            for index, utc in enumerate(epochs)
        }
        return self.timeline

    def prepare_network(self, utc):
        if self.network is None:
            self.network = object()
            self.constellation = self.prepared_constellation
        return self.record("prepare", utc)

    def update(self, utc):
        return self.record("update", utc)

    def record(self, action, utc):
        state = self.timeline[as_utc(utc)]
        self.positions_km = state.positions_km
        with self.condition:
            self.applied.append((action, state.utc, monotonic()))
            self.condition.notify_all()
        return state.links_km

    def wait_for_calls(self, count, timeout):
        with self.condition:
            return self.condition.wait_for(lambda: len(self.applied) >= count, timeout)

    def close(self):
        self.network = None
        self.constellation = None


class WebTimelineTest(unittest.TestCase):
    def create_web_scenario(self, uid=0):
        orbit_paths = patch.object(web_demo, "_orbit_paths", return_value=[])
        orbit_paths.start()
        self.addCleanup(orbit_paths.stop)
        scenario = RecordedScenario()
        with patch.object(web_demo, "getuid", return_value=uid):
            web = web_demo.WebScenario(scenario, START.isoformat())
        self.addCleanup(web.close)
        return scenario, web

    def assert_snapshot(self, web, index, utc, *, playing=False):
        snapshot = json.loads(web.snapshot)
        self.assertEqual(snapshot["timeline"]["index"], index)
        self.assertEqual(snapshot["timeline"]["playing"], playing)
        self.assertEqual(as_utc(snapshot["epoch_utc"]), utc)
        self.assertEqual(snapshot["satellites"][0]["position_ecef_m"], [1000 * index, 0, 0])
        self.assertEqual(snapshot["links"], [[1, 2]] if index % 2 else [])
        return snapshot

    def test_playback_waits_between_steps_pauses_and_reaches_exact_end(self):
        scenario, web = self.create_web_scenario()
        first = START + timedelta(milliseconds=500)
        second = START + timedelta(seconds=1)
        end = START + timedelta(milliseconds=1100)
        web.configure(START.isoformat(), end.isoformat(), 500)

        self.assertTrue(self.assert_snapshot(web, 0, START)["timeline"]["network_ready"])
        self.assertEqual([(action, utc) for action, utc, _ in scenario.applied], [("prepare", START)])
        network = scenario.network
        web.playback(True)
        self.assertFalse(scenario.wait_for_calls(2, 0.1))
        self.assertTrue(scenario.wait_for_calls(2, 5))

        web.playback(False)
        self.assert_snapshot(web, 1, first)
        self.assertFalse(scenario.wait_for_calls(3, 0.6))
        resumed = monotonic()
        web.playback(True)
        self.assertTrue(scenario.wait_for_calls(4, 5))
        self.assert_snapshot(web, 3, end)

        self.assertEqual(
            [(action, utc) for action, utc, _ in scenario.applied],
            [("prepare", START), ("update", first), ("update", second), ("update", end)],
        )
        self.assertIs(scenario.network, network)
        _, _, applied_times = zip(*scenario.applied)
        self.assertGreaterEqual(applied_times[1] - applied_times[0], 0.45)
        self.assertGreaterEqual(applied_times[2] - resumed, 0.45)
        self.assertGreaterEqual(applied_times[3] - applied_times[2], 0.08)

    def test_playback_speed_scales_the_remaining_wait_without_changing_epochs(self):
        scenario, web = self.create_web_scenario()
        end = START + timedelta(seconds=25)
        web.configure(START, end, 10000)
        self.assertEqual(self.assert_snapshot(web, 0, START)["timeline"]["speed"], 1)
        network = scenario.network

        with web._condition, patch.object(web_demo, "monotonic", return_value=100.0) as clock:
            web.playback(speed=10)
            self.assertEqual(self.assert_snapshot(web, 0, START)["timeline"]["speed"], 10)
            self.assertEqual(len(scenario.applied), 1)

            web.playback(True)
            self.assertEqual(web._deadline, 101.0)
            clock.return_value = 100.5
            web.playback(speed=5)
            self.assertEqual(web._deadline, 101.5)
            snapshot = self.assert_snapshot(web, 0, START, playing=True)
            self.assertEqual(snapshot["timeline"]["speed"], 5)
            self.assertEqual(snapshot["timeline"]["step_ms"], 10000)
            self.assertEqual(snapshot["timeline"]["sample_count"], 4)
            web.playback(False)

        web.seek(3)
        self.assertEqual(self.assert_snapshot(web, 3, end)["timeline"]["speed"], 5)
        web.configure(START, end, 10000)
        self.assertEqual(self.assert_snapshot(web, 0, START)["timeline"]["speed"], 5)
        self.assertIs(scenario.network, network)
        self.assertEqual(
            [(action, utc) for action, utc, _ in scenario.applied],
            [("prepare", START), ("update", end), ("prepare", START)],
        )

    def test_default_timeline_prepares_the_network_on_first_seek(self):
        scenario, web = self.create_web_scenario()
        self.assertIsNone(scenario.network)
        self.assert_snapshot(web, 0, START)

        web.seek(1)
        network = scenario.network
        web.seek(0)
        self.assertIsNotNone(network)
        self.assertIs(scenario.network, network)
        self.assertEqual(
            [(action, utc) for action, utc, _ in scenario.applied],
            [("prepare", START + timedelta(milliseconds=web_demo.DEFAULT_STEP_MS)), ("update", START)],
        )

    def test_configuration_failure_reports_error_and_preserves_previous_timeline(self):
        scenario, web = self.create_web_scenario()
        web.seek(1)
        previous_timeline = scenario.timeline
        start = START + timedelta(hours=1)
        request = json.dumps({"start_utc": start.isoformat(), "end_utc": start.isoformat(), "step_ms": 1})
        handler = object.__new__(web_demo.PageHandler)
        handler._web_scenario = web
        handler.headers = Message()
        handler.headers["Content-Type"] = "application/json"
        handler.headers["Content-Length"] = str(len(request))
        handler.rfile = BytesIO(request.encode("utf-8"))

        def fail_preparation(_utc):
            scenario.close()
            raise ValueError("OVS error")

        with patch.object(scenario, "prepare_network", side_effect=fail_preparation):
            with patch.object(handler, "log_error"):
                status, body = handler._timeline_response("/api/configure")

        self.assertEqual(status, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.assertEqual(json.loads(body)["error"], web_demo.NETWORK_PREPARATION_ERROR)
        self.assertIs(scenario.timeline, previous_timeline)
        snapshot = self.assert_snapshot(web, 1, START + timedelta(milliseconds=web_demo.DEFAULT_STEP_MS))
        self.assertEqual(snapshot["timeline"]["error"], web_demo.NETWORK_PREPARATION_ERROR)
        self.assertIsNone(scenario.network)

        web.seek(0)
        self.assertIsNotNone(scenario.network)
        self.assertIsNone(self.assert_snapshot(web, 0, START)["timeline"]["error"])

    def test_seeks_precisely_and_replaces_the_prepared_window(self):
        scenario, web = self.create_web_scenario(uid=501)
        end = START + timedelta(milliseconds=25)
        web.configure(START.isoformat(), end.isoformat(), 10)
        for index, milliseconds in [(3, 25), (1, 10), (2, 20)]:
            with self.subTest(index=index):
                web.seek(index)
                self.assert_snapshot(web, index, START + timedelta(milliseconds=milliseconds))

        start = START + timedelta(hours=1)
        web.configure(start.isoformat(), (start + timedelta(milliseconds=1)).isoformat(), 1)
        snapshot = self.assert_snapshot(web, 0, start)
        self.assertEqual(snapshot["timeline"]["sample_count"], 2)
        self.assertEqual(snapshot["timeline"]["step_ms"], 1)
        self.assertNotIn(START, scenario.timeline)
        self.assertEqual(scenario.applied, [])


if __name__ == "__main__":
    unittest.main()
