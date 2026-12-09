"""Commutazione degli ISL della timeline su un bridge OVS dedicato."""

from __future__ import annotations

import json
from dataclasses import dataclass
from subprocess import run
from typing import Any, Mapping
from uuid import uuid4


_OWNER_KEY = "leonida-fabric"
_MAX_OPENFLOW_PORT = 0xfeff
_FIRST_TERMINAL_PORT = 0x8000


@dataclass(frozen=True)
class _Terminal:
    switch_name: str
    switch_interface: str
    switch_port: int
    fabric_interface: str
    fabric_port: int


class ISLFabric:
    """Un terminale riutilizzabile per porta del satellite, con peer scelto a ogni epoch."""

    def __init__(self, name: str, switches: Mapping[int, Any], max_degree: int):
        self.name = name
        self._owner = uuid4().hex
        self._start_attempted = False
        self._started = False
        degree = min(max_degree, max(0, len(switches) - 1))
        if len(switches) * degree > _MAX_OPENFLOW_PORT or _FIRST_TERMINAL_PORT + degree - 1 > _MAX_OPENFLOW_PORT:
            raise ValueError("Il numero di terminali supera le porte disponibili sul bridge ISL.")

        self._terminals: dict[int, tuple[_Terminal, ...]] = {}
        fabric_port = 1
        for norad_id, switch in sorted(switches.items()):
            terminals = []
            for slot in range(degree):
                terminals.append(_Terminal(
                    switch.name, f"{switch.name}p{slot}", _FIRST_TERMINAL_PORT + slot,
                    f"{switch.name}f{slot}", fabric_port,
                ))
                fabric_port += 1
            self._terminals[norad_id] = tuple(terminals)
        self._pairs: dict[tuple[int, int], tuple[_Terminal, _Terminal]] = {}

    @staticmethod
    def _run(*command: str, data: str | None = None, timeout: int = 20) -> str:
        result = run(command, input=data, text=True, capture_output=True, timeout=timeout)
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip() or str(result.returncode)
            raise RuntimeError(f"{command[0]} per gli ISL: {detail}")
        return result.stdout

    def start(self) -> None:
        if self._started:
            return
        terminals = [terminal for group in self._terminals.values() for terminal in group]
        if not terminals:
            self._started = True
            return

        commands = [
            "--", "add-br", self.name,
            "--", "set", "Bridge", self.name, "fail_mode=secure", "protocols=OpenFlow14",
            f"external_ids:{_OWNER_KEY}={self._owner}",
        ]
        port_numbers = {}
        for terminal in terminals:
            for bridge, interface, peer, port in (
                (terminal.switch_name, terminal.switch_interface, terminal.fabric_interface, terminal.switch_port),
                (self.name, terminal.fabric_interface, terminal.switch_interface, terminal.fabric_port),
            ):
                commands.extend((
                    "--", "add-port", bridge, interface,
                    "--", "set", "Interface", interface, "type=patch",
                    f"options:peer={peer}", f"ofport_request={port}",
                ))
                port_numbers[interface] = port

        self._start_attempted = True
        self._run("ovs-vsctl", "--timeout=45", *commands, timeout=50)
        interfaces = json.loads(self._run(
            "ovs-vsctl", "--timeout=10", "--format=json", "--columns=name,ofport", "list", "Interface",
        ))
        actual = {row["name"]: row["ofport"] for row in (
            dict(zip(interfaces["headings"], values)) for values in interfaces["data"]
        )}
        missing = [name for name, port in port_numbers.items() if actual.get(name) != port]
        if missing:
            raise RuntimeError(f"Open vSwitch non ha predisposto {len(missing)} porte ISL, tra cui {missing[0]}.")
        self._started = True

    def activate_links(self, selected: Mapping[tuple[int, int], float]) -> dict[tuple[int, int], float]:
        """Applica i due sensi di ogni link, lasciando senza uscita i terminali liberi."""
        if not self._started:
            raise RuntimeError("Prepara le porte ISL prima di attivare i link.")
        if selected.keys() == self._pairs.keys():
            return dict(selected)

        pairs = {pair: self._pairs[pair] for pair in selected if pair in self._pairs}
        free = {satellite: set(group) for satellite, group in self._terminals.items()}
        for (first, second), (left, right) in pairs.items():
            free[first].remove(left)
            free[second].remove(right)

        for first, second in sorted(selected.keys() - pairs.keys()):
            if first >= second or not free.get(first) or not free.get(second):
                raise ValueError(f"Terminali ISL insufficienti o coppia non valida: {first}, {second}.")
            left = min(free[first], key=lambda terminal: terminal.fabric_port)
            right = min(free[second], key=lambda terminal: terminal.fabric_port)
            free[first].remove(left)
            free[second].remove(right)
            pairs[first, second] = left, right

        flows = []
        for left, right in pairs.values():
            flows.extend((
                f"priority=100,in_port={left.fabric_port},actions=output:{right.fabric_port}\n",
                f"priority=100,in_port={right.fabric_port},actions=output:{left.fabric_port}\n",
            ))
        self._run(
            "ovs-ofctl", "-O", "OpenFlow14", "--bundle", "replace-flows", self.name, "-",
            data="".join(flows),
        )
        self._pairs = pairs
        return dict(selected)

    def close(self) -> None:
        if self._start_attempted:
            owner = self._run(
                "ovs-vsctl", "--timeout=8", "--if-exists", "get", "Bridge", self.name,
                f"external_ids:{_OWNER_KEY}",
            )
            if owner.strip().strip('"') == self._owner:
                commands = []
                for group in self._terminals.values():
                    for terminal in group:
                        commands.extend((
                            "--", "--if-exists", "del-port", terminal.switch_name, terminal.switch_interface,
                        ))
                commands.extend(("--", "--if-exists", "del-br", self.name))
                self._run("ovs-vsctl", "--timeout=20", *commands, timeout=24)
        self._pairs.clear()
        self._start_attempted = False
        self._started = False
