"""Gateway terrestri: dati, visibilita' dei satelliti e switch Open vSwitch."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import cached_property
from math import asin, cos, degrees, isfinite, radians, sin
from typing import Iterable, List, Mapping, Sequence

import numpy as np
from mininet.node import OVSSwitch  # type: ignore

from .calcolo_gateway import DEFAULT_MIN_ELEV_DEG, generate_global_gateways
from .position import GeoPosition


# "GW" nei 16 bit alti del DPID: non puo' coincidere con un ID NORAD.
GATEWAY_DPID_PREFIX = 0x4757 << 48


@dataclass(frozen=True)
class GatewayRadioConfig:
    """Capacita' radio; ogni antenna segue al massimo un satellite alla volta."""

    antenna_count: int = 4
    max_active_satellites: int = 4
    min_elevation_deg: float = DEFAULT_MIN_ELEV_DEG

    def __post_init__(self) -> None:
        for value in (self.antenna_count, self.max_active_satellites):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("Il numero di antenne e satelliti deve essere intero positivo.")
        if self.max_active_satellites > self.antenna_count:
            raise ValueError("I satelliti attivi non possono superare le antenne disponibili.")
        if not isfinite(self.min_elevation_deg) or not 0.0 <= self.min_elevation_deg <= 90.0:
            raise ValueError("L'elevazione minima deve essere compresa tra 0 e 90 gradi.")


@dataclass(frozen=True)
class Gateway:
    """Identita', posizione e capacita' di un gateway; nessun collegamento attivo."""

    id: str
    name: str
    position: GeoPosition
    radio: GatewayRadioConfig

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("L'id del gateway deve essere una stringa non vuota.")

    @classmethod
    def from_dict(cls, record: dict) -> Gateway:
        """Costruisce un gateway da un record con position e radio annidati."""
        return cls(**dict(
            record,
            position=GeoPosition(**record["position"]),
            radio=GatewayRadioConfig(**record["radio"]),
        ))

    @classmethod
    def from_calcolo(
        cls, record: Mapping, radio: GatewayRadioConfig | None = None, altitude_km: float = 0.0,
    ) -> Gateway:
        """Converte un record di generate_global_gateways() ({'id', 'lat', 'lon', 'pos_km'}).

        pos_km viene ignorato: e' calcolato su una Terra sferica, mentre GeoPosition
        usa WGS84 come i satelliti.
        """
        gateway_id = str(record["id"])
        return cls(
            id=gateway_id,
            name=str(record.get("name", gateway_id)),
            position=GeoPosition(float(record["lat"]), float(record["lon"]), altitude_km),
            radio=radio or GatewayRadioConfig(),
        )

    def to_dict(self) -> dict:
        return asdict(self)

    def at(self, time=None) -> np.ndarray:
        """Posizione ECEF/ITRS in km (fissa nel tempo)."""
        return self.position.at(time)

    def subpoint(self, time=None) -> tuple[float, float, float]:
        return self.position.subpoint(time)

    @cached_property
    def _ecef_km(self) -> np.ndarray:
        return self.position.at()

    @cached_property
    def _up(self) -> np.ndarray:
        """Normale all'ellissoide WGS84 nel punto del gateway (zenit locale)."""
        lat = radians(self.position.latitude_deg)
        lon = radians(self.position.longitude_deg)
        return np.array([cos(lat) * cos(lon), cos(lat) * sin(lon), sin(lat)])

    def look(self, satellite_km: Sequence[float]) -> tuple[float, float]:
        """Elevazione in gradi e distanza obliqua in km verso una posizione ECEF."""
        line_of_sight = np.asarray(satellite_km, dtype=float) - self._ecef_km
        distance = float(np.linalg.norm(line_of_sight))
        if distance == 0.0:
            return 90.0, 0.0
        sine = float(line_of_sight @ self._up) / distance
        return degrees(asin(max(-1.0, min(1.0, sine)))), distance

    def visible_satellites(
        self, positions: Mapping[int, Sequence[float]],
    ) -> list[tuple[int, float, float]]:
        """(NORAD, elevazione, distanza) sopra l'elevazione minima, dal piu' alto."""
        visible = []
        for norad_id, position in positions.items():
            elevation, distance = self.look(position)
            if elevation >= self.radio.min_elevation_deg:
                visible.append((norad_id, elevation, distance))
        visible.sort(key=lambda item: (-item[1], item[0]))
        return visible

    def select_satellites(self, positions: Mapping[int, Sequence[float]]) -> dict[int, float]:
        """Satelliti da collegare (al massimo max_active_satellites) con distanza in km."""
        best = self.visible_satellites(positions)[: self.radio.max_active_satellites]
        return {norad_id: distance for norad_id, _, distance in best}


