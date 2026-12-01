<<<<<<< HEAD
"""Serve il globo con satelliti, collegamenti e orbite nella VM ComNetsEmu."""

from __future__ import annotations

import json
import sys
from argparse import ArgumentParser
from datetime import datetime, timedelta
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from os import getuid
from pathlib import Path
from threading import TIMEOUT_MAX, Condition, Thread
from time import monotonic
from typing import TYPE_CHECKING, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from src.classes.constellation import Constellation
    from src.classes.satellite import Satellite
    from src.classes.scenario import Scenario


WEB_DIRECTORY = Path(__file__).resolve().parent
PUBLIC_PATHS = {"/", "/index.html", "/style.css", "/script.js"}
DEFAULT_DURATION = timedelta(minutes=30)
DEFAULT_STEP_MS = 10_000
NETWORK_UPDATE_ERROR = "Aggiornamento della rete fallito. Consulta i log del server."


def _orbit_paths(satellites: Iterable[Satellite], utc: datetime) -> list[list[list[float]]]:
    from src.classes.satellite import _timescale

    reference = _timescale().from_datetime(utc)
    represented = set()
    paths = []
    for satellite in satellites:
        # La fase distingue le posizioni lungo la stessa orbita nominale.
        elements = (
            satellite.EPOCH, satellite.MEAN_MOTION, satellite.ECCENTRICITY,
            satellite.INCLINATION, satellite.RA_OF_ASC_NODE, satellite.ARG_OF_PERICENTER,
            satellite.BSTAR, satellite.MEAN_MOTION_DOT, satellite.MEAN_MOTION_DDOT,
            satellite.EPHEMERIS_TYPE,
        )
        if elements in represented:
            continue
        try:
            path_km = satellite.sample_orbit(reference)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            continue
        paths.append((path_km * 1000).tolist())
        represented.add(elements)
    return paths


def _epoch_text(epoch: datetime) -> str:
    return epoch.isoformat().replace("+00:00", "Z")


def _satellite_snapshot(
    constellation: Constellation,
    utc: datetime,
    positions_km: Mapping[int, Sequence[float]],
    links: Iterable[tuple[int, int]],
    can_advance: bool,
    timeline: Mapping[str, str | int | bool | None],
) -> bytes:
    satellites = [
        {
            "norad_id": norad_id,
            "name": satellite.OBJECT_NAME,
            "position_ecef_m": [float(axis) * 1000 for axis in positions_km[norad_id]],
        }
        for norad_id, satellite in constellation.satellites.items()
    ]
    return json.dumps(
        {
            "epoch_utc": _epoch_text(utc),
            "satellites": satellites,
            "links": list(links),
            "orbits": _orbit_paths(constellation.satellites.values(), utc),
            "can_advance": can_advance,
            "timeline": timeline,
        },
        allow_nan=False,
    ).encode("utf-8")


