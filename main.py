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
