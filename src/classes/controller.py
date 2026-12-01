"""Identita' del controller e container che ne ospitera' l'applicazione."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from comnetsemu.node import DockerHost  # type: ignore

from Classes.node_process import NodeProcess, mount_apps


@dataclass(frozen=True)
class NetworkController:
    """Descrizione del controller, senza posizione geografica obbligatoria."""

    id: str
    name: str

    @classmethod
    def from_dict(cls, record: dict) -> NetworkController:
        return cls(**record)

    def to_dict(self) -> dict:
        return asdict(self)


class ControllerNode(DockerHost):
    """Container del controller; l'applicazione OpenFlow sara' aggiunta dopo.

    Questo oggetto rappresenta il nodo Docker, non un RemoteController Mininet.
    """

    def __init__(self, name: str, controller: NetworkController, **params):
        self.controller = controller
        self._application = NodeProcess(self, "controller_app.py")
        mount_apps(params)
        super().__init__(name, **params)

    @property
    def controller_process(self):
        return self._application.process

    def start_controller(self, config_path: str | None = None, **popen_params):
        """Avvia l'applicazione nel container dopo aver predisposto la rete."""
        return self._application.start(config_path, **popen_params)

    def is_controller_running(self) -> bool:
        return self._application.is_running()

    def stop_controller(self, timeout: float = 5.0) -> None:
        self._application.stop(timeout)

    def terminate(self):
        try:
            self.stop_controller()
        finally:
            super().terminate()
