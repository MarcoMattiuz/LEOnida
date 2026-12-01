"""Caricamento della costellazione e aggiornamento dei link fra satelliti."""

from __future__ import annotations

import json
from dataclasses import fields
from datetime import datetime
from os import getuid
from pathlib import Path
from subprocess import check_output
from threading import RLock
from uuid import uuid4

import numpy as np
from comnetsemu.net import Containernet

from .constellation import Constellation
from .satellite import Satellite, SatelliteSwitch, _timescale
from .ISP_manager import ISPManager, ISPRules
from .calcolo_gateway import generate_global_gateways


def _load_constellation(path: Path) -> Constellation:
    with path.open(encoding="utf-8") as catalog:
        records = json.load(catalog)
    if not isinstance(records, list) or not records:
        raise ValueError(f"{path} deve contenere una lista non vuota di record GP/OMM.")

    satellite_fields = {field.name for field in fields(Satellite)}
    satellites: dict[int, Satellite] = {}
    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise ValueError(f"{path}: il record {index} deve essere un oggetto JSON.")
        norad_id = record.get("NORAD_CAT_ID")
        if isinstance(norad_id, str) and norad_id.isascii() and norad_id.isdecimal():
            norad_id = int(norad_id)
        if type(norad_id) is not int or norad_id <= 0:
            raise ValueError(f"{path}: NORAD_CAT_ID non valido al record {index}.")
        if norad_id in satellites:
            raise ValueError(f"{path}: NORAD_CAT_ID duplicato ({norad_id}).")

        values = {key: value for key, value in record.items() if key in satellite_fields}
        values["NORAD_CAT_ID"] = norad_id
        try:
            satellites[norad_id] = Satellite(**values)
        except TypeError as exc:
            raise ValueError(f"{path}: record OMM non valido per NORAD {norad_id}: {exc}") from exc
    return Constellation(satellites)


def _sample_positions(
    constellation: Constellation, epoch: str | datetime
) -> tuple[datetime, dict[int, np.ndarray]]:
    if isinstance(epoch, str):
        epoch = epoch.strip()
        if epoch.endswith("Z"):
            epoch = epoch[:-1] + "+00:00"
        epoch = datetime.fromisoformat(epoch)
    utc = Satellite.to_datetime(epoch)
    instant = _timescale().from_datetime(utc)
    return utc, {
        norad_id: satellite.at(instant)
        for norad_id, satellite in constellation.satellites.items()
    }


def _ovs_bridges() -> set[str]:
    return set(check_output(["ovs-vsctl", "list-br"], text=True).splitlines())


class Scenario:
    """Gestisce una rete Containernet di switch satellitari e gateway nella VM Linux.

    `init` e `update` accettano date con fuso orario e restituiscono le distanze
    in km dei link attivi, indicizzate per coppia ordinata di ID NORAD.
    """

    def __init__(
        self,
        satellites_file: str | Path,
        rules: ISPRules,
        gw_altitude_km: float = 1200.0,
        gw_min_elev_deg: float = 15.0,
    ) -> None:
        self.satellites_file = Path(satellites_file)
        self.rules = rules
        self.gw_altitude_km = gw_altitude_km
        self.gw_min_elev_deg = gw_min_elev_deg

        self.network: Containernet | None = None
        self.constellation: Constellation | None = None
        self.switches: dict[int, SatelliteSwitch] = {}
        self.gateways: dict[str, object] = {}
        self.gateway_positions_km: dict[str, np.ndarray] = {}
        self.epoch: datetime | None = None
        self.positions_km: dict[int, np.ndarray] = {}
        self._manager: ISPManager | None = None
        self._lock = RLock()

    def init(self, epoch: str | datetime) -> dict[tuple[int, int], float]:
        """Carica il catalogo, genera i gateway, propaga alla data comune e avvia la rete."""
        with self._lock:
            if self.network is not None:
                raise RuntimeError("Chiudi la rete corrente prima di inizializzare lo scenario.")
            if getuid() != 0:
                raise PermissionError(
                    "ComNetsEmu richiede i privilegi di amministratore. Avvia lo script con sudo."
                )

            constellation = _load_constellation(self.satellites_file)
            utc, positions = _sample_positions(constellation, epoch)

            gw_configs = generate_global_gateways(
                altitude_km=self.gw_altitude_km,
                min_elev_deg=self.gw_min_elev_deg,
            )

            # I nomi brevi separano i bridge da quelli di altre reti nella VM.
            prefix = f"l{uuid4().hex[:4]}"
            switch_names = {
                norad_id: f"{prefix}s{index}"
                for index, norad_id in enumerate(sorted(constellation.satellites), start=1)
            }
            gw_names = {
                cfg["id"]: f"{prefix}g{index}"
                for index, cfg in enumerate(gw_configs, start=1)
            }

            bridge_names = set(switch_names.values()) | set(gw_names.values())
            if not bridge_names.isdisjoint(_ovs_bridges()):
                raise RuntimeError("Nomi degli switch già in uso. Ripeti init().")

            network = Containernet(controller=None)
            self.network = network
            try:
                switches = {
                    norad_id: network.addSwitch(
                        name, cls=SatelliteSwitch, satellite=constellation.satellites[norad_id]
                    )
                    for norad_id, name in switch_names.items()
                }
                gateways = {
                    cfg["id"]: network.addSwitch(gw_names[cfg["id"]])
                    for cfg in gw_configs
                }
                gw_positions = {
                    cfg["id"]: cfg["pos_km"]
                    for cfg in gw_configs
                }

                manager = ISPManager(network, self.rules)
                links = manager.update(positions, switches, switches_started=False)
                network.start()

                missing_bridges = bridge_names - _ovs_bridges()
                if missing_bridges:
                    raise RuntimeError(f"Switch OVS non avviati: {', '.join(sorted(missing_bridges))}.")
            except BaseException:
                self.close()
                raise

            self.constellation = constellation
            self.switches = switches
            self.gateways = gateways
            self.gateway_positions_km = gw_positions
            self._manager = manager
            self.epoch = utc
            self.positions_km = positions
            return links

    def update(self, epoch: str | datetime) -> dict[tuple[int, int], float]:
        """Propaga alla nuova data e riconcilia i link della rete in esecuzione."""
        with self._lock:
            if self._manager is None or self.constellation is None:
                raise RuntimeError("Inizializza lo scenario con init() prima di aggiornarlo.")

            utc, positions = _sample_positions(self.constellation, epoch)
            links = self._manager.update(positions, self.switches, switches_started=True)
            self.epoch = utc
            self.positions_km = positions
            return links

    def close(self) -> None:
        """Arresta la rete dello scenario e libera i suoi switch e link."""
        with self._lock:
            if self.network is None:
                return
            self._manager = None
            self.network.stop()
            self.network = None
            self.constellation = None
            self.switches = {}
            self.gateways = {}
            self.gateway_positions_km = {}
            self.epoch = None
            self.positions_km = {}