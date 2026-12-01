"""
Server web per la visualizzazione 3D dei gateway LEO.
All'avvio richiama direttamente src.classes.calcolo_gateway (come scenario.py)
per calcolare il numero minimo di gateway per la copertura globale.
"""

from __future__ import annotations

import json
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

# Aggiunge la root del progetto al path per importare src.classes.calcolo_gateway
WEB_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = WEB_DIR.parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.classes.calcolo_gateway import (  # noqa: E402
    DEFAULT_ALTITUDE_KM,
    DEFAULT_MIN_ELEV_DEG,
    R_EARTH,
    calcola_geometria_link,
    calcola_percentuale_copertura,
    generate_global_gateways,
)

HOST = "0.0.0.0"
PORT = 8084  # Porta inoltrata dal Vagrantfile

# Cache del calcolo eseguito all'avvio
STARTUP_PAYLOAD: dict[str, object] = {}


def build_payload(
    altitude_km: float = DEFAULT_ALTITUDE_KM,
    min_elev_deg: float = DEFAULT_MIN_ELEV_DEG,
    num_gateways: int | None = None,
    optimize: bool = True,
    verbose: bool = False,
) -> dict[str, object]:
    """Richiama calcolo_gateway.py e costruisce il JSON per il globo 3D."""
    geom = calcola_geometria_link(R_EARTH, altitude_km, min_elev_deg)
    gws = generate_global_gateways(
        altitude_km=altitude_km,
        min_elev_deg=min_elev_deg,
        num_gateways=num_gateways,
        optimize=optimize,
        verbose=verbose,
    )

    gw_xyz = np.array([g["pos_km"] / R_EARTH for g in gws], dtype=float)
    copertura_pct = calcola_percentuale_copertura(gw_xyz, geom["lam_rad"])

    return {
        "metrics": {
            "num_gateways": len(gws),
            "altitude_km": altitude_km,
            "min_elev_deg": min_elev_deg,
            "lam_deg": round(geom["lam_deg"], 2),
            "raggio_copertura_km": round(geom["raggio_copertura_km"], 1),
            "distanza_obliqua_km": round(geom["distanza_obliqua_km"], 1),
            "frazione_terra_pct": round(geom["frazione_terra"] * 100.0, 2),
            "copertura_reale_pct": round(copertura_pct, 2),
        },
        "gateways": [
            {
                "id": g["id"],
                "lat": g["lat"],
                "lon": g["lon"],
                "pos_km": [round(float(v), 2) for v in g["pos_km"]],
            }
            for g in gws
        ],
    }


class GatewayWebHandler(SimpleHTTPRequestHandler):
    """Serve i file statici di src/web2 e l'API JSON /api/gateways."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/gateways":
            self._handle_gateways_api(parsed.query)
            return
        super().do_GET()

    def _handle_gateways_api(self, query_string: str) -> None:
        # Senza parametri restituisce direttamente il calcolo fatto all'avvio
        if not query_string:
            self._send_json(200, STARTUP_PAYLOAD)
            return

        params = parse_qs(query_string)
        try:
            altitude_km = float(params.get("alt", [DEFAULT_ALTITUDE_KM])[0])
            min_elev_deg = float(params.get("elev", [DEFAULT_MIN_ELEV_DEG])[0])
            optimize = params.get("opt", ["true"])[0].lower() == "true"

            raw_n = params.get("n", [""])[0].strip()
            num_gw = int(raw_n) if raw_n else None

            altitude_km = max(200.0, min(altitude_km, 36000.0))
            min_elev_deg = max(0.0, min(min_elev_deg, 80.0))
            if num_gw is not None:
                num_gw = max(4, min(num_gw, 300))

            payload = build_payload(
                altitude_km=altitude_km,
                min_elev_deg=min_elev_deg,
                num_gateways=num_gw,
                optimize=optimize,
                verbose=False,
            )
            self._send_json(200, payload)
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})

    def _send_json(self, status_code: int, data: dict[str, object]) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    global STARTUP_PAYLOAD
    print("Avvio calcolo gateway minimi da calcolo_gateway.py...")
    STARTUP_PAYLOAD = build_payload(verbose=True)

    server = ThreadingHTTPServer((HOST, PORT), GatewayWebHandler)
    print(f"\nGlobo 3D attivo su http://localhost:{PORT} (CTRL+C per fermare)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer fermato.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()