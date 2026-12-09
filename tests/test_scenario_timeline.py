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

from src.classes.ISL_manager import ISLRules


CATALOG = Path(__file__).resolve().parents[1] / "assets" / "iris2_scenario_test.json"


class ScenarioTimelineTest(unittest.TestCase):
    def test_includes_exact_end_and_initializes_and_updates_from_cache(self):
        start = datetime(2026, 11, 18, tzinfo=timezone.utc)
        timestamps = [start + timedelta(milliseconds=ms) for ms in (0, 3, 6, 7)]
        end = timestamps[-1]
        scenario = scenario_module.Scenario(CATALOG, ISLRules(5000, 3))
        self.addCleanup(scenario.close)

        bridge_names = set()

        def add_switch(name, **kwargs):
            bridge_names.add(name)
            return SimpleNamespace(name=name)

        network = Mock()
        network.addSwitch.side_effect = add_switch
        manager = Mock(spec=scenario_module.ISLManager)
        manager.apply_links.side_effect = lambda links, *_args, **_kwargs: dict(links)
        fabric = Mock(spec=scenario_module.ISLFabric)
        fabric.activate_links.side_effect = dict

        with ExitStack() as stack:
            stack.enter_context(patch.object(scenario_module, "getuid", return_value=0))
            stack.enter_context(patch.object(scenario_module, "_ovs_bridges", return_value=bridge_names))
            create_network = stack.enter_context(
                patch.object(scenario_module, "Containernet", return_value=network)
            )
            stack.enter_context(patch.object(scenario_module, "ISLManager", return_value=manager))
            create_fabric = stack.enter_context(patch.object(scenario_module, "ISLFabric", return_value=fabric))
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
            self.assertIs(scenario.precalculate(start, end, timedelta(milliseconds=3)), timeline)
            self.assertEqual(scenario.init(start), timeline[start].links_km)
            self.assertEqual(scenario.update(end), timeline[end].links_km)
            self.assertEqual(scenario.epoch, end)
            self.assertIs(scenario.positions_km, timeline[end].positions_km)
            self.assertIs(scenario.constellation, scenario.prepared_constellation)
            network.addHost.assert_not_called()
            create_fabric.assert_not_called()
            self.assertEqual(manager.apply_links.call_args_list, [
                call(timeline[start].links_km, scenario.switches, switches_started=False),
                call(timeline[end].links_km, scenario.switches, switches_started=True),
            ])

            switches = scenario.switches
            self.assertEqual(scenario.prepare_network(end), timeline[end].links_km)
            self.assertIs(scenario.switches, switches)
            create_network.assert_called_once()
            manager.apply_links.assert_called_with({}, switches, switches_started=True)
            fabric.start.assert_called_once()
            fabric.activate_links.assert_called_once_with(timeline[end].links_km)

        scenario.close()
        self.assertIs(scenario.timeline, timeline)

    def test_epoch_sender_uses_first_switch_and_reports_applied_states(self):
        start = datetime(2026, 11, 18, tzinfo=timezone.utc)
        step = timedelta(seconds=30)
        end = start + step
        scenario = scenario_module.Scenario(CATALOG, ISLRules(5000, 3), ryu_port=6653)
        self.addCleanup(scenario.close)

        added_switches = []
        bridge_names = set()

        def add_switch(name, **kwargs):
            switch = SimpleNamespace(name=name)
            added_switches.append(switch)
            bridge_names.add(name)
            return switch

        def apply_links(links, *_args, **_kwargs):
            return dict(links)

        network = Mock()
        network.addSwitch.side_effect = add_switch
        manager = Mock(spec=scenario_module.ISLManager)
        manager.apply_links.side_effect = apply_links
        sender = Mock()
        sender.publish.side_effect = lambda epoch: self.assertEqual(scenario.epoch, epoch)
        events = Mock()
        events.attach_mock(manager.apply_links, "apply_links")
        events.attach_mock(network.start, "network_start")
        events.attach_mock(sender.publish, "publish")
        events.attach_mock(sender.close, "sender_close")
        events.attach_mock(network.stop, "network_stop")

        with ExitStack() as stack:
            stack.enter_context(patch.object(scenario_module, "getuid", return_value=0))
            stack.enter_context(patch.object(scenario_module, "_ovs_bridges", return_value=bridge_names))
            stack.enter_context(patch.object(scenario_module, "Containernet", return_value=network))
            stack.enter_context(patch.object(scenario_module, "ISLManager", return_value=manager))
            create_sender = stack.enter_context(patch.object(scenario_module, "EpochSender", return_value=sender))

            timeline = scenario.precalculate(start, end, step)
            create_sender.assert_not_called()
            scenario.init(start)
            switches = scenario.switches

            network.addHost.assert_called_once()
            self.assertEqual(network.addHost.call_args.kwargs["ip"], "192.0.2.1/24")
            network.addLink.assert_called_once_with(network.addHost.return_value, added_switches[0])
            create_sender.assert_called_once()
            host, run_id = create_sender.call_args.args
            self.assertIs(host, network.addHost.return_value)
            self.assertRegex(run_id, r"^[0-9a-f]{32}$")

            manager.apply_links.side_effect = RuntimeError("Errore OVS")
            with self.assertRaisesRegex(RuntimeError, "Errore OVS"):
                scenario.update(end)
            self.assertEqual(scenario.epoch, start)
            sender.publish.assert_called_once_with(start)

            manager.apply_links.side_effect = apply_links
            scenario.update(end)
            scenario.update(start)
            scenario.close()

        self.assertEqual(events.mock_calls, [
            call.apply_links(timeline[start].links_km, switches, switches_started=False),
            call.network_start(),
            call.publish(start),
            call.apply_links(timeline[end].links_km, switches, switches_started=True),
            call.apply_links(timeline[end].links_km, switches, switches_started=True),
            call.publish(end),
            call.apply_links(timeline[start].links_km, switches, switches_started=True),
            call.publish(start),
            call.sender_close(),
            call.network_stop(),
        ])

    def test_prepared_timeline_reuses_switches_and_publishes_after_activation(self):
        start = datetime(2026, 11, 18, tzinfo=timezone.utc)
        step = timedelta(seconds=10)
        middle, end = start + step, start + 2 * step
        first_pair = (330001, 330083)
        second_pair = (330083, 330149)
        third_pair = (330149, 330231)
        first_links = {first_pair: 500.0}
        second_links = {second_pair: 600.0}
        third_links = {third_pair: 700.0}
        links_by_epoch = {start: first_links, middle: second_links, end: third_links}
        scenario = scenario_module.Scenario(CATALOG, ISLRules(5000, 3), ryu_port=6653)

        bridge_names = set()

        def add_switch(name, **_kwargs):
            bridge_names.add(name)
            return SimpleNamespace(name=name)

        def calculate_state(_constellation, epoch):
            return scenario_module.ScenarioState(epoch, {}, links_by_epoch[epoch])

        network = Mock()
        network.addSwitch.side_effect = add_switch
        fabric = Mock(spec=scenario_module.ISLFabric)
        fabric.activate_links.side_effect = dict
        sender = Mock()
        sender.publish.side_effect = lambda epoch: self.assertEqual(scenario.epoch, epoch)
        events = Mock()
        events.attach_mock(fabric.start, "fabric_start")
        events.attach_mock(fabric.activate_links, "activate_links")
        events.attach_mock(fabric.close, "fabric_close")
        events.attach_mock(network.start, "network_start")
        events.attach_mock(sender.publish, "publish")
        events.attach_mock(network.stop, "network_stop")

        with ExitStack() as stack:
            stack.enter_context(patch.object(scenario_module, "getuid", return_value=0))
            stack.enter_context(patch.object(scenario_module, "_ovs_bridges", return_value=bridge_names))
            create_network = stack.enter_context(patch.object(scenario_module, "Containernet", return_value=network))
            create_manager = stack.enter_context(patch.object(scenario_module, "ISLManager"))
            create_fabric = stack.enter_context(patch.object(scenario_module, "ISLFabric", return_value=fabric))
            stack.enter_context(patch.object(scenario_module, "EpochSender", return_value=sender))
            stack.enter_context(patch.object(scenario, "_calculate_state", side_effect=calculate_state))
            stack.callback(scenario.close)

            scenario.precalculate(start, middle, step)
            self.assertEqual(scenario.prepare_network(start), first_links)
            switches = scenario.switches
            self.assertEqual(scenario.update(middle), second_links)

            scenario.precalculate(middle, end, step)
            self.assertEqual(scenario.prepare_network(middle), second_links)
            self.assertIs(scenario.network, network)
            self.assertIs(scenario.switches, switches)
            self.assertEqual(scenario.update(end), third_links)
            create_network.assert_called_once()
            create_fabric.assert_called_once()
            name, fabric_switches, max_degree = create_fabric.call_args.args
            self.assertRegex(name, r"^l[0-9a-f]{4}f$")
            self.assertIs(fabric_switches, switches)
            self.assertEqual(max_degree, 3)
            self.assertEqual(network.addSwitch.call_count, len(switches))
            create_manager.assert_not_called()

            fabric.activate_links.side_effect = RuntimeError("Errore attivazione OVS")
            with self.assertRaisesRegex(RuntimeError, "Errore attivazione OVS"):
                scenario.update(middle)
            self.assertIsNone(scenario.network)
            self.assertIsNone(scenario.epoch)

        self.assertEqual(events.mock_calls, [
            call.network_start(),
            call.fabric_start(),
            call.activate_links(first_links),
            call.publish(start),
            call.activate_links(second_links),
            call.publish(middle),
            call.activate_links(second_links),
            call.publish(middle),
            call.activate_links(third_links),
            call.publish(end),
            call.activate_links(second_links),
            call.fabric_close(),
            call.network_stop(),
        ])