def gateways_from_calcolo(
    records: Iterable[Mapping], radio: GatewayRadioConfig | None = None,
) -> list[Gateway]:
    """Crea gli oggetti Gateway dall'output di generate_global_gateways()."""
    gateways = [Gateway.from_calcolo(record, radio) for record in records]
    ids = [gateway.id for gateway in gateways]
    if len(ids) != len(set(ids)):
        raise ValueError("Gli id dei gateway devono essere univoci.")
    return gateways


def select_gateway_links(
    gateways: Iterable[Gateway], positions: Mapping[int, Sequence[float]],
) -> dict[tuple[str, int], float]:
    """Link gateway-satellite attivi: {(id gateway, NORAD): distanza km}."""
    links: dict[tuple[str, int], float] = {}
    for gateway in gateways:
        for norad_id, distance in gateway.select_satellites(positions).items():
            links[gateway.id, norad_id] = distance
    return links


def gateway_dpid(index: int) -> str:
    """DPID OpenFlow (16 cifre esadecimali) del gateway numero index, da 1."""
    if isinstance(index, bool) or not isinstance(index, int) or not 1 <= index <= 0xFFFF_FFFF:
        raise ValueError("L'indice del gateway deve essere un intero tra 1 e 2^32-1.")
    return format(GATEWAY_DPID_PREFIX | index, "016x")


def is_gateway_dpid(dpid: int) -> bool:
    """Per Ryu: distingue gli switch gateway dai satelliti."""
    return dpid >> 48 == GATEWAY_DPID_PREFIX >> 48


class GatewaySwitch(OVSSwitch):
    """Switch OpenFlow che rappresenta un gateway nella rete emulata."""

    def __init__(self, name: str, gateway: Gateway, **params):
        if "dpid" not in params:
            # Senza dpid Mininet lo ricava dal nome e potrebbe coincidere con un satellite.
            raise ValueError("Specifica il dpid del gateway con gateway_dpid().")
        self.gateway = gateway
        params.setdefault("protocols", "OpenFlow13")
        super().__init__(name, **params)

    def at(self, time=None):
        return self.gateway.at(time)

    def subpoint(self, time=None):
        return self.gateway.subpoint(time)


def create_gws(
    net,
    gateways: Sequence[Gateway] | None = None,
    prefix: str = "gw",
    **switch_params,
) -> List[OVSSwitch]:  # type: ignore
    """Aggiunge un GatewaySwitch alla rete per ogni gateway e restituisce gli switch.

    Senza gateways, li calcola con generate_global_gateways() per la copertura globale.
    Va chiamata prima di net.start(). Ogni switch ha l'oggetto Gateway in .gateway
    (posizione, radio, select_satellites...).
    """
    if gateways is None:
        gateways = gateways_from_calcolo(generate_global_gateways())

    switches: List[OVSSwitch] = []
    for index, gateway in enumerate(gateways, start=1):
        switches.append(net.addSwitch(
            f"{prefix}{index}",
            cls=GatewaySwitch,
            gateway=gateway,
            dpid=gateway_dpid(index),
            **switch_params,
        ))
    return switches