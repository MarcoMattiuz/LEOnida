"""Caricamento della costellazione e aggiornamento dei link fra satelliti."""

from __future__ import annotations

import json
from contextlib import ExitStack
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from os import getuid, sysconf
from pathlib import Path
from subprocess import check_output
from threading import RLock
from uuid import uuid4

import numpy as np
from comnetsemu.net import Containernet
from mininet.node import RemoteController

from .constellation import Constellation
from .epoch_sync import EPOCH_HOST_IP, EpochSender
from .isl_fabric import ISLFabric
from .satellite import Satellite, SatelliteSwitch, _timescale
from .ISL_manager import ISLManager, ISLRules, select_links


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


def _parse_epoch(epoch: str | datetime) -> datetime:
    if isinstance(epoch, str):
        epoch = epoch.strip()
        if epoch.endswith("Z"):
            epoch = epoch[:-1] + "+00:00"
        epoch = datetime.fromisoformat(epoch)
    return Satellite.to_datetime(epoch)


def _sample_positions(
    constellation: Constellation, epoch: str | datetime
) -> tuple[datetime, dict[int, np.ndarray]]:
    utc = _parse_epoch(epoch)
    instant = _timescale().from_datetime(utc)
    return utc, {
        norad_id: satellite.at(instant)
        for norad_id, satellite in constellation.satellites.items()
    }


def _ovs_bridges() -> set[str]:
    return set(check_output(["ovs-vsctl", "list-br"], text=True).splitlines())


@dataclass(frozen=True)
class ScenarioState:
    """Posizioni ECEF e link selezionati a un singolo istante UTC, in km."""

    utc: datetime
    positions_km: dict[int, np.ndarray]
    links_km: dict[tuple[int, int], float]


def _check_timeline_memory(samples: int, satellites: int, max_degree: int) -> None:
    try:
        free_bytes = sysconf("SC_AVPHYS_PAGES") * sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return

    max_links = satellites * min(max_degree, satellites - 1) // 2
    # Stima per data, dizionari, vettori NumPy, link e indice della timeline.
    estimated_bytes = samples * (512 + 256 * satellites + 128 * max_links)
    if 0 < free_bytes < estimated_bytes:
        raise ValueError(
            f"I {samples:,} stati richiesti superano la memoria libera stimata. "
            "Accorcia il periodo o aumenta il passo temporale.".replace(",", ".")
        )


