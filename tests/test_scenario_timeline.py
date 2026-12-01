import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

try:
    from src.classes import scenario as scenario_module
except ModuleNotFoundError as error:
    if error.name not in {"comnetsemu", "comnetsemu.net", "mininet", "mininet.node"}:
        raise
    raise unittest.SkipTest("Richiede le dipendenze ComNetsEmu della VM.") from error

from src.classes.ISP_manager import ISPRules


CATALOG = Path(__file__).resolve().parents[1] / "assets" / "iris2_scenario_test.json"


class ScenarioTimelineTest(unittest.TestCase):
    def test_includes_exact_end_and_initializes_and_updates_from_cache(self):
        start = datetime(2026, 11, 18, tzinfo=timezone.utc)
        timestamps = [start + timedelta(milliseconds=ms) for ms in (0, 3, 6, 7)]
        end = timestamps[-1]
        scenario = scenario_module.Scenario(CATALOG, ISPRules(5000, 3))
        self.addCleanup(scenario.close)

        bridge_names = set()

        def add_switch(name, **kwargs):
            bridge_names.add(name)
            return SimpleNamespace(name=name)

        network = Mock()
        network.addSwitch.side_effect = add_switch
        manager = Mock(spec=scenario_module.ISPManager)
        manager.apply_links.side_effect = lambda links, *_args, **_kwargs: dict(links)

        with ExitStack() as stack:
            stack.enter_context(patch.object(scenario_module, "getuid", return_value=0))
            stack.enter_context(patch.object(scenario_module, "_ovs_bridges", return_value=bridge_names))
            create_network = stack.enter_context(
                patch.object(scenario_module, "Containernet", return_value=network)
            )
            stack.enter_context(patch.object(scenario_module, "ISPManager", return_value=manager))
            timeline = scenario.precalculate(
                "2026-11-18T01:00:00+01:00", end, timedelta(milliseconds=3)
            )
            self.assertEqual(list(timeline), timestamps)
            self.assertEqual(timeline[end].utc, end)
            self.assertTrue(timeline[end].positions_km)
            self.assertTrue(timeline[end].links_km)
            create_network.assert_not_called()

            stack.enter_context(
                patch.object(scenario_module, "_sample_positions", side_effect=AssertionError),
            )
            stack.enter_context(patch.object(scenario_module, "select_links", side_effect=AssertionError))
            self.assertEqual(scenario.init(start), timeline[start].links_km)
            self.assertEqual(scenario.update(end), timeline[end].links_km)
            self.assertEqual(scenario.epoch, end)
            self.assertIs(scenario.positions_km, timeline[end].positions_km)
            self.assertIs(scenario.constellation, scenario.prepared_constellation)
            self.assertEqual(manager.apply_links.call_args_list, [
                call(timeline[start].links_km, scenario.switches, switches_started=False),
                call(timeline[end].links_km, scenario.switches, switches_started=True),
            ])

        scenario.close()
        self.assertIs(scenario.timeline, timeline)
