"""Invia l'epoch di simulazione dall'host Mininet collegato al satellite."""

import json
import logging
import socket
import sys
from pathlib import Path
from subprocess import TimeoutExpired


EPOCH_HOST_IP = "192.0.2.1/24"
EPOCH_DESTINATION = ("192.0.2.255", 7002)
REPEAT_INTERVAL = 0.25
logger = logging.getLogger(__name__)


class EpochSender:
    def __init__(self, host, run_id):
        self._run_id = run_id
        self._sequence = 0
        channel, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        channel.settimeout(1)
        try:
            with receiver:
                self._process = host.popen(
                    [sys.executable, str(Path(__file__).resolve())],
                    stdin=receiver, stdout=None, stderr=None,
                )
        except BaseException:
            channel.close()
            raise
        self._channel = channel

    def publish(self, utc):
        self._sequence += 1
        payload = json.dumps({
            "run_id": self._run_id,
            "seq": self._sequence,
            "epoch_utc": utc.isoformat().replace("+00:00", "Z"),
        }).encode("ascii")
        try:
            self._channel.send(payload)
        except OSError as error:
            logger.warning("Invio dell'epoch simulata a Ryu fallito: %s", error)

    def close(self):
        self._channel.close()
        try:
            self._process.wait(timeout=1)
        except TimeoutExpired:
            self._process.kill()
            self._process.wait()


def _send_epochs():
    with socket.socket(fileno=0) as updates, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        updates.settimeout(REPEAT_INTERVAL)
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        latest = None
        while True:
            try:
                latest = updates.recv(1024)
                if not latest:
                    return
            except socket.timeout:
                # Ripeti l'ultimo stato mentre Ryu negozia o ripristina la connessione.
                pass
            if latest is not None:
                sender.sendto(latest, EPOCH_DESTINATION)


if __name__ == "__main__":
    _send_epochs()
