"""Avvia la topologia di prova con gateway, satelliti e Ryu."""

from ipaddress import IPv4Network
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from uuid import uuid4

from mininet.cli import CLI # type: ignore
from mininet.net import Mininet # type: ignore

PROJECT_ROOT = Path(__file__).resolve().parent
TEST_CATALOG = PROJECT_ROOT / "assets" / "iris2_scenario_test.json"
RYU_APP = PROJECT_ROOT / "src" / "classes" / "ryucontroller.py"

from main_controller import (
    OBSERVER,
    OPENFLOW_PORT,
    command,
    configure_switch,
    wait_for_messages,
)
from src.classes.gateway import Gateway, GatewayRadioConfig, GatewaySwitch
from src.classes.position import GeoPosition
from src.classes.satellite import SatelliteSwitch
from src.classes.scenario import _load_constellation


def main() -> None:
    radio = GatewayRadioConfig(antenna_count=2, max_active_satellites=2, min_elevation_deg=10)
    gateway1 = Gateway("gw1", "Gateway 1", GeoPosition(45.46, 9.19, 0.12), radio)
    gateway2 = Gateway("gw2", "Gateway 2", GeoPosition(41.90, 12.50, 0.02), radio)
    constellation = _load_constellation(TEST_CATALOG)
    satellite1, satellite2 = list(constellation.satellites.values())[:2]

    prefix = f"lc{uuid4().hex[:6]}"
    switch_options = dict(protocols="OpenFlow13", failMode="secure", inband=True)
    net = Mininet(controller=None)

    try:
        ryu_host = net.addHost("ryu", ip=None)

        gw1 = net.addSwitch(
            f"{prefix}g1", cls=GatewaySwitch, gateway=gateway1,
            dpid="0000000100000001", **switch_options,
        )
        gw2 = net.addSwitch(
            f"{prefix}g2", cls=GatewaySwitch, gateway=gateway2,
            dpid="0000000100000002", **switch_options,
        )
        sat1 = net.addSwitch(
            f"{prefix}s1", cls=SatelliteSwitch, satellite=satellite1, **switch_options,
        )
        sat2 = net.addSwitch(
            f"{prefix}s2", cls=SatelliteSwitch, satellite=satellite2, **switch_options,
        )
        h_a = net.addHost("ha", ip="10.0.0.1/24")
        h_b = net.addHost("hb", ip="10.0.0.2/24")

        net.addLink(ryu_host, gw1)
        net.addLink(ryu_host, gw2)
        net.addLink(h_a, gw1)
        net.addLink(gw1, sat1)
        net.addLink(sat1, sat2)
        net.addLink(sat2, gw2)
        net.addLink(gw2, h_b)

        net.start()
        for label, switch in (("GW1", gw1), ("GW2", gw2), ("SAT1", sat1), ("SAT2", sat2)):
            print(f"{label} → {switch.name} (DPID {switch.dpid})")

        # Prendi le due interfacce dal lato di ryu_host.
        [(ryu_to_gw1, _)] = ryu_host.connectionsTo(gw1)
        [(ryu_to_gw2, _)] = ryu_host.connectionsTo(gw2)

        namespace = ("mnexec", "-a", str(ryu_host.pid))
        control_subnet = IPv4Network("198.18.92.0/28")
        targets = [
            (gw1, ryu_to_gw1),
            (gw2, ryu_to_gw2),
            (sat1, ryu_to_gw2),
            (sat2, ryu_to_gw2),
        ]

        # Ogni interfaccia risponde ad ARP per i propri indirizzi.
        command(*namespace, "sysctl", "-qw", "net.ipv4.conf.all.arp_ignore=1")
        for switch, _ in targets:
            command("sysctl", "-qw", f"net.ipv4.conf.{switch.name}.arp_ignore=1")

        with TemporaryDirectory(prefix="leonida-gateways-") as directory:
            log = Path(directory) / "ryu.log"
            log.touch()

            with ryu_host.popen([
                "ryu-manager",
                "--ofp-listen-host", "0.0.0.0",
                "--ofp-tcp-listen-port", str(OPENFLOW_PORT),
                "--log-file", str(log),
                "--use-stderr",
                str(RYU_APP), str(OBSERVER),
            ], stdout=None, stderr=None) as ryu:
                try:
                    for slot, (switch, intf) in enumerate(targets, start=1):
                        configure_switch(
                            slot, switch, namespace, intf.name, control_subnet,
                            inactivity_probe_ms=0, max_backoff_ms=2000,
                        )

                    expected = [
                        f"RX OFPSwitchFeatures dpid={int(switch.dpid, 16)} "
                        for switch, _ in targets
                    ]
                    wait_for_messages(ryu, log, *expected)
                    # In OVS 2.13 il cambio di backoff riapplica la configurazione
                    # della sonda quando le sessioni OpenFlow sono gia attive.
                    updates = ["ovs-vsctl"]
                    for switch, _ in targets:
                        updates.extend((
                            "--", "set", "Controller", switch.name,
                            "inactivity_probe=0", "max_backoff=1000",
                        ))
                    command(*updates)
                    CLI(net)
                finally:
                    ryu.terminate()
                    try:
                        ryu.wait(timeout=5)
                    except TimeoutExpired:
                        ryu.kill()
    finally:
        net.stop()


if __name__ == "__main__":
    main()
