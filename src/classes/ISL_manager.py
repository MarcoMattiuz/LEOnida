"""Seleziona e aggiorna i link intersatellitari della rete emulata."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from math import dist, isfinite
from numbers import Integral
from shlex import split
from threading import Lock
from typing import Any, Mapping, Sequence


_WGS84_EQUATORIAL_RADIUS_KM = 6378.137
_WGS84_POLAR_RADIUS_KM = _WGS84_EQUATORIAL_RADIUS_KM * (1 - 1 / 298.257223563)
_WGS84_AXES_KM = (
    _WGS84_EQUATORIAL_RADIUS_KM,
    _WGS84_EQUATORIAL_RADIUS_KM,
    _WGS84_POLAR_RADIUS_KM,
)


@dataclass(frozen=True)
class ISLRules:
    max_distance_km: float
    max_connections_per_satellite: int
    require_line_of_sight: bool = False

    def __post_init__(self) -> None:
        distance = self.max_distance_km
        if isinstance(distance, bool) or not isfinite(distance) or distance < 0:
            raise ValueError("La distanza massima deve essere finita e non negativa.")
        degree = self.max_connections_per_satellite
        if isinstance(degree, bool) or not isinstance(degree, Integral) or degree < 0:
            raise ValueError("Il numero massimo di connessioni deve essere un intero non negativo.")
        if not isinstance(self.require_line_of_sight, bool):
            raise ValueError("Il controllo della linea di vista deve essere attivo o disattivo.")


@dataclass
class _ManagedLink:
    link: Any
    ready: bool


"""
start = (x1 / a, y1 / a, z1 / b)
end   = (x2 / a, y2 / a, z2 / b)
sono le coordinate normalizzate dei due satelliti rispetto 
all'ellissoide WGS84 (modello matematico della Terra)
dove a = _WGS84_EQUATORIAL_RADIUS_KM
      b = _WGS84_POLAR_RADIUS_KM
"""
def _line_of_sight(start: tuple[float, ...], end: tuple[float, ...]) -> bool:
    """Questa funzione serve per verificare che esiste un segmento che collega due satelliti e che non interseca la Terra."""
    direction = tuple(b - a for a, b in zip(start, end))
    length_squared = sum(value * value for value in direction)
    closest = 0.0
    if length_squared:
        projection = -sum(a * d for a, d in zip(start, direction)) / length_squared
        closest = min(1.0, max(0.0, projection))
    return sum((a + closest * d) ** 2 for a, d in zip(start, direction)) > 1.0


def select_links(
    positions: Mapping[int, Sequence[float]], rules: ISLRules,
) -> dict[tuple[int, int], float]:
    """Seleziona coppie NORAD e distanze in km da posizioni ECEF/ITRS in km."""
    vectors = {}
    for norad_id, position in positions.items():
        vector = tuple(map(float, position))
        if len(vector) != 3 or not all(map(isfinite, vector)):
            raise ValueError(f"Posizione ECEF non valida per NORAD {norad_id}.")
        vectors[norad_id] = vector

    if not rules.max_connections_per_satellite:
        return {}

    scaled = {}
    if rules.require_line_of_sight:
        scaled = {
            norad_id: tuple(value / radius for value, radius in zip(vector, _WGS84_AXES_KM))
            for norad_id, vector in vectors.items()
        }

    candidates = []
    for first, second in combinations(sorted(vectors), 2):
        distance = dist(vectors[first], vectors[second])
        if distance <= rules.max_distance_km and (
            not scaled or _line_of_sight(scaled[first], scaled[second])
        ):
            candidates.append((distance, first, second))

    selected = {}
    degree = Counter()
    limit = rules.max_connections_per_satellite
    for distance, first, second in sorted(candidates):
        if degree[first] < limit and degree[second] < limit:
            selected[first, second] = distance
            degree[first] += 1
            degree[second] += 1
    return selected


class ISLManager:
    """Riconcilia i propri link Mininet usando posizioni ECEF/ITRS in km."""

    def __init__(self, network: Any, rules: ISLRules) -> None:
        self._network = network
        self.rules = rules
        self._links: dict[tuple[int, int], _ManagedLink] = {}
        self._lock = Lock()

    @staticmethod
    def _run(switch: Any, *command: str) -> None:
        output, error, status = switch.pexec(*command)
        if status:
            detail = error.strip() or output.strip() or f"codice {status}"
            raise RuntimeError(f"{switch.name}: {' '.join(command)}: {detail}")

    @classmethod
    def _attach(cls, interface: Any) -> None:
        switch = interface.node
        # Usa le stesse opzioni di avvio OVS, incluso il numero di porta OpenFlow.
        options = split(switch.intfOpts(interface))
        cls._run(switch, "ovs-vsctl", "--may-exist", "add-port", switch.name, interface.name, *options)
        cls._run(switch, "ip", "link", "set", "dev", interface.name, "up")
        switch.TCReapply(interface)

    def _remove_link(self, pair: tuple[int, int], switches_started: bool) -> None:
        managed = self._links[pair]
        managed.ready = False
        link = managed.link
        interfaces = (link.intf1, link.intf2)
        if switches_started:
            for interface in interfaces:
                switch = interface.node
                self._run(switch, "ovs-vsctl", "--if-exists", "del-port", switch.name, interface.name)
        if link in self._network.links:
            self._network.delLink(link)
        # Il veth scompare su entrambi i lati. Mininet può conservarne i riferimenti.
        for interface in interfaces:
            interface.node.delIntf(interface)
        del self._links[pair]

    def update(
        self, positions: Mapping[int, Sequence[float]], switches: Mapping[int, Any],
        *, switches_started: bool,
    ) -> dict[tuple[int, int], float]:
        """Seleziona i link dalle posizioni e li applica alla rete."""
        if positions.keys() != switches.keys():
            raise ValueError("Posizioni e switch devono avere gli stessi identificativi NORAD.")
        selected = select_links(positions, self.rules)
        return self.apply_links(selected, switches, switches_started=switches_started)

    def apply_links(
        self, selected: Mapping[tuple[int, int], float], switches: Mapping[int, Any],
        *, switches_started: bool,
    ) -> dict[tuple[int, int], float]:
        """Applica uno snapshot completo e restituisce le distanze dei link attivi.

        Prima di network.start(), Mininet attaccherà le interfacce all'avvio.
        Gli aggiornamenti successivi collegano esplicitamente le nuove porte a OVS.
        """
        with self._lock:
            if any(first not in switches or second not in switches for first, second in selected):
                raise ValueError("Tutti i satelliti dei link devono avere uno switch associato.")

            for pair, managed in list(self._links.items()):
                link = managed.link
                first, second = pair
                if (
                    not managed.ready or pair not in selected
                    or link.intf1.node is not switches[first]
                    or link.intf2.node is not switches[second]
                ):
                    self._remove_link(pair, switches_started)

            for first, second in selected:
                pair = (first, second)
                if pair in self._links:
                    continue
                link = self._network.addLink(switches[first], switches[second])
                managed = self._links[pair] = _ManagedLink(link, ready=not switches_started)
                if switches_started:
                    try:
                        self._attach(link.intf1)
                        self._attach(link.intf2)
                    except Exception as error:
                        try:
                            self._remove_link(pair, switches_started)
                        except Exception as cleanup_error:
                            raise RuntimeError(
                                f"Errore sul link NORAD {pair}: {error}. "
                                f"Rimozione da riprovare: {cleanup_error}"
                            ) from error
                        raise
                    managed.ready = True
            return dict(selected)
