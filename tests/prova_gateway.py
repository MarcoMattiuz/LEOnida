"""Prova manuale: crea gli switch dei gateway in Mininet e li mostra."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mininet.cli import CLI
from mininet.log import setLogLevel
from mininet.net import Mininet
from mininet.node import RemoteController

from src.classes.gateway import create_gws, is_gateway_dpid

setLogLevel("info")
usa_ryu = "--ryu" in sys.argv

net = Mininet(controller=None)
if usa_ryu:
    net.addController("ryu", controller=RemoteController, ip="127.0.0.1", port=6653)

gws = create_gws(net)
print(f"\ncreate_gws ha restituito {len(gws)} switch: {gws[0].name} ... {gws[-1].name}")

net.start()
try:
    for sw in gws[:5]:
        print(f"{sw.name}: dpid={sw.dpid} gateway={is_gateway_dpid(int(sw.dpid, 16))} "
              f"posizione={sw.gateway.subpoint()}")
    CLI(net)   # scrivi 'exit' per chiudere
finally:
    net.stop()