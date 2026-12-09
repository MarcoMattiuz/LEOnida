"""Prova il controller Ryu di LEOnida con due strati di switch OpenFlow."""

from ipaddress import IPv4Network
from json import loads
from os import geteuid
from pathlib import Path
from shutil import which
from subprocess import DEVNULL, CalledProcessError, Popen, TimeoutExpired, check_output, run
from sys import executable
from tempfile import TemporaryDirectory
from uuid import uuid4

from mininet.net import Mininet
from mininet.node import OVSSwitch

from main import PROJECT_ROOT, RYU_APP, wait_for_ryu


BRANCHES = ((1, 3), (2, 4))
OPENFLOW_PORT = 6653
PROBE_PORT = 7000
OBSERVER = PROJECT_ROOT / "src" / "apps" / "openflow_observer.py"


def command(*args):
    run(args, check=True, stdout=DEVNULL, timeout=15)


def configure_switch(
    datapath_id, switch, namespace, controller_interface, subnet, *,
    inactivity_probe_ms=1000, max_backoff_ms=1000,
):
    # Una /30 per switch fa uscire la sessione dal suo bridge LOCAL.
    # Gli switch Mininet condividono la tabella di routing del sistema.
    segment = IPv4Network((int(subnet.network_address) + (datapath_id - 1) * 4, 30))
    switch_ip, controller_ip = map(str, segment.hosts())
    command(*namespace, "ip", "address", "add", f"{controller_ip}/30", "dev", controller_interface)
    command("ip", "address", "add", f"{switch_ip}/30", "dev", switch.name)
    command("ip", "link", "set", "dev", switch.name, "up")
    route = check_output(("ip", "-j", "route", "get", controller_ip), text=True, timeout=15)
    if loads(route)[0]["dev"] != switch.name:
        raise RuntimeError(f"S{datapath_id}: il percorso OpenFlow non parte da {switch.name}.")

    command(
        "ovs-vsctl", "--", "--id=@target", "create", "Controller",
        f'target="tcp:{controller_ip}:{OPENFLOW_PORT}"', "connection_mode=in-band",
        f"inactivity_probe={inactivity_probe_ms}", f"max_backoff={max_backoff_ms}",
        "--", "set", "Bridge", switch.name, "controller=@target",
    )
    command("ovs-ofctl", "-O", "OpenFlow13", "add-flow", switch.name, "priority=0,actions=NORMAL")
    command(
        "ovs-ofctl", "-O", "OpenFlow13", "add-flow", switch.name,
        f"priority=100,udp,tp_dst={PROBE_PORT},actions=CONTROLLER:128,NORMAL",
    )
    print(f"S{datapath_id}: {switch_ip} → {controller_ip}:{OPENFLOW_PORT}", flush=True)
    return switch_ip


def wait_for_messages(process, log_path, *messages, offset=0):
    def received():
        with log_path.open("rb") as log:
            log.seek(offset)
            output = log.read().decode("utf-8", errors="replace")
        return all(message in output for message in messages)

    wait_for_ryu(process, received, f"Ryu non ha registrato tutti gli eventi attesi: {messages}")


