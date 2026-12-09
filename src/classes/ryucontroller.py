"""
    Programma porte switch
    Routing con Dijkstra
    Gestisce Handover
"""

import json
import numpy as np # type: ignore
from datetime import datetime

from ryu.lib.packet import ether_types, in_proto, packet, udp# type: ignore
from ryu.base.app_manager import RyuApp # type: ignore
from ryu.controller.ofp_event import EventOFPStateChange, EventOFPSwitchFeatures, EventOFPPacketIn # type: ignore
from ryu.lib import hub # type: ignore
from ryu.ofproto import ofproto_v1_3 # type: ignore
from ryu.controller.handler import MAIN_DISPATCHER, DEAD_DISPATCHER, CONFIG_DISPATCHER, set_ev_cls # type: ignore
from ryu.lib.packet import packet, ethernet # type: ignore


"""
──────────────────────────────────────────────────────────────────────────────────────────
| EVENTI (switch → controller)                 |  MESSAGGI (controller → switch)         |
| li ricevi, Ryu chiama il tuo handler         |  li mandi tu con dp.send_msg(...)       |
|────────────────────────────────────────────────────────────────────────────────────────|
| EventOFPSwitchFeatures  (connessione)        |  OFPFlowMod     (scrivi una regola)     |
| EventOFPStateChange     (stato)              |  OFPPacketOut   (spedisci un pacchetto) |
| EventOFPPacketIn        (pacchetto arrivato) |  OFPBarrierRequest, ...                 |
──────────────────────────────────────────────────────────────────────────────────────────
"""


