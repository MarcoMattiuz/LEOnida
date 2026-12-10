"""
    RUN: 
    python3 main.py
"""
from dataclasses import fields
import json
from pathlib import Path
from shutil import which
from socket import create_connection
from typing import List, Tuple

from mininet.net import Mininet # type: ignore 
from mininet.node import RemoteController, OVSSwitch # type: ignore
from mininet.cli import CLI # type: ignore

from src.classes.scenario import Scenario
from src.classes.ISL_manager import ISLRules

from src.classes.gateway import GatewaySwitch, Gateway
from src.classes.satellite import Satellite, SatelliteSwitch
from src.classes.epoch_sync import EpochSender

from socket import create_connection
from subprocess import DEVNULL, Popen, TimeoutExpired
from time import monotonic, sleep
from datetime import datetime, timedelta


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_SATS_JSON = PROJECT_ROOT / "assets" / "iris2_positions_100.json"
SWITCH_PROTOCOL="OpenFlow13"
DEFAULT_EPOCH = "2026-11-18T00:00:00Z"
CONTROLLER_IP = "127.0.0.1"
OPENFLOW_PORT = 6653

RYU_APP = PROJECT_ROOT / "src" / "classes" / "ryucontroller.py"
RYU_LOG = PROJECT_ROOT / "ryu.log"

LINK_RULES = ISLRules(
    max_distance_km=3000,
    max_connections_per_satellite=3,
    require_line_of_sight=True,
)

EPOCH_STEP = 60 # seconds
INITIAL_EPOCH =  "2026-11-29T00:00:00Z"

def read_json():
    #? Legge il JSON e restituisce la lista di Satellites

    with DEFAULT_SATS_JSON.open(encoding="utf-8") as file:
        records = json.load(file)

    satellite_fields = {field.name for field in fields(Satellite)}
    return [
        Satellite(**{key: value for key, value in record.items() if key in satellite_fields})
        for record in records
    ]


def link_switches(net, satellites) -> List[SatelliteSwitch]: 
    #? dai satellites crea gli OVSSwitch

    switches = []
    for sat in satellites:
        switch = net.addSwitch(
            f"s{sat.NORAD_CAT_ID}",
            cls=SatelliteSwitch,
            satellite=sat,
            dpid=f"{sat.NORAD_CAT_ID:016x}",  # datapath ID = NORAD in esadecimale
            protocols="OpenFlow13",
        )
        switches.append(switch)
    return switches


def create_gws_objs() -> List[Gateway]: # type: ignore
    pass

def create_gws_switches(net) -> List[GatewaySwitch]:
    #? Aggiunge un GatewaySwitch alla rete per ogni gateway e restituisce la lista

    gws_obj = create_gws_objs()

    gws = []
    for gw in gws_obj:
        gws.append(net.addSwitch(
            f"gw{gw.GW_ID}",
            cls=GatewaySwitch,
            gateway=gw,
            dpid=f"{gw.GW_ID:016x}",
            protocols="OpenFlow13",
        ))
    return gws


def get_gws(gws) -> Tuple[GatewaySwitch, GatewaySwitch]: # type: ignore
    pass


def link_gw_h(net, h1, h2, gws):
    #? Crea i links Hi - GW

    gw1, gw2 = get_gws(gws) # type: ignore

    for host, gw in ((h1, gw1), (h2, gw2)):
        link = net.addLink(host, gw)
        gw.attach(link.intf2) # aggiunge la porta al bridge OVS del gateway
        host.configDefault()  # attiva l'interfaccia e assegna l'IP all'host


def start_ryu(timeout=10):
    #? Avvia ryu-manager in background e aspetta che sia in ascolto

    ryu_manager = which("ryu-manager")
    if ryu_manager is None:
        raise RuntimeError("ryu-manager not found. Install Ryu in the VM.")

    log = RYU_LOG.open("w")
    process = Popen(
        [
            ryu_manager,
            "--ofp-listen-host", CONTROLLER_IP,
            "--ofp-tcp-listen-port", str(OPENFLOW_PORT),
            str(RYU_APP),
        ],
        stdin=DEVNULL,
        stdout=log,
        stderr=log,
        start_new_session=True,
    )
    log.close()   

    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Ryu it's been closed (code {process.returncode}). Look at {RYU_LOG}.")
        try:
            with create_connection((CONTROLLER_IP, OPENFLOW_PORT), timeout=0.2):
                return process
        except OSError:
            sleep(0.1)

    stop_ryu(process)
    raise RuntimeError(f"Ryu doesn't respond on {CONTROLLER_IP}:{OPENFLOW_PORT}. Look at {RYU_LOG}.")


def stop_ryu(process):
    #? Ferma Ryu, con kill se non si chiude entro 5 secondi

    process.terminate()
    try:
        process.wait(timeout=5)
    except TimeoutExpired:
        process.kill()
        process.wait()  


def _parse_epoch(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _run(epoch_sender):
    #? Ciclo che scandisce le EPOCH
    epoch = _parse_epoch(INITIAL_EPOCH)
    next_tick = monotonic()

    while True:
        epoch_sender.publish(epoch)
        print(f"Epoch sent: {epoch.isoformat().replace('+00:00', 'Z')}", flush=True)

        epoch += timedelta(seconds=EPOCH_STEP)
        next_tick += EPOCH_STEP
        sleep(max(0.0, next_tick - monotonic()))  


def _init():
    #? La routine fa in modo di istanziare satelliti, GW e Controller
    #? e crea i collegementi con il Controller.
    #? Il Controller si occuperà di definire le flows.

    # Lettura JSON
    satellites = read_json()

    ryu = start_ryu()
    net = Mininet(controller=None, switch=OVSSwitch)

    try:
        # Create Controller & Host
        controller = net.addController("c0", controller=RemoteController, ip=CONTROLLER_IP, port=OPENFLOW_PORT)
        h1 = net.addHost("h1")
        h2 = net.addHost("h2")

        # Create & Link Satellites Switches
        satellites_switches = link_switches(net, satellites)

        # Create GW
        gws_switches = create_gws_switches(net)  
        # Link GW - H
        link_gw_h(net=net, h1=h1, h2=h2, gws=gws_switches)    
        
        net.start()
        CLI(net)

        sender = EpochSender()
        _run(sender)
    finally:
        net.stop() 
        stop_ryu(ryu)


def main():
    _init()


if __name__ == "__main__":
    main()
