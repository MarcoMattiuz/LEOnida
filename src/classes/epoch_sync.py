"""
    Invia l'epoch di simulazione al controller Ryu via UDP sul loopback della VM
"""
import json
import logging
import socket
from threading import Event, Lock, Thread

DESTINATION_IP    = "127.0.0.1"
DESTINATION_PORT  = 7002
EPOCH_DESTINATION = (DESTINATION_IP, DESTINATION_PORT)
REPEAT_INTERVAL   = 0.25
logger = logging.getLogger(__name__)


class EpochSender:
    """
        Pubblica l'ultima epoch e la ripete finché non ne arriva una nuova.

        La ripetizione copre il caso in cui Ryu venga riavviato o non sia ancora
        in ascolto quando parte la simulazione.
    """

    def __init__(self):
        self._destination = EPOCH_DESTINATION
        self._sequence = 0
        self._latest = None
        self._lock = Lock()
        self._stop = Event()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._thread = Thread(target=self.repeat, name="epoch-sender", daemon=True)
        self._thread.start()


    def publish(self, utc):
        with self._lock:
            self._sequence += 1
            self._latest = json.dumps({
                "seq": self._sequence,
                "epoch_utc": utc.isoformat().replace("+00:00", "Z"),
            }).encode("ascii")
            payload = self._latest
        self.send(payload)


    def close(self):
        self._stop.set()
        self._thread.join(timeout=1)
        self._socket.close()


    def repeat(self):
        while not self._stop.wait(REPEAT_INTERVAL):
            with self._lock:
                payload = self._latest
            if payload is not None:
                self.send(payload)


    def send(self, payload):
        try:
            self._socket.sendto(payload, self._destination)
        except OSError as error:
            logger.warning("Fail sending epoch: %s", error)