class Scenario:
    """Gestisce una rete Containernet di switch satellitari nella VM Linux.

    `init` e `update` accettano date con fuso orario e restituiscono le distanze
    in km dei link attivi, indicizzate per coppia ordinata di ID NORAD.
    """

    def __init__(
        self, satellites_file: str | Path, rules: ISLRules, *, ryu_port: int | None = None
    ) -> None:
        if ryu_port is not None and not 1 <= ryu_port <= 65535:
            raise ValueError("La porta OpenFlow di Ryu deve essere compresa tra 1 e 65535.")
        self.satellites_file = Path(satellites_file)
        self.rules = rules
        self.ryu_port = ryu_port
        self.network: Containernet | None = None
        self.constellation: Constellation | None = None
        self.prepared_constellation: Constellation | None = None
        self.timeline: dict[datetime, ScenarioState] = {}
        self._calculated_window: tuple[datetime, datetime, timedelta, ISLRules] | None = None
        self._calculated_timeline: dict[datetime, ScenarioState] | None = None
        self.switches: dict[int, SatelliteSwitch] = {}
        self.epoch: datetime | None = None
        self.positions_km: dict[int, np.ndarray] = {}
        self._manager: ISLManager | None = None
        self._fabric: ISLFabric | None = None
        self._fabric_name: str | None = None
        self._epoch_sender: EpochSender | None = None
        self._lock = RLock()

    def precalculate(
        self, start_utc: str | datetime, end_utc: str | datetime, step: timedelta
    ) -> dict[datetime, ScenarioState]:
        """Precalcola il periodo, estremi inclusi, senza modificare la rete."""
        start = _parse_epoch(start_utc)
        end = _parse_epoch(end_utc)
        if end < start:
            raise ValueError("La fine del periodo deve essere uguale o successiva all'inizio.")
        if not isinstance(step, timedelta):
            raise TypeError("Il passo temporale deve essere un timedelta.")
        if step <= timedelta(0):
            raise ValueError("Il passo temporale deve essere positivo.")

        with self._lock:
            constellation = (
                self.constellation or self.prepared_constellation
                or _load_constellation(self.satellites_file)
            )
            window = (start, end, step, self.rules)
            if (
                window == self._calculated_window and self.timeline is self._calculated_timeline
                and constellation is self.prepared_constellation
            ):
                return self.timeline
            intervals, remainder = divmod(end - start, step)
            _check_timeline_memory(
                intervals + bool(remainder) + 1,
                len(constellation.satellites),
                self.rules.max_connections_per_satellite,
            )
            timeline = {}
            epoch = start
            while True:
                timeline[epoch] = self._calculate_state(constellation, epoch)
                if epoch == end:
                    break
                epoch += min(step, end - epoch)

            self.prepared_constellation = constellation
            self.timeline = timeline
            self._calculated_window = window
            self._calculated_timeline = timeline
            return timeline

    def _calculate_state(self, constellation: Constellation, utc: datetime) -> ScenarioState:
        _, positions = _sample_positions(constellation, utc)
        return ScenarioState(utc, positions, select_links(positions, self.rules))

    def _state_at(self, constellation: Constellation, epoch: str | datetime) -> ScenarioState:
        utc = _parse_epoch(epoch)
        if not self.timeline:
            return self._calculate_state(constellation, utc)
        try:
            return self.timeline[utc]
        except KeyError:
            raise ValueError(f"L'istante {utc.isoformat()} non è presente nel precalcolo.") from None

    def init(self, epoch: str | datetime) -> dict[tuple[int, int], float]:
        """Recupera lo stato alla data comune e avvia la rete."""
        return self._init(epoch, prepared=False)

    def prepare_network(self, epoch: str | datetime) -> dict[tuple[int, int], float]:
        """Predispone gli switch e le porte ISL riutilizzabili della timeline."""
        with self._lock:
            if not self.timeline:
                raise ValueError("Precalcola la timeline prima di preparare la rete.")
            if self.network is None:
                return self._init(epoch, prepared=True)

            assert self.constellation is not None
            state = self._state_at(self.constellation, epoch)
            try:
                fabric = self._fabric
                if fabric is None:
                    assert self._manager is not None
                    self._manager.apply_links({}, self.switches, switches_started=True)
                    fabric = self._start_fabric(self.switches)
                    self._manager = None
                links = fabric.activate_links(state.links_km)
                self._publish(state)
            except BaseException:
                self.close()
                raise
            return links

    def _start_fabric(self, switches: dict[int, SatelliteSwitch]) -> ISLFabric:
        assert self._fabric_name is not None
        fabric = ISLFabric(self._fabric_name, switches, self.rules.max_connections_per_satellite)
        self._fabric = fabric
        fabric.start()
        return fabric

    def _init(
        self, epoch: str | datetime, *, prepared: bool,
    ) -> dict[tuple[int, int], float]:
        with self._lock:
            if self.network is not None:
                raise RuntimeError("Chiudi la rete corrente prima di inizializzare lo scenario.")
            if getuid() != 0:
                raise PermissionError(
                    "ComNetsEmu richiede i privilegi di amministratore. Avvia lo script con sudo."
                )

            constellation = self.prepared_constellation or _load_constellation(self.satellites_file)
            state = self._state_at(constellation, epoch)
            # I nomi brevi separano i bridge da quelli di altre reti nella VM.
            run_id = uuid4().hex
            prefix = f"l{run_id[:4]}"
            switch_names = {
                norad_id: f"{prefix}{index}"
                for index, norad_id in enumerate(sorted(constellation.satellites), start=1)
            }
            bridge_names = set(switch_names.values())
            fabric_name = f"{prefix}f"
            if not (bridge_names | {fabric_name}).isdisjoint(_ovs_bridges()):
                raise RuntimeError("Nomi degli switch già in uso. Ripeti init().")

            network = Containernet(controller=None)
            self.network = network
            self._fabric_name = fabric_name
            try:
                if self.ryu_port is not None:
                    network.addController(
                        "ryu", controller=RemoteController, ip="127.0.0.1", port=self.ryu_port
                    )
                switches = {
                    norad_id: network.addSwitch(
                        name, cls=SatelliteSwitch, satellite=constellation.satellites[norad_id],
                        batch=True,
                    )
                    for norad_id, name in switch_names.items()
                }
                epoch_host = None
                if self.ryu_port is not None:
                    epoch_host = network.addHost(f"{prefix}ep", ip=EPOCH_HOST_IP)
                    network.addLink(epoch_host, next(iter(switches.values())))
                if not prepared:
                    self._manager = ISLManager(network, self.rules)
                    links = self._manager.apply_links(state.links_km, switches, switches_started=False)
                network.start()

                missing_bridges = bridge_names - _ovs_bridges()
                if missing_bridges:
                    raise RuntimeError(f"Switch OVS non avviati: {', '.join(sorted(missing_bridges))}.")
                if prepared:
                    links = self._start_fabric(switches).activate_links(state.links_km)
                if epoch_host is not None:
                    self._epoch_sender = EpochSender(epoch_host, run_id)
                self.constellation = constellation
                self.switches = switches
                self._publish(state)
            except BaseException:
                self.close()
                raise
            return links

    def update(self, epoch: str | datetime) -> dict[tuple[int, int], float]:
        """Applica lo stato della data richiesta alla rete in esecuzione."""
        with self._lock:
            if self.constellation is None:
                raise RuntimeError("Inizializza lo scenario con init() prima di aggiornarlo.")

            state = self._state_at(self.constellation, epoch)
            if self._fabric is not None:
                try:
                    links = self._fabric.activate_links(state.links_km)
                except BaseException:
                    self.close()
                    raise
            else:
                assert self._manager is not None
                links = self._manager.apply_links(state.links_km, self.switches, switches_started=True)
            self._publish(state)
            return links

    def _publish(self, state: ScenarioState) -> None:
        self.epoch = state.utc
        self.positions_km = state.positions_km
        if self._epoch_sender is not None:
            self._epoch_sender.publish(state.utc)

    def close(self) -> None:
        """Arresta la rete e conserva il precalcolo per un nuovo avvio."""
        with self._lock:
            if self.network is None:
                return
            try:
                with ExitStack() as cleanup:
                    cleanup.callback(self.network.stop)
                    if self._fabric is not None:
                        cleanup.callback(self._fabric.close)
                    if self._epoch_sender is not None:
                        cleanup.callback(self._epoch_sender.close)
            finally:
                self._epoch_sender = None
                self._fabric = None
                self._fabric_name = None
                self._manager = None
                self.network = None
                self.constellation = None
                self.switches = {}
                self.epoch = None
                self.positions_km = {}
