"""Applicazione Ryu per gli switch satellitari di LEOnida."""

import json
from datetime import datetime, timedelta
from uuid import UUID

from ryu.base.app_manager import RyuApp
from ryu.controller.handler import CONFIG_DISPATCHER, DEAD_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
from ryu.controller.ofp_event import EventOFPPacketIn, EventOFPStateChange, EventOFPSwitchFeatures
from ryu.lib.packet import ipv4, packet, udp
from ryu.ofproto import ofproto_v1_3


EPOCH_UDP_PORT = 7002
EPOCH_IPV4_DESTINATION = "192.0.2.255"
EPOCH_FLOW_COOKIE = 0x4C454F4E49444101


class RyuController(RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.epoch = None
        self.epoch_run_id = None
        self.epoch_sequence = 0
        self._retired_epoch_runs = set()

    @set_ev_cls(EventOFPStateChange, MAIN_DISPATCHER)
    def switch_connected(self, event):
        self.logger.info("Switch satellitare connesso (%d)", event.datapath.id)

    @set_ev_cls(EventOFPStateChange, DEAD_DISPATCHER)
    def switch_disconnected(self, event):
        if event.datapath.id is not None:
            self.logger.info("Switch satellitare disconnesso (%d)", event.datapath.id)

    @set_ev_cls(EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def install_probe_flows(self, event):
        datapath = event.msg.datapath
        parser = datapath.ofproto_parser
        ofp = datapath.ofproto

        match = parser.OFPMatch(eth_type=0x0800, ip_proto=17, udp_dst=7001)
        actions = [
            parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER),
            parser.OFPActionOutput(ofp.OFPP_NORMAL),
        ]
        instructions = [
            parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)
        ]
        datapath.send_msg(parser.OFPFlowMod(
            datapath=datapath,
            priority=110,
            match=match,
            instructions=instructions,
        ))

        epoch_actions = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)]
        datapath.send_msg(parser.OFPFlowMod(
            datapath=datapath,
            cookie=EPOCH_FLOW_COOKIE,
            priority=120,
            match=parser.OFPMatch(
                eth_type=0x0800, ip_proto=17, ipv4_dst=EPOCH_IPV4_DESTINATION,
                udp_dst=EPOCH_UDP_PORT,
            ),
            instructions=[parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, epoch_actions)],
        ))

    @set_ev_cls(EventOFPPacketIn, MAIN_DISPATCHER)
    def receive_epoch(self, event):
        message = event.msg
        if message.cookie != EPOCH_FLOW_COOKIE:
            return

        frame = packet.Packet(message.data)
        ip_header = frame.get_protocol(ipv4.ipv4)
        udp_header = frame.get_protocol(udp.udp)
        if ip_header is None or ip_header.dst != EPOCH_IPV4_DESTINATION:
            return
        if udp_header is None or udp_header.dst_port != EPOCH_UDP_PORT:
            return
        payload = frame.protocols[-1]
        if not isinstance(payload, (bytes, bytearray)):
            return

        try:
            data = json.loads(payload.decode("utf-8"))
            if not isinstance(data, dict):
                return
            run_id, sequence, epoch_utc = data["run_id"], data["seq"], data["epoch_utc"]
            if not isinstance(run_id, str) or UUID(run_id).hex != run_id:
                return
            if type(sequence) is not int or sequence <= 0 or not isinstance(epoch_utc, str):
                return
            epoch = datetime.fromisoformat(epoch_utc.replace("Z", "+00:00"))
        except (KeyError, ValueError, RecursionError):
            return
        if epoch.utcoffset() != timedelta(0) or run_id in self._retired_epoch_runs:
            return

        if run_id == self.epoch_run_id:
            if sequence <= self.epoch_sequence:
                return
        elif self.epoch_run_id is not None:
            self._retired_epoch_runs.add(self.epoch_run_id)

        self.epoch = epoch
        self.epoch_run_id = run_id
        self.epoch_sequence = sequence
        self.logger.info(
            "CURRENT EPOCH (NORAD %d, run %s, seq %d): %s",
            message.datapath.id, run_id, sequence, epoch.isoformat().replace("+00:00", "Z"),
        )



# import json

# from ryu.base import app_manager # type: ignore
# from ryu.ofproto import ofproto_v1_3 # type: ignore
# from ryu.lib import hub # type: ignore
# from ryu.ofproto import ofproto_v1_3 # type: ignore
# from ryu.controller import ofp_event # type: ignore
# from ryu.controller.handler import MAIN_DISPATCHER, set_ev_cls # type: ignore
# from ryu.lib.packet import packet, ethernet # type: ignore

# import numpy as np # type: ignore


# class Controller(app_manager.RyuApp):

#     OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION] # garantisce OpenFlow 1.3
#     EPOCH = 60                                # ogni ogni epoca è di 60s

#     def __init__(self, *args, **kwargs):
#         super(Controller, self).__init__(*args, **kwargs)

#         self.graph     = np.zeros((0, 0), int)    # matrice NxN che rappresenta il grafo della rete
#         self.datapaths = {}                       # switch connessi
#         self.worker    = hub.spawn(self._monitor) # avvia la routine di monitoraggio della rete per gestire i collegementi tra SATS e handover

#     def process_payload(self, payload):
#         # il payload ha il seguente formato:
#         #{
#         #   "IDsat":  [x, y, z],
#         #   . . .
#         # }
#         payload_str = payload.decode("utf-8")