def verify_openflow(process, log, namespace, switches, switch_ips, transit):
    wait_for_messages(
        process, log,
        *(f"Switch satellitare connesso (NORAD {dpid})" for dpid in switches),
    )

    print("\nInvio un datagramma UDP a ciascuno switch del secondo strato.", flush=True)
    command(
        *namespace, executable, "-c",
        "from socket import socket, SOCK_DGRAM, AF_INET\n"
        "from sys import argv\n"
        "with socket(AF_INET, SOCK_DGRAM) as sender:\n"
        "    for ip in argv[2:]:\n"
        "        sender.sendto(b'LEOnida OpenFlow demo', (ip, int(argv[1])))",
        str(PROBE_PORT), *(switch_ips[leaf] for _, leaf in BRANCHES),
    )
    wait_for_messages(
        process, log, *(f"RX OFPPacketIn dpid={dpid} " for dpid in switches),
    )

    print("\nAggiungo una porta di prova a S3.", flush=True)
    leaf = switches[3].name
    test_port = f"{leaf}test"
    command(
        "ovs-vsctl", "add-port", leaf, test_port,
        "--", "set", "Interface", test_port, "type=internal",
    )
    wait_for_messages(process, log, f"port={test_port} reason=0 ")
    command("ovs-vsctl", "del-port", leaf, test_port)

    print("\nInterrompo il link S1–S3.", flush=True)
    offset = log.stat().st_size
    command("ip", "link", "set", "dev", transit, "down")
    wait_for_messages(
        process, log,
        f"port={transit} reason=2 state=1", "Switch satellitare disconnesso (NORAD 3)",
        "RX OFPEchoReply dpid=4 ", offset=offset,
    )

    print("\nRipristino il link S1–S3.", flush=True)
    offset = log.stat().st_size
    command("ip", "link", "set", "dev", transit, "up")
    wait_for_messages(process, log, "Switch satellitare connesso (NORAD 3)", offset=offset)
    print("\nTest riuscito: Ryu ha ricevuto messaggi da entrambi gli strati.", flush=True)


def run_demo(ryu_manager):
    run_id = uuid4()
    prefix = f"of{run_id.hex[:6]}"
    # Quattro sottoreti /30 distinte nell'intervallo riservato ai test di rete.
    lab_network = IPv4Network("198.18.0.0/15")
    offset = (run_id.int % (lab_network.num_addresses // 16)) * 16
    subnet = IPv4Network((int(lab_network.network_address) + offset, 28))
    network = Mininet(controller=None)
    try:
        controller = network.addHost("ryu", ip=None)
        switches = {}
        controller_interfaces = {}
        uplinks = {}
        for direct, leaf in BRANCHES:
            for dpid in (direct, leaf):
                switches[dpid] = network.addSwitch(
                    f"{prefix}{dpid}", cls=OVSSwitch, dpid=f"{dpid:016x}",
                    protocols="OpenFlow13", failMode="secure", inband=True,
                )
            interface = network.addLink(controller, switches[direct]).intf1.name
            controller_interfaces[direct] = controller_interfaces[leaf] = interface
            uplinks[leaf] = network.addLink(switches[direct], switches[leaf]).intf1.name
        network.start()

        print("Topologia: S3 — S1 — Ryu — S2 — S4", flush=True)
        namespace = ("mnexec", "-a", str(controller.pid))
        with TemporaryDirectory(prefix="leonida-openflow-") as directory:
            work = Path(directory)
            log = work / "ryu.log"
            log.touch()
            config = work / "ryu.conf"
            config.write_text(
                "[DEFAULT]\necho_request_interval=1\nmaximum_unreplied_echo_requests=2\n",
                encoding="utf-8",
            )
            with Popen([
                *namespace, ryu_manager, "--config-file", str(config),
                "--ofp-listen-host", "0.0.0.0", "--ofp-tcp-listen-port", str(OPENFLOW_PORT),
                "--log-file", str(log), "--use-stderr", str(RYU_APP), str(OBSERVER),
            ]) as process:
                try:
                    switch_ips = {
                        dpid: configure_switch(dpid, switch, namespace, controller_interfaces[dpid], subnet)
                        for dpid, switch in switches.items()
                    }
                    verify_openflow(process, log, namespace, switches, switch_ips, uplinks[3])
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except TimeoutExpired:
                        process.kill()
    finally:
        network.stop()


def main():
    if geteuid() != 0:
        raise SystemExit("Avvia il test con sudo nella VM ComNetsEmu.")
    ryu_manager = which("ryu-manager")
    if ryu_manager is None:
        raise SystemExit("ryu-manager non trovato nella VM ComNetsEmu.")
    try:
        run_demo(ryu_manager)
    except (CalledProcessError, RuntimeError, TimeoutExpired) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
