"""
Generazione e posizionamento dei gateway terrestri per il 100% di copertura globale.
Calcola automaticamente il numero minimo di gateway necessario secondo la geometria
del modello LEO (R = 6371 km, quota h = 1200 km, elevazione minima = 15°).
"""

from __future__ import annotations

import math
import numpy as np

# Parametri fisici di riferimento del modello
R_EARTH = 6371.0          # Raggio medio terrestre in km
DEFAULT_ALTITUDE_KM = 1200.0
DEFAULT_MIN_ELEV_DEG = 15.0


def calcola_geometria_link(
    r_earth: float = R_EARTH,
    h: float = DEFAULT_ALTITUDE_KM,
    elev_deg: float = DEFAULT_MIN_ELEV_DEG,
) -> dict[str, float]:
    """
    Calcola la geometria del collegamento gateway-satellite:
    - sin(eta) = (R / (R + h)) * cos(elev)
    - lambda = 90° - elev - eta
    - raggio di copertura a terra = R * lambda
    - distanza obliqua = R * sin(lambda) / sin(eta)
    - frazione di Terra coperta = (1 - cos(lambda)) / 2
    """
    elev_rad = math.radians(elev_deg)
    sin_eta = (r_earth / (r_earth + h)) * math.cos(elev_rad)
    eta_rad = math.asin(sin_eta)
    lam_rad = (math.pi / 2.0) - elev_rad - eta_rad

    raggio_copertura_km = r_earth * lam_rad
    distanza_obliqua_km = r_earth * math.sin(lam_rad) / math.sin(eta_rad)
    frazione_terra = (1.0 - math.cos(lam_rad)) / 2.0

    return {
        "eta_rad": eta_rad,
        "lam_rad": lam_rad,
        "lam_deg": math.degrees(lam_rad),
        "raggio_copertura_km": raggio_copertura_km,
        "distanza_obliqua_km": distanza_obliqua_km,
        "frazione_terra": frazione_terra,
    }


def genera_punti_fibonacci(n_points: int) -> np.ndarray:
    """Genera n_points distribuiti uniformemente sulla sfera unitaria (Golden Spiral)."""
    indices = np.arange(0, n_points, dtype=float) + 0.5
    phi = np.arccos(1.0 - 2.0 * indices / n_points)
    theta = math.pi * (1.0 + 5.0**0.5) * indices

    x = np.sin(phi) * np.cos(theta)
    y = np.sin(phi) * np.sin(theta)
    z = np.cos(phi)
    return np.column_stack((x, y, z))


def ottimizza_posizioni_sfera(
    pts_init: np.ndarray,
    iterations: int = 150,
    step_size: float = 0.05,
) -> np.ndarray:
    """
    Ottimizza le posizioni sulla sfera unitaria tramite rilassamento a repulsione
    (problema di Thomson) per minimizzare i buchi tra calotte adiacenti.
    """
    pts = pts_init.copy()
    n = len(pts)

    for it in range(iterations):
        diff = pts[:, None, :] - pts[None, :, :]
        dist_sq = np.sum(diff**2, axis=-1)
        np.fill_diagonal(dist_sq, np.inf)

        forces = np.sum(diff / (dist_sq[..., None] ** 1.5), axis=1)
        current_step = step_size * (1.0 - 0.8 * (it / iterations)) / n

        pts = pts + current_step * forces
        pts /= np.linalg.norm(pts, axis=1, keepdims=True)

    return pts


def calcola_percentuale_copertura(
    gw_xyz: np.ndarray,
    lam_rad: float,
    test_xyz: np.ndarray | None = None,
    n_test_points: int = 10000,
) -> float:
    """Restituisce la percentuale (0-100) di superficie terrestre coperta dai gateway."""
    if test_xyz is None:
        test_xyz = genera_punti_fibonacci(n_test_points)

    cos_lam = math.cos(lam_rad)
    dot_products = np.clip(test_xyz @ gw_xyz.T, -1.0, 1.0)
    max_cos = np.max(dot_products, axis=1)
    coperti = np.sum(max_cos >= cos_lam)
    return float(100.0 * coperti / len(test_xyz))


