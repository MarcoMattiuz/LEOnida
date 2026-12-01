"""Mostra i messaggi OpenFlow ricevuti durante il test a due strati."""

from ryu.base.app_manager import RyuApp
from ryu.controller import ofp_event
from ryu.controller.handler import set_ev_cls


MESSAGE_EVENTS = [
    event_type for event_type in vars(ofp_event).values()
    if isinstance(event_type, type)
    and issubclass(event_type, ofp_event.EventOFPMsgBase)
    and event_type is not ofp_event.EventOFPMsgBase
]


class OpenFlowObserver(RyuApp):
    @set_ev_cls(MESSAGE_EVENTS)
    def message_received(self, event):
        message = event.msg
        datapath = message.datapath
        dpid = getattr(message, "datapath_id", datapath.id)
        details = ""
        if isinstance(event, ofp_event.EventOFPPortStatus):
            name = message.desc.name.decode("utf-8", errors="replace")
            details = f" port={name} reason={message.reason} state={message.desc.state}"
        elif isinstance(event, ofp_event.EventOFPPacketIn):
            details = f" in_port={message.match.get('in_port')} bytes={message.total_len}"
        self.logger.info(
            "RX %s dpid=%s peer=%s%s",
            type(message).__name__, dpid, datapath.address[0], details,
        )
