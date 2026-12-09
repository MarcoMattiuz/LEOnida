import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from src.classes.ISL_manager import ISLManager, ISLRules


class DynamicISLTest(unittest.TestCase):
    def test_dynamic_links_keep_selected_pairs_and_replace_removed_pairs(self):
        switches = {norad_id: Mock() for norad_id in (1, 2, 3)}
        for norad_id, switch in switches.items():
            switch.name = f"sat{norad_id}"
            switch.pexec.return_value = ("", "", 0)
            switch.intfOpts.return_value = ""

        network = Mock(links=[])

        def add_link(first, second):
            link = SimpleNamespace(
                intf1=SimpleNamespace(node=first, name=f"{first.name}-eth1"),
                intf2=SimpleNamespace(node=second, name=f"{second.name}-eth1"),
            )
            network.links.append(link)
            return link

        network.addLink.side_effect = add_link
        network.delLink.side_effect = network.links.remove
        manager = ISLManager(network, ISLRules(6500, 4))
        first_state = {(1, 2): 1200.0}

        self.assertEqual(manager.apply_links(first_state, switches, switches_started=False), first_state)
        original_link, = network.links
        self.assertEqual(manager.apply_links(first_state, switches, switches_started=True), first_state)
        network.addLink.assert_called_once_with(switches[1], switches[2])
        network.delLink.assert_not_called()

        second_state = {(1, 3): 1300.0}
        self.assertEqual(manager.apply_links(second_state, switches, switches_started=True), second_state)
        network.delLink.assert_called_once_with(original_link)
        self.assertEqual(network.addLink.call_args_list, [
            call(switches[1], switches[2]),
            call(switches[1], switches[3]),
        ])


if __name__ == "__main__":
    unittest.main()