#         nodes_in = []
#         nodi = json.loads(payload_str)
#         for node_id, coords in nodi.items():
#             if not isinstance(coords, list) or len(coords) != 3:
#                 self.logger.warning("Coordinate non valide per %s: %s", node_id, coords)
#                 continue
#             x, y, z = coords

#             nodes_in.append((node_id, (x, y, z)))

#         return nodes_in

#     def update_graph(self, nodes_in):
#         # converte nodes_in in grafo -> nodes_is è una lista di tuple (node_id, (x, y, z)))

#         # aggiorna self.graph per differenza tra i nodi
#         pass

#     def dijkstra(self, graph, src, dst):
#         # graph: matrice NxN, graph[i][j] = peso del link i->j (distanza)
#         #        0 / None / inf = nessun link
#         # ritorna (percorso come lista di indici, costo); ([], inf) se irraggiungibile

#         INF = float("inf")
#         n = len(graph)
#         dist = [INF] * n   # distanza minima nota da src
#         prev = [None] * n  # predecessore sul percorso migliore
#         visited = [False] * n
#         dist[src] = 0

#         for _ in range(n):
#             # nodo non visitato con distanza minima
#             u = -1
#             for i in range(n):
#                 if not visited[i] and (u == -1 or dist[i] < dist[u]):
#                     u = i
#             if u == -1 or dist[u] == INF: # i rimanenti sono irraggiungibili
#                 break
#             visited[u] = True
#             if u == dst: # destinazione fissata: inutile continuare
#                 break

#             # rilassa i vicini di u
#             for v in range(n):
#                 w = graph[u][v]
#                 if v == u or not w or w == INF or visited[v]: # nessun link o già fissato
#                     continue
#                 if dist[u] + w < dist[v]:
#                     dist[v] = dist[u] + w
#                     prev[v] = u

#         if dist[dst] == INF:
#             return [], INF

#         # ricostruisce il percorso da dst a src
#         path = [dst]
#         while path[-1] != src:
#             path.append(prev[path[-1]])
#         path.reverse()
#         return path, dist[dst]

#     def _monitor(self):
#         hub.sleep(1) # tempo per far connettere gli switch
#         i = 0
#         while True:
#             for dp in list(self.datapaths.values()):  # per ogni switch connesso
#                self.msg_request(dp, self.EPOCH * i)   # richiede invio dati dai GW
#             i += 1 
#             hub.sleep(self.EPOCH) # il thread è senza prelazione, quindi bisogna rilasciare le risorse

#     def msg_request(self, dp, epoch):
#         parser = dp.ofproto_parser
#         ofp    = dp.ofproto

#         # la routine in seguito serve perchè gli switch inviano dati solo se il Controller li richiede
#         # quindi si invia un msg su eth_type=0x88B5 e si richiede allo switch di inviare i pacchetti al Controller (OFPP_CONTROLLER) per poterli analizzare
#         match = parser.OFPMatch(eth_type=0x88B5)                                             # il match
#         action = parser.OFPActionOutput(ofp.OFPP_CONTROLLER)                                 # l'azione
#         inst = parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, [action])               # l'istruzione che contiene l'azione
#         mod = parser.OFPFlowMod(datapath=dp, priority=100, match=match, instructions=[inst]) # il messaggio vero e proprio

#         dp.send_msg(mod) # invio il msg allo switch dp

#     def send_packet_out(self, dp, data):
#         ofproto = dp.ofproto
#         parser  = dp.ofproto_parser
        
#         out_port = None

#         # Crea pacchetto Ethernet
#         pkt = packet.Packet()
#         pkt.add_protocol(
#             ethernet.ethernet(
#                 dst="ff:ff:ff:ff:ff:ff",  # o MAC specifico del destinatario
#                 src="00:00:00:00:00:01",
#                 ethertype=0x88B5,         # EtherType sperimentale/custom
#             )
#         )
#         pkt.add_protocol(data)
#         pkt.serialize()

#         # Specifica da quale porta dello switch farlo uscire
#         actions = [parser.OFPActionOutput(out_port)]

#         # Invia il comando PacketOut allo switch: ciò che lo switch riceve verrà subito inviato al destinatario
#         out = parser.OFPPacketOut(
#             datapath=dp,
#             buffer_id=ofproto.OFP_NO_BUFFER,
#             in_port=ofproto.OFPP_CONTROLLER,
#             actions=actions,
#             data=pkt.data,
#         )
#         dp.send_msg(out)

#     # HANDLERS -----------------------------------------------------------------------------------------------
#     @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER) # dopo l'handshake, quando lo switch invia un pacchetto al Controller
#     def _packet_in(self, ev):
#         msg = ev.msg  
#         dp  = msg.datapath
#         eth = packet.Packet(msg.data).get_protocol(ethernet.ethernet)

#         if eth.ethertype == 0x88B5:         # è quel tipo di pacchetto specifico che ci interessa (vedi self.send_packet_out())
#             payload = msg.data[14:]         # i dati sono dopo l'header Ethernet
#             in_port = msg.match['in_port']  # porta da cui è arrivato il pacchetto
#             self.logger.info("DATI from DP %d PORT %d: %s", dp.id, in_port, payload)

#             nodes_in = self.process_payload(payload)
#             self.update_graph(nodes_in)

#             path = self.dijkstra(self.graph, src, dst)
#             path_byte = json.dumps(path).encode("utf-8") # conversione in byte del path
#             self.send_packet_out(dp, path_byte)
#     # --------------------------------------------------------------------------------------------------------