class WebScenario:
    def __init__(self, scenario: Scenario, initial_epoch: str):
        self._scenario = scenario
        self._condition = Condition()
        self._closed = False
        self._deadline: float | None = None
        self._playback_error: str | None = None
        self._rendered = None
        self.can_advance = getuid() == 0
        start = datetime.fromisoformat(initial_epoch.replace("Z", "+00:00"))
        self.configure(start, start + DEFAULT_DURATION, DEFAULT_STEP_MS)
        self._worker = Thread(target=self._run_playback, name="timeline", daemon=True)
        self._worker.start()

    @property
    def snapshot(self) -> bytes:
        with self._condition:
            timeline = {
                "start_utc": _epoch_text(self._epochs[0]),
                "end_utc": _epoch_text(self._epochs[-1]),
                "step_ms": self._step_ms,
                "sample_count": len(self._epochs),
                "index": self._index,
                "playing": self._deadline is not None,
                "error": self._playback_error,
            }
            if self._rendered is not None and self._rendered[0] == timeline:
                return self._rendered[1]
            state = self._scenario.timeline[self._epochs[self._index]]
            constellation = self._scenario.prepared_constellation
            assert constellation is not None

        # La preparazione della risposta grafica può avvenire mentre la rete avanza.
        rendered = _satellite_snapshot(
            constellation, state.utc, state.positions_km, state.links_km,
            self.can_advance, timeline,
        )
        with self._condition:
            self._rendered = (timeline, rendered)
        return rendered

    def configure(self, start_utc: str | datetime, end_utc: str | datetime, step_ms: int) -> None:
        if type(step_ms) is not int or step_ms <= 0:
            raise ValueError("L'incremento deve essere un numero intero positivo di millisecondi.")
        try:
            step = timedelta(milliseconds=step_ms)
        except OverflowError as error:
            raise ValueError("L'incremento è troppo grande.") from error

        with self._condition:
            self._check_open()
            timeline = self._scenario.precalculate(start_utc, end_utc, step)
            self._pause()
            self._epochs = tuple(timeline)
            self._step_ms = step_ms
            self._index = 0
            self._playback_error = None
            self._rendered = None
            if self._scenario.network is not None:
                self._scenario.close()

    def seek(self, index: int) -> None:
        with self._condition:
            self._check_open()
            if type(index) is not int or not 0 <= index < len(self._epochs):
                raise ValueError("Seleziona un istante all'interno della timeline.")
            self._pause()
            self._apply(index)
            self._playback_error = None

    def playback(self, playing: bool) -> None:
        if type(playing) is not bool:
            raise ValueError("Specifica se avviare o mettere in pausa la riproduzione.")
        with self._condition:
            self._check_open()
            if not playing:
                self._pause()
                return
            if self._deadline is not None:
                return
            if self._index == len(self._epochs) - 1:
                self._apply(0)
            elif self.can_advance and (
                self._scenario.network is None or self._playback_error is not None
            ):
                self._apply(self._index)
            self._schedule_next()

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("Il server si sta arrestando.")

    def _apply(self, index: int) -> None:
        if self.can_advance:
            epoch = self._epochs[index]
            try:
                if self._scenario.network is None:
                    self._scenario.init(epoch)
                else:
                    self._scenario.update(epoch)
            except Exception:
                self._playback_error = NETWORK_UPDATE_ERROR
                raise
        self._playback_error = None
        self._index = index

    def _pause(self) -> None:
        self._deadline = None
        self._condition.notify_all()

    def _schedule_next(self) -> None:
        if self._index + 1 == len(self._epochs):
            self._pause()
            return
        delay = self._epochs[self._index + 1] - self._epochs[self._index]
        self._deadline = monotonic() + delay.total_seconds()
        self._condition.notify_all()

    def _run_playback(self) -> None:
        with self._condition:
            while not self._closed:
                if self._deadline is None:
                    self._condition.wait()
                    continue
                remaining = self._deadline - monotonic()
                if remaining > 0:
                    self._condition.wait(min(remaining, TIMEOUT_MAX))
                    continue
                try:
                    self._apply(self._index + 1)
                except Exception as error:
                    print(f"Riproduzione LEOnida interrotta: {error}", file=sys.stderr)
                    self._pause()
                    continue
                self._schedule_next()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._pause()
        self._worker.join()
        self._scenario.close()


def _api_error(message: str) -> bytes:
    return json.dumps({"error": message}).encode("utf-8")


class PageHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, web_scenario: WebScenario, **kwargs):
        self._web_scenario = web_scenario
        super().__init__(*args, **kwargs)

    def send_head(self):
        path = urlsplit(self.path).path
        if path == "/api/satellites":
            snapshot = self._web_scenario.snapshot
            self._send_json_headers(HTTPStatus.OK, snapshot)
            return BytesIO(snapshot)
        if path not in PUBLIC_PATHS:
            self.send_error(404)
            return None
        return super().send_head()

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path not in {"/api/configure", "/api/seek", "/api/playback"}:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        status, body = self._timeline_response(path)
        self._send_json_headers(status, body)
        self.wfile.write(body)

    def _timeline_response(self, path: str) -> tuple[HTTPStatus, bytes]:
        if self.headers.get_content_type() != "application/json":
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, _api_error("Invia una richiesta JSON.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024:
                raise ValueError
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise ValueError
        except ValueError:
            return HTTPStatus.BAD_REQUEST, _api_error("Specifica i parametri della timeline in JSON.")

        try:
            if path == "/api/configure":
                start, end = request.get("start_utc"), request.get("end_utc")
                if not isinstance(start, str) or not isinstance(end, str):
                    raise ValueError("Specifica l'inizio e la fine della simulazione in UTC.")
                self._web_scenario.configure(start, end, request.get("step_ms"))
            elif path == "/api/seek":
                self._web_scenario.seek(request.get("index"))
            else:
                self._web_scenario.playback(request.get("playing"))
            return HTTPStatus.OK, self._web_scenario.snapshot
        except ValueError as error:
            return HTTPStatus.BAD_REQUEST, _api_error(str(error))
        except Exception as error:
            self.log_error("Aggiornamento ComNetsEmu fallito: %s", error)
            return HTTPStatus.INTERNAL_SERVER_ERROR, _api_error(NETWORK_UPDATE_ERROR)

    def _send_json_headers(self, status: HTTPStatus, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="Porta HTTP (predefinita 8000).")
    parser.add_argument("--ryu-port", type=int, help="Porta OpenFlow di Ryu nella VM.")
    args = parser.parse_args()

    if not __package__:
        sys.path.insert(0, str(WEB_DIRECTORY.parents[1]))
    from main import INITIAL_EPOCH, LINK_RULES, TEST_CATALOG
    from src.classes.scenario import Scenario

    scenario = Scenario(TEST_CATALOG, LINK_RULES, ryu_port=args.ryu_port)
    web_scenario = WebScenario(scenario, INITIAL_EPOCH)
    handler = partial(PageHandler, directory=str(WEB_DIRECTORY), web_scenario=web_scenario)
    try:
        with ThreadingHTTPServer(("0.0.0.0", args.port), handler) as server:
            print(f"Pagina di prova in ascolto sulla porta {server.server_port}.", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        web_scenario.close()


if __name__ == "__main__":
    main()
=======
"""Serve il globo con satelliti, collegamenti e orbite nella VM ComNetsEmu."""

from __future__ import annotations

import json
import sys
from argparse import ArgumentParser
from datetime import datetime, timedelta
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from os import getuid
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from src.classes.constellation import Constellation
    from src.classes.satellite import Satellite
    from src.classes.scenario import Scenario


WEB_DIRECTORY = Path(__file__).resolve().parent
PUBLIC_PATHS = {"/", "/index.html", "/style.css", "/script.js"}


def _orbit_paths(satellites: Iterable[Satellite], utc: datetime) -> list[list[list[float]]]:
    from src.classes.satellite import _timescale

    reference = _timescale().from_datetime(utc)
    represented = set()
    paths = []
    for satellite in satellites:
        # La fase distingue le posizioni lungo la stessa orbita nominale.
        elements = (
            satellite.EPOCH, satellite.MEAN_MOTION, satellite.ECCENTRICITY,
            satellite.INCLINATION, satellite.RA_OF_ASC_NODE, satellite.ARG_OF_PERICENTER,
            satellite.BSTAR, satellite.MEAN_MOTION_DOT, satellite.MEAN_MOTION_DDOT,
            satellite.EPHEMERIS_TYPE,
        )
        if elements in represented:
            continue
        try:
            path_km = satellite.sample_orbit(reference)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            continue
        paths.append((path_km * 1000).tolist())
        represented.add(elements)
    return paths


def _epoch_text(epoch: datetime) -> str:
    return epoch.isoformat().replace("+00:00", "Z")


def _satellite_snapshot(
    constellation: Constellation,
    utc: datetime,
    positions_km: Mapping[int, Sequence[float]],
    links: Iterable[tuple[int, int]],
    can_advance: bool,
) -> bytes:
    satellites = [
        {
            "norad_id": norad_id,
            "name": satellite.OBJECT_NAME,
            "position_ecef_m": [float(axis) * 1000 for axis in positions_km[norad_id]],
        }
        for norad_id, satellite in constellation.satellites.items()
    ]
    return json.dumps(
        {
            "epoch_utc": _epoch_text(utc),
            "satellites": satellites,
            "links": list(links),
            "orbits": _orbit_paths(constellation.satellites.values(), utc),
            "can_advance": can_advance,
        },
        allow_nan=False,
    ).encode("utf-8")


class WebScenario:
    def __init__(self, scenario: Scenario, initial_epoch: str):
        from src.classes.ISP_manager import select_links
        from src.classes.scenario import _load_constellation, _sample_positions

        self._scenario = scenario
        self._lock = Lock()
        self._closed = False
        self.can_advance = getuid() == 0
        constellation = _load_constellation(scenario.satellites_file)
        self._epoch, positions = _sample_positions(constellation, initial_epoch)
        links = select_links(positions, scenario.rules)
        self.snapshot = _satellite_snapshot(
            constellation, self._epoch, positions, links, self.can_advance
        )

    def advance(self, expected_epoch: str) -> tuple[HTTPStatus, bytes]:
        with self._lock:
            if self._closed:
                return HTTPStatus.SERVICE_UNAVAILABLE, _api_error("Il server si sta arrestando.")
            if not self.can_advance:
                return HTTPStatus.FORBIDDEN, _api_error("Avvia il server con sudo per aggiornare la rete.")
            if expected_epoch != _epoch_text(self._epoch):
                return HTTPStatus.CONFLICT, self.snapshot

            next_epoch = self._epoch + timedelta(hours=12)
            if self._scenario.network is None:
                self._scenario.init(self._epoch)
            links = self._scenario.update(next_epoch)
            constellation = self._scenario.constellation
            assert constellation is not None
            self.snapshot = _satellite_snapshot(
                constellation, next_epoch, self._scenario.positions_km, links, self.can_advance
            )
            self._epoch = next_epoch
            return HTTPStatus.OK, self.snapshot

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._scenario.close()


def _api_error(message: str) -> bytes:
    return json.dumps({"error": message}).encode("utf-8")


class PageHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, web_scenario: WebScenario, **kwargs):
        self._web_scenario = web_scenario
        super().__init__(*args, **kwargs)

    def send_head(self):
        path = urlsplit(self.path).path
        if path == "/api/satellites":
            snapshot = self._web_scenario.snapshot
            self._send_json_headers(HTTPStatus.OK, snapshot)
            return BytesIO(snapshot)
        if path not in PUBLIC_PATHS:
            self.send_error(404)
            return None
        return super().send_head()

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/api/advance":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        status, body = self._advance_response()
        self._send_json_headers(status, body)
        self.wfile.write(body)

    def _advance_response(self) -> tuple[HTTPStatus, bytes]:
        if self.headers.get_content_type() != "application/json":
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, _api_error("Invia una richiesta JSON.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024:
                raise ValueError
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict) or not isinstance(request.get("epoch_utc"), str):
                raise ValueError
        except ValueError:
            return HTTPStatus.BAD_REQUEST, _api_error("Specifica l'istante corrente dello scenario.")

        try:
            return self._web_scenario.advance(request["epoch_utc"])
        except Exception as error:
            self.log_error("Aggiornamento ComNetsEmu fallito: %s", error)
            return HTTPStatus.INTERNAL_SERVER_ERROR, _api_error(
                "Aggiornamento della rete fallito. Consulta i log del server."
            )

    def _send_json_headers(self, status: HTTPStatus, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="Porta HTTP (predefinita 8000).")
    port = parser.parse_args().port

    if not __package__:
        sys.path.insert(0, str(WEB_DIRECTORY.parents[1]))
    from main import INITIAL_EPOCH, LINK_RULES, TEST_CATALOG
    from src.classes.scenario import Scenario

    web_scenario = WebScenario(Scenario(TEST_CATALOG, LINK_RULES), INITIAL_EPOCH)
    handler = partial(PageHandler, directory=str(WEB_DIRECTORY), web_scenario=web_scenario)
    try:
        with ThreadingHTTPServer(("0.0.0.0", port), handler) as server:
            print(f"Pagina di prova in ascolto sulla porta {server.server_port}.", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        web_scenario.close()


if __name__ == "__main__":
    main()
>>>>>>> calcolo_GW
