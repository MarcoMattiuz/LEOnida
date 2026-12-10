"""Seleziona e aggiorna i link gateway-satellite (GW -> SAT) della rete emulata.

Funziona come ISLManager, ma ogni link unisce uno switch gateway (chiave: id del
gateway, es. "gw1") e uno switch satellite (chiave: ID NORAD). La scelta dei
satelliti usa select_gateway_links() di gateway.py: elevazione minima e numero
massimo di satelliti attivi per gateway.
"""

from __future__ import annotations

from threading import Lock
from typing import Any, Callable, Iterable, Mapping, Sequence

from .gateway import Gateway, select_gateway_links
from .ISL_manager import ISLManager, _ManagedLink


GatewayLink = tuple[str, int]          # (id gateway, ID NORAD)
LinkOptions = Callable[[float], dict]  # distanza km -> parametri per addLink (es. delay, #15)


class GWtoSATManager:
    """Riconcilia i link Mininet fra gateway e satelliti a ogni epoch."""

    def __init__(
        self, network: Any, gateways: Iterable[Gateway], *, link_options: LinkOptions | None = None,
    ) -> None:
        self._network = network
        self.gateways = tuple(gateways)
        ids = [gateway.id for gateway in self.gateways]
        if len(ids) != len(set(ids)):
            raise ValueError("Gli id dei gateway devono essere univoci.")
        self._link_options = link_options
        self._links: dict[GatewayLink, _ManagedLink] = {}
        self._lock = Lock()

    @property
    def active_links(self) -> set[GatewayLink]:
        """Coppie (gateway, satellite) attualmente presenti nella rete."""
        with self._lock:
            return {pair for pair, managed in self._links.items() if managed.ready}

    def select(self, positions: Mapping[int, Sequence[float]]) -> dict[GatewayLink, float]:
        """Link da attivare date le posizioni ECEF/ITRS dei satelliti in km."""
        return select_gateway_links(self.gateways, positions)

    def update(
        self, positions: Mapping[int, Sequence[float]],
        gateway_switches: Mapping[str, Any], satellite_switches: Mapping[int, Any],
        *, switches_started: bool,
    ) -> dict[GatewayLink, float]:
        """Seleziona i link dalle posizioni e li applica alla rete."""
        return self.apply_links(
            self.select(positions), gateway_switches, satellite_switches,
            switches_started=switches_started,
        )

    def _remove_link(self, pair: GatewayLink, switches_started: bool) -> None:
        managed = self._links[pair]
        managed.ready = False
        link = managed.link
        interfaces = (link.intf1, link.intf2)
        if switches_started:
            for interface in interfaces:
                switch = interface.node
                ISLManager._run(
                    switch, "ovs-vsctl", "--if-exists", "del-port", switch.name, interface.name,
                )
        if link in self._network.links:
            self._network.delLink(link)
        # Il veth scompare su entrambi i lati. Mininet può conservarne i riferimenti.
        for interface in interfaces:
            interface.node.delIntf(interface)
        del self._links[pair]

    def apply_links(
        self, selected: Mapping[GatewayLink, float],
        gateway_switches: Mapping[str, Any], satellite_switches: Mapping[int, Any],
        *, switches_started: bool,
    ) -> dict[GatewayLink, float]:
        """Applica uno snapshot completo e restituisce le distanze dei link attivi.

        Prima di network.start(), Mininet attaccherà le interfacce all'avvio.
        Dopo, le nuove porte vengono collegate esplicitamente a OVS.
        """
        with self._lock:
            for gateway_id, norad_id in selected:
                if gateway_id not in gateway_switches:
                    raise ValueError(f"Nessuno switch per il gateway {gateway_id}.")
                if norad_id not in satellite_switches:
                    raise ValueError(f"Nessuno switch per il satellite NORAD {norad_id}.")

            for pair, managed in list(self._links.items()):
                link = managed.link
                gateway_id, norad_id = pair
                if (
                    not managed.ready or pair not in selected
                    or link.intf1.node is not gateway_switches.get(gateway_id)
                    or link.intf2.node is not satellite_switches.get(norad_id)
                ):
                    self._remove_link(pair, switches_started)

            for pair, distance in selected.items():
                if pair in self._links:
                    continue
                gateway_id, norad_id = pair
                options = self._link_options(distance) if self._link_options else {}
                link = self._network.addLink(
                    gateway_switches[gateway_id], satellite_switches[norad_id], **options,
                )
                managed = self._links[pair] = _ManagedLink(link, ready=not switches_started)
                if switches_started:
                    try:
                        ISLManager._attach(link.intf1)
                        ISLManager._attach(link.intf2)
                    except Exception as error:
                        try:
                            self._remove_link(pair, switches_started)
                        except Exception as cleanup_error:
                            raise RuntimeError(
                                f"Errore sul link {pair}: {error}. "
                                f"Rimozione da riprovare: {cleanup_error}"
                            ) from error
                        raise
                    managed.ready = True
            return dict(selected)