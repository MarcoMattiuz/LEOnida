import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.classes.isl_fabric import ISLFabric


class ISLFabricTest(unittest.TestCase):
    def setUp(self):
        switches = {
            norad_id: SimpleNamespace(name=f"s{norad_id}")
            for norad_id in (1, 2, 3, 4)
        }
        self.fabric = ISLFabric("lsf", switches, 2)
        patch_run = patch.object(self.fabric, "_run", side_effect=self.run_command)
        self.command = patch_run.start()
        self.addCleanup(patch_run.stop)
        self.ports = {}

    def run_command(self, *args, **kwargs):
        if args[:2] == ("ovs-vsctl", "--timeout=45"):
            for index, value in enumerate(args):
                if value.startswith("ofport_request="):
                    self.ports[args[index - 3]] = int(value.split("=")[1])
        elif args[-2:] == ("list", "Interface"):
            return json.dumps({"headings": ["name", "ofport"], "data": list(self.ports.items())})
        elif "get" in args:
            return self.fabric._owner
        return ""

    def test_patch_ports_are_bounded_and_surviving_links_keep_their_slot(self):
        self.fabric.start()
        self.assertEqual(len(self.ports), 16)
        self.assertEqual(self.ports["s1p0"], 0x8000)
        self.assertEqual(self.ports["s1f0"], 1)

        self.command.reset_mock()
        first = {(1, 2): 1200.0, (1, 3): 1300.0}
        self.assertEqual(self.fabric.activate_links(first), first)
        self.assertEqual(
            self.command.call_args.args,
            ("ovs-ofctl", "-O", "OpenFlow14", "--bundle", "replace-flows", "lsf", "-"),
        )
        self.assertEqual(set(self.command.call_args.kwargs["data"].splitlines()), {
            "priority=100,in_port=1,actions=output:3",
            "priority=100,in_port=3,actions=output:1",
            "priority=100,in_port=2,actions=output:5",
            "priority=100,in_port=5,actions=output:2",
        })

        second = {(1, 3): 1000.0, (1, 4): 1300.0}
        self.fabric.activate_links(second)
        self.assertEqual(set(self.command.call_args.kwargs["data"].splitlines()), {
            "priority=100,in_port=2,actions=output:5",
            "priority=100,in_port=5,actions=output:2",
            "priority=100,in_port=1,actions=output:7",
            "priority=100,in_port=7,actions=output:1",
        })

        self.command.reset_mock()
        self.fabric.activate_links({(1, 3): 900.0, (1, 4): 1200.0})
        self.command.assert_not_called()
        self.fabric.activate_links({})
        self.assertEqual(self.command.call_args.kwargs["data"], "")

    def test_rejects_excess_edges_without_modifying_the_data_plane(self):
        self.fabric.start()
        self.command.reset_mock()
        with self.assertRaises(ValueError):
            self.fabric.activate_links({(1, 2): 1.0, (1, 3): 2.0, (1, 4): 3.0})
        self.command.assert_not_called()

    def test_close_releases_the_satellite_patch_ports_and_the_fabric(self):
        self.fabric.start()
        self.command.reset_mock()
        self.fabric.close()
        args = self.command.call_args.args
        self.assertEqual(args[-4:], ("--", "--if-exists", "del-br", "lsf"))
        self.assertEqual(args.count("del-port"), 8)
        self.command.reset_mock()
        self.fabric.close()
        self.command.assert_not_called()