class RyuController(RyuApp):

    OFP_VERSIONS   = [ofproto_v1_3.OFP_VERSION] # OpenFlow 1.3
    ETH_DATA       = 0x88B5
    CONTROLLER_MAC = "02:00:00:00:00:01"
    
    (PRIO_LOW, PRIO_MID, PRIO_HIGH) = (0, 50 , 100)

    EARTH_RADIUS_KM   = 6371.0
    ATMOSPHERE_KM     = 80.0   # un ISL non deve passare sotto questa quota
    GROUND_MAX_ALT_KM = 100.0  # sotto questa quota il nodo è a terra (GW/sorgente/destinazione)
    MAX_ISL_RANGE_KM  = 5000.0 # portata massima di un link satellite-satellite
    MIN_ELEVATION_DEG = 10.0   # elevazione minima per un link terra-satellite

    EPOCH_UDP_PORT = 7002


    def __init__(self, *args, **kwargs):
        super(RyuController, self).__init__(*args, **kwargs)

        self.datapaths = {}                    # switch connessi
        self.graph     = np.zeros((0, 0), int) # matrice NxN che rappresenta il grafo della rete
        self.id_to_idx = {}                    # node_id -> indice nella matrice
        self.idx_to_id = []                    # indice nella matrice -> node_id
        self.epoch     = None                  # epoca presa in considerazione


    def update_graph(self, nodes_in):
        #? converte nodes_in in grafo -> nodes_is è una lista di tuple (node_id, (x, y, z)))
        #? aggiorna self.graph per differenza tra i nodi

        # mappa ID <-> indice: serve per chiamare dijkstra e per leggerne il risultato
        self.idx_to_id = [node_id for node_id, _ in nodes_in]
        self.id_to_idx = {node_id: i for i, node_id in enumerate(self.idx_to_id)}

        pos = np.array([coords for _, coords in nodes_in], dtype=float) # (N, 3)
        n = len(pos)

        delta  = pos[None, :, :] - pos[:, None, :]    # delta[i, j] = vettore da i a j
        dist   = np.linalg.norm(delta, axis=2)        # dist[i, j] = distanza i-j
        radius = np.linalg.norm(pos, axis=1)          # distanza dal centro della Terra
        ground = radius < self.EARTH_RADIUS_KM + self.GROUND_MAX_ALT_KM

        # Linea di vista: punto del segmento i-j più vicino al centro della Terra
        with np.errstate(divide="ignore", invalid="ignore"):
            t = -np.einsum("ik,ijk->ij", pos, delta) / dist**2
        t = np.clip(np.nan_to_num(t), 0.0, 1.0)
        closest = pos[:, None, :] + t[:, :, None] * delta
        clear = np.linalg.norm(closest, axis=2) > self.EARTH_RADIUS_KM + self.ATMOSPHERE_KM

        isl = (~ground[:, None]) & (~ground[None, :]) & clear & (dist <= self.MAX_ISL_RANGE_KM)

        # terra-satellite: seno dell'elevazione = componente di i→j lungo la verticale di i
        up = pos / radius[:, None]
        with np.errstate(divide="ignore", invalid="ignore"):
            sin_el = np.einsum("ik,ijk->ij", up, delta) / dist
        visible = np.nan_to_num(sin_el, nan=-1.0) >= np.sin(np.radians(self.MIN_ELEVATION_DEG))
        gsl = ground[:, None] & (~ground[None, :]) & visible
        gsl = gsl | gsl.T # il link vale nei due versi

        links = (isl | gsl) & ~np.eye(n, dtype=bool)
        self.graph = np.where(links, dist, 0.0)


    def dijkstra(self, graph, src, dst):
        # graph: matrice NxN, graph[i][j] = peso del link i->j (distanza)
        #        0 / None / inf = nessun link
        # ritorna (percorso come lista di indici, costo); ([], inf) se irraggiungibile

        INF = float("inf")
        n = len(graph)
        dist = [INF] * n   # distanza minima nota da src
        prev = [None] * n  # predecessore sul percorso migliore
        visited = [False] * n
        dist[src] = 0

        for _ in range(n):
            # nodo non visitato con distanza minima
            u = -1
            for i in range(n):
                if not visited[i] and (u == -1 or dist[i] < dist[u]):
                    u = i
            if u == -1 or dist[u] == INF: # i rimanenti sono irraggiungibili
                break
            visited[u] = True
            if u == dst: # destinazione fissata: inutile continuare
                break

            # rilassa i vicini di u
            for v in range(n):
                w = graph[u][v]
                if v == u or not w or w == INF or visited[v]: # nessun link o già fissato
                    continue
                if dist[u] + w < dist[v]:
                    dist[v] = dist[u] + w
                    prev[v] = u # type: ignore

        if dist[dst] == INF:
            return [], INF

        # ricostruisce il percorso da dst a src
        path = [dst]
        while path[-1] != src:
            path.append(prev[path[-1]])
        path.reverse()
        return path, dist[dst]


    def process_payload(self, payload):
        # il payload ha il seguente formato:
        #{
        #   "IDsrc": [x, y, z],
        #   "IDdts": [x, y, z],
        #   . . . 
        #   "IDsati": [x, y, z],
        #   . . .
        # }
        nodi = json.loads(payload.decode("utf-8"))

        nodes_in = []
        for node_id, coords in nodi.items():
            if (not isinstance(coords, list) or len(coords) != 3 or not all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in coords)):
                self.logger.warning("Coordinate non valide per %s: %s", node_id, coords)
                continue
            x, y, z = coords
            nodes_in.append((node_id, (float(x), float(y), float(z))))

        ids = list(nodi.keys())
        src_id, dst_id = ids[0], ids[1]
        
        return src_id, dst_id, nodes_in

    
    def send_packet_out(self, dp, data, out_port):
        # Spedisce `data` (bytes) dallo switch `dp`.
        ofp = dp.ofproto
        prs = dp.ofproto_parser

        pkt = packet.Packet()
        pkt.add_protocol(ethernet.ethernet(
            dst="ff:ff:ff:ff:ff:ff",   # OVS accetta il frame da qualsiasi porta: il MAC qui non conta
            src=self.CONTROLLER_MAC,
            ethertype=0x88B5,
        ))
        pkt.add_protocol(data)
        pkt.serialize()

        dp.send_msg(prs.OFPPacketOut(
            datapath=dp,
            buffer_id=ofp.OFP_NO_BUFFER,
            in_port=ofp.OFPP_CONTROLLER,
            actions=[prs.OFPActionOutput(out_port)],   # la porta verso QUEL vicino
            data=pkt.data,
        ))


    def add_flow(self, dp, prs, match, intsr, pri):
        dp.send_msg(prs.OFPFlowMod(
            datapath=dp,
            priority=pri,
            match=match,
            instructions=intsr
        ))


    def _handle_packet_in(self, pkt, dp, in_port):
        payload = pkt.protocols[-1] # il payload è l'ultimo elemento, i byte dopo l'header Ethernet
        if not isinstance(payload, (bytes, bytearray)):
            return
        payload = bytes(payload).rstrip(b"\x00") # toglie i byte di riempimento

        src, dst, nodes_in = self.process_payload(payload)
        self.update_graph(nodes_in)

        path_idx, _   = self.dijkstra(self.graph, src, dst)
        path = [self.idx_to_id[i] for i in path_idx]
        
        path_byte = json.dumps(path).encode("utf-8") # conv in byte 
        self.send_packet_out(dp=dp, data=path_byte, out_port=in_port)


    def _handle_traffic(self, event, pkt):
        msg     = event.msg  
        dp      = msg.datapath
        in_port = msg.match['in_port'] 

        pkt = packet.Packet(msg.data)
        eth = packet.Packet(msg.data).get_protocol(ethernet.ethernet)
        
        # Scarta pkts che non deve gestire
        if eth.src == self.CONTROLLER_MAC:             return # il PACKET_OUT tornato indietro da un vicino
        if eth.ethertype == ether_types.ETH_TYPE_LLDP: return 

        if eth.ethertype == self.ETH_DATA:
            self._handle_packet_in(pkt=pkt, dp=dp, in_port=in_port)


    def _handle_epoch(self, datapath, pkt):        
        data = json.loads(pkt.protocols[-1])
        sequence = data["seq"]
        epoch = datetime.fromisoformat(data["epoch_utc"].replace("Z", "+00:00"))

        if sequence <= self.epoch_sequence: return  # ripetizione o messaggio vecchio

        self.epoch = epoch

        
    # HANDLERS -----------------------------------------------------------------------------------------------
    @set_ev_cls(EventOFPStateChange, [MAIN_DISPATCHER, DEAD_DISPATCHER])
    def _state_change(self, event):
        dp = event.datapath
        if event.state == MAIN_DISPATCHER:
            self.datapaths[dp.id] = dp
            self.logger.info("Switch connesso (%d)", dp.id)
        elif event.state == DEAD_DISPATCHER and dp.id is not None:
            self.datapaths.pop(dp.id, None)
            self.logger.info("Switch disconnesso (%d)", dp.id)


    @set_ev_cls(EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def _install_switch_flows(self, event):
        """
        Quando uno switch si collega la table flow è vuota, quindi ogni pacchetto
        viene scartato => si devono installare le flows (regole) che dicono allo switch
        come indirizzare i pacchetti.

        Ogni regola ha:
        - Match    : indica le condizioni che il pacchetto in arrivo deve rispettare.
                        Nella pratica il match è un elenco di condizioni sui campi
                        dell'intestazione del pacchetto, che devono valere tutte.
        - Priority : per scegliere quale regola, in caso di più match, vince
        - Actions  : cosa fare con il pacchetto
        - Counters : dice quanti byte e pacchetti hanno usato la regola
        - Timeout  : dopo quanto la regola si cancella da sola 

        Quindi quando uno switch si collega si stabiliscono le regole di inoltro.
        """
        dp  = event.msg.datapath # switch 
        prs = dp.ofproto_parser  # classi dei messaggi
        ofp = dp.ofproto         # costanti del protocollo

        #? FIRST RULE: gestione normale traffico 
        match = prs.OFPMatch()
        actions = [
            prs.OFPActionOutput(ofp.OFPP_NORMAL)
        ] 
        instructions = [
            prs.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)
        ]
        self.add_flow(dp=dp, prs=prs, match=match, intsr=instructions, pri=self.PRIO_LOW)

        #? SECOND RULE: i pacchetti che arrivano agli switch inviali al controller
        match = prs.OFPMatch(eth_type=self.ETH_DATA)
        actions = [
            prs.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)  # pacchetto intero al Controller
        ]
        instructions = [
            prs.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)
        ]
        self.add_flow(dp=dp, prs=prs, match=match, intsr=instructions, pri=self.PRIO_HIGH)


    @set_ev_cls(EventOFPPacketIn, MAIN_DISPATCHER)
    def _packet_in(self, event):
        pkt = packet.Packet(event.msg.data)
        udp_hdr = pkt.get_protocol(udp.udp)
        if udp_hdr is not None and udp_hdr.dst_port == self.EPOCH_UDP_PORT:
            self._handle_epoch(event.msg.datapath, pkt)
            return
        self._handle_traffic(event, pkt)


    # --------------------------------------------------------------------------------------------------------