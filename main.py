<<<<<<< HEAD
"""Inizializza lo scenario di prova LEOnida."""

from argparse import ArgumentParser
from pathlib import Path
from shutil import which
from socket import create_connection, socket
from subprocess import Popen, TimeoutExpired
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from src.classes.ISL_manager import ISLRules


PROJECT_ROOT = Path(__file__).resolve().parent
TEST_CATALOG = PROJECT_ROOT / "assets" / "iris2_scenario_test.json"
INITIAL_EPOCH = "2026-11-18T00:00:00Z"
RYU_APP = PROJECT_ROOT / "src" / "classes" / "ryucontroller.py"
RYU_HOST = "127.0.0.1"
OPENFLOW_TIMEOUT = 10
LINK_RULES = ISLRules(
    max_distance_km=1500,
    max_connections_per_satellite=3,
    require_line_of_sight=True,
)


def wait_for_ryu(process, check, timeout_message):
    deadline = monotonic() + OPENFLOW_TIMEOUT
    while monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Ryu si è chiuso con codice {process.returncode}.")
        if check():
            return
        sleep(0.1)
    raise RuntimeError(timeout_message)


def ryu_is_listening(port):
    try:
        with create_connection((RYU_HOST, port), timeout=0.2):
            return True
    except OSError:
        return False


def wait_for_switch_events(process, log_path, norad_ids, event):
    missing = set(norad_ids)

    def all_events_logged():
        log = log_path.read_text(encoding="utf-8", errors="replace")
        missing.difference_update(
            norad_id
            for norad_id in norad_ids
            if f"Switch satellitare {event} (NORAD {norad_id})" in log
        )
        return not missing

    try:
        wait_for_ryu(process, all_events_logged, f"Tempo esaurito per l'evento '{event}'.")
    except RuntimeError as exc:
        ids = ", ".join(str(norad_id) for norad_id in sorted(missing))
        raise RuntimeError(f"{exc} Conferma mancante per NORAD {ids}.") from exc


def run_scenario(ryu_port, *, ryu_process=None, ryu_log=None):
    from src.classes.scenario import Scenario

    scenario = Scenario(TEST_CATALOG, LINK_RULES, ryu_port=ryu_port)
    try:
        links = scenario.init(INITIAL_EPOCH)
        norad_ids = tuple(scenario.switches)
        if ryu_process is not None:
            wait_for_switch_events(ryu_process, ryu_log, norad_ids, "connesso")
        elif not scenario.network.waitConnected(timeout=OPENFLOW_TIMEOUT):
            raise RuntimeError(f"Connessione a Ryu sulla porta {ryu_port} incompleta.")
        print(
            f"Scenario inizializzato a {INITIAL_EPOCH} "
            f"con {len(norad_ids)} satelliti e {len(links)} ISL.",
            flush=True,
        )
        for (first, second), distance_km in sorted(links.items()):
            print(f"NORAD {first} ↔ {second} ({distance_km:.2f} km)", flush=True)
    finally:
        scenario.close()

    if ryu_process is not None:
        wait_for_switch_events(ryu_process, ryu_log, norad_ids, "disconnesso")
        print(f"Eventi OpenFlow verificati per {len(norad_ids)} switch.", flush=True)


def run_with_local_ryu(run=run_scenario):
    ryu_manager = which("ryu-manager")
    if ryu_manager is None:
        raise RuntimeError("ryu-manager non trovato. Installa Ryu nella VM ComNetsEmu.")

    with socket() as listener:
        listener.bind((RYU_HOST, 0))
        port = listener.getsockname()[1]

    with TemporaryDirectory(prefix="leonida-ryu-") as temp_dir:
        log_path = Path(temp_dir) / "ryu.log"
        log_path.touch()
        process = Popen(
            [
                ryu_manager,
                "--ofp-listen-host", RYU_HOST,
                "--ofp-tcp-listen-port", str(port),
                "--log-file", str(log_path),
                "--use-stderr",
                str(RYU_APP),
            ],
            start_new_session=True,
        )
        try:
            wait_for_ryu(
                process,
                lambda: ryu_is_listening(port),
                f"Ryu non risponde sulla porta {port}.",
            )
            run(port, ryu_process=process, ryu_log=log_path)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except TimeoutExpired:
                process.kill()
                process.wait()


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--ryu-port", type=int, help="Porta di un controller Ryu già avviato nella VM.")
    args = parser.parse_args()
    try:
        if args.ryu_port is None:
            run_with_local_ryu()
        else:
            run_scenario(args.ryu_port)
    except (PermissionError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
=======
"""Inizializza lo scenario di prova LEOnida."""

from pathlib import Path

from src.classes.ISP_manager import ISPRules
from src.classes.scenario import Scenario


TEST_CATALOG = Path(__file__).resolve().parent / "assets" / "iris2_leo_synthetic.json"
INITIAL_EPOCH = "2026-11-18T00:00:00Z"
LINK_RULES = ISPRules(
    max_distance_km=1500,
    max_connections_per_satellite=3,
    require_line_of_sight=True,
)


def main() -> None:
    scenario = Scenario(TEST_CATALOG, LINK_RULES)
    try:
        links = scenario.init(INITIAL_EPOCH)
        print(
            f"Scenario inizializzato a {INITIAL_EPOCH} "
            f"con {len(scenario.switches)} satelliti e {len(links)} ISL."
        )
        for (first, second), distance_km in sorted(links.items()):
            print(f"NORAD {first} ↔ {second} ({distance_km:.2f} km)")
    except PermissionError as exc:
        raise SystemExit(str(exc)) from None
    finally:
        scenario.close()


if __name__ == "__main__":
    main()
>>>>>>> calcolo_GW
