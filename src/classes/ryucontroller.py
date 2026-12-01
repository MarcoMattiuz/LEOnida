"""Applicazione Ryu per gli switch satellitari di LEOnida."""

from ryu.base.app_manager import RyuApp
from ryu.controller.handler import DEAD_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
from ryu.controller.ofp_event import EventOFPStateChange
from ryu.ofproto import ofproto_v1_3


class RyuController(RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    @set_ev_cls(EventOFPStateChange, MAIN_DISPATCHER)
    def switch_connected(self, event):
        self.logger.info("Switch satellitare connesso (NORAD %d)", event.datapath.id)

    @set_ev_cls(EventOFPStateChange, DEAD_DISPATCHER)
    def switch_disconnected(self, event):
        if event.datapath.id is not None:
            self.logger.info("Switch satellitare disconnesso (NORAD %d)", event.datapath.id)
