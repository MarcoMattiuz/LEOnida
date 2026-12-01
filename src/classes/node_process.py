"""Avvio e arresto di un'applicazione Python dentro un DockerHost."""

from __future__ import annotations

from math import isfinite
from pathlib import Path
import signal
from subprocess import Popen, TimeoutExpired
from uuid import uuid4


APPS_DIRECTORY = Path(__file__).resolve().parent.parent / "apps"
CONTAINER_APPS_DIRECTORY = "/opt/leonida/apps"


def mount_apps(params: dict) -> None:
    """Aggiunge gli script locali in sola lettura, preservando gli altri volumi."""
    docker_args = dict(params.get("docker_args") or {})
    volumes = docker_args.get("volumes") or {}
    source = str(APPS_DIRECTORY)
    if isinstance(volumes, dict):
        volumes = dict(volumes)
        volumes[source] = {"bind": CONTAINER_APPS_DIRECTORY, "mode": "ro"}
    elif isinstance(volumes, list):
        volumes = list(volumes)
        volumes.append(f"{source}:{CONTAINER_APPS_DIRECTORY}:ro")
    else:
        raise TypeError("docker_args['volumes'] deve essere un dizionario o una lista.")
    docker_args["volumes"] = volumes
    params["docker_args"] = docker_args


# exec mantiene lo stesso PID passando dal launcher allo script dell'agente.
_LAUNCHER = """
import os
from pathlib import Path
import sys

Path(sys.argv[1]).write_text(str(os.getpid()), encoding='ascii')
os.execvp(sys.argv[2], sys.argv[2:])
"""

# Il PID e' quello interno al container, diverso da quello di docker exec.
# Il token evita di segnalare un altro processo se il vecchio PID e' riutilizzato.
_SIGNAL_PROCESS = r"""
import os
from pathlib import Path
import sys
import time

pid_file = Path(sys.argv[1])
deadline = time.monotonic() + 2.0
while not pid_file.exists() and time.monotonic() < deadline:
    time.sleep(0.02)
if not pid_file.exists():
    sys.exit(0)
pid = int(pid_file.read_text(encoding='ascii'))
if pid <= 1:
    sys.exit('PID del processo non valido')
try:
    environment = Path('/proc/{}/environ'.format(pid)).read_bytes().split(b'\0')
    expected = ('LEONIDA_PROCESS_TOKEN=' + sys.argv[2]).encode()
    if expected in environment:
        os.kill(pid, int(sys.argv[3]))
except (FileNotFoundError, ProcessLookupError):
    pass
"""

_REMOVE_PID_FILE = """
from pathlib import Path
import sys

try:
    Path(sys.argv[1]).unlink()
except FileNotFoundError:
    pass
"""


class NodeProcess:
    """Gestisce un solo processo, avviato esplicitamente dopo la rete.

    Il container deve includere python3. Le configurazioni opzionali sono
    percorsi interni al container e saranno predisposte dal gestore scenari.
    """

    def __init__(self, node, script_name: str):
        self.node = node
        self.script_path = f"{CONTAINER_APPS_DIRECTORY}/{script_name}"
        self.process: Popen | None = None
        self._token: str | None = None
        self._pid_file: str | None = None

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, config_path: str | None = None, **popen_params) -> Popen:
        if self.is_running():
            raise RuntimeError(f"Il processo di {self.node.name} e' gia' in esecuzione.")
        if self.process is not None:
            self.stop()
        if not self.node._is_container_running():
            raise RuntimeError(f"Il container {self.node.name} non e' in esecuzione.")
        self._token = uuid4().hex
        self._pid_file = f"/tmp/leonida-{self._token}.pid"
        command = [
            "env", f"LEONIDA_PROCESS_TOKEN={self._token}",
            "python3", "-c", _LAUNCHER, self._pid_file,
            "python3", "-u", self.script_path,
        ]
        if config_path is not None:
            command.extend(["--config", str(config_path)])
        self.process = self.node.popen(command, **popen_params)
        if self.process is None:
            raise RuntimeError(f"Impossibile avviare il processo di {self.node.name}.")
        return self.process

    def _exec(self, code: str, *args: str) -> None:
        result = self.node.dins.exec_run(["python3", "-c", code, *args])
        if result.exit_code != 0:
            raise RuntimeError(
                f"Errore nella gestione del processo di {self.node.name}: {result.output!r}"
            )

    def stop(self, timeout: float = 5.0) -> None:
        """Invia SIGTERM nel container e, se necessario, SIGKILL."""
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("Il timeout deve essere un numero positivo finito.")
        if self.process is None:
            return
        if self.node._is_container_running():
            self._exec(_SIGNAL_PROCESS, self._pid_file, self._token, str(int(signal.SIGTERM)))
            try:
                self.process.wait(timeout=timeout)
            except TimeoutExpired:
                self._exec(_SIGNAL_PROCESS, self._pid_file, self._token, str(int(signal.SIGKILL)))
                self.process.wait(timeout=timeout)
            self._exec(_REMOVE_PID_FILE, self._pid_file)
        else:
            if self.is_running():
                self.process.kill()
            self.process.wait(timeout=timeout)
        self.process = None
        self._pid_file = None
        self._token = None