def _posiziona_gateway(n_gw: int, optimize: bool) -> np.ndarray:
    """Genera n_gw posizioni sulla sfera unitaria (con eventuale ottimizzazione)."""
    pts = genera_punti_fibonacci(n_gw)
    if optimize:
        pts = ottimizza_posizioni_sfera(pts)
    return pts


def trova_minimo_gateway(
    lam_rad: float,
    frazione_terra: float,
    n_test_points: int = 10000,
    optimize: bool = True,
) -> tuple[int, np.ndarray]:
    """
    Trova il numero minimo di gateway necessario per raggiungere il 100% di copertura
    su una griglia di n_test_points tramite ricerca binaria.
    """
    test_xyz = genera_punti_fibonacci(n_test_points)
    cos_lam = math.cos(lam_rad)

    def copre_tutto(pts: np.ndarray) -> bool:
        dot = np.clip(test_xyz @ pts.T, -1.0, 1.0)
        return bool(np.all(np.max(dot, axis=1) >= cos_lam))

    # Limite inferiore teorico: rapporto tra area della sfera e area di una calotta
    low = max(4, math.ceil(1.0 / frazione_terra))
    high = low

    # Espande il limite superiore finché non trova una configurazione al 100%
    best_pts = _posiziona_gateway(high, optimize)
    while not copre_tutto(best_pts):
        low = high + 1
        high = int(high * 1.35) + 1
        best_pts = _posiziona_gateway(high, optimize)

    best_n = high

    # Ricerca binaria tra low e high per trovare il minimo esatto
    while low <= high:
        mid = (low + high) // 2
        pts_mid = _posiziona_gateway(mid, optimize)
        if copre_tutto(pts_mid):
            best_n = mid
            best_pts = pts_mid
            high = mid - 1
        else:
            low = mid + 1

    return best_n, best_pts


def generate_global_gateways(
    altitude_km: float = DEFAULT_ALTITUDE_KM,
    min_elev_deg: float = DEFAULT_MIN_ELEV_DEG,
    num_gateways: int | None = None,
    n_test_points: int = 10000,
    optimize: bool = True,
    verbose: bool = False,
) -> list[dict[str, object]]:
    """
    Calcola a runtime le posizioni dei gateway.
    - Se num_gateways è None (default), trova automaticamente il numero minimo per il 100%.
    - Restituisce una lista compatibile con scenario.py:
      {'id': 'gw1', 'lat': ..., 'lon': ..., 'pos_km': np.array([x, y, z])}
    """
    geom = calcola_geometria_link(R_EARTH, altitude_km, min_elev_deg)
    lam_rad = geom["lam_rad"]

    if num_gateways is None:
        n_gw, gw_xyz = trova_minimo_gateway(
            lam_rad=lam_rad,
            frazione_terra=geom["frazione_terra"],
            n_test_points=n_test_points,
            optimize=optimize,
        )
    else:
        n_gw = num_gateways
        gw_xyz = _posiziona_gateway(n_gw, optimize)

    if verbose:
        copertura_pct = calcola_percentuale_copertura(gw_xyz, lam_rad, n_test_points=n_test_points)
        print(f"Gateway minimi calcolati: {n_gw}")
        print(f"Angolo centrale lambda:   {geom['lam_deg']:.2f}°")
        print(f"Raggio copertura suolo:   {geom['raggio_copertura_km']:.1f} km")
        print(f"Distanza obliqua:         {geom['distanza_obliqua_km']:.1f} km")
        print(f"Frazione Terra per GW:    {geom['frazione_terra'] * 100:.2f}%")
        print(f"Copertura globale reale:  {copertura_pct:.2f}% (su {n_test_points} punti)")

    gateways: list[dict[str, object]] = []
    for idx, pos in enumerate(gw_xyz, start=1):
        x, y, z = pos
        lat = round(math.degrees(math.asin(max(-1.0, min(1.0, z)))), 4)
        lon = round(math.degrees(math.atan2(y, x)), 4)

        gateways.append({
            "id": f"gw{idx}",
            "lat": lat,
            "lon": lon,
            "pos_km": np.array([x * R_EARTH, y * R_EARTH, z * R_EARTH], dtype=float),
        })

    return gateways