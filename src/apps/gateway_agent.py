"""Agente gateway vuoto: punto di ingresso per la futura logica del dispositivo."""

import argparse
import signal


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="Percorso della futura configurazione nel container.")
    parser.parse_args()

    def stop(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    # Qui verranno aggiunti la configurazione e il comportamento del gateway.
    while True:
        signal.pause()


if __name__ == "__main__":
    main()
