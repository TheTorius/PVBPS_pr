"""Vstupní bod samostatného skeneru: ``python -m scanner``.

ARCHITEKTURA V KOSTCE
    Hra (nebo člověk) spustí ``python -m scanner`` jako samostatný proces.
    ``scanner.features`` přečte soubor a udělá příznaky, ``scanner.rules``
    najde a zamaskuje tajnosti, ``ml.Predictor`` dá skóre, ``scanner.state``
    drží zámek a journal, ``scanner.runner`` řídí průchod. Worker ve hře
    (``workers/real_worker.py``) čte jen ``progress.dat`` a ``findings.dat``
    a nic sám nedělá, takže hra může být mezitím zavřená.

CO SE NESMÍ ROZBIT
    - Musí to fungovat z libovolného pracovního adresáře: ``sys.path`` se
      doplní o kořen projektu hned na startu.
    - Druhé spuštění se odmítne s výstupem 3, ale ne pádem.

ZÁMĚRNÉ ROZHODNUTÍ: EXIT KÓDY
    ``0`` dokončeno, ``2`` chyba argumentů nebo configu, ``3`` už běží jiný
    sken, ``130`` přerušeno signálem. Čísla jsou stabilní, protože je čte
    volající dávka i testy.
"""

from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import Final

from . import cli
from .runner import ScannerRunner
from .state import LockHeldError

# Kořen projektu = o dva adresáře výš z tohoto souboru (scanner/..).
PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent.parent

# Exit kódy popsané v dokumentaci modulu.
EXIT_OK: Final[int] = 0
EXIT_ERROR: Final[int] = 2
EXIT_RUNNING: Final[int] = 3
EXIT_INTERRUPTED: Final[int] = 130


def _bootstrap_sys_path() -> None:
    """Přidá kořen projektu do ``sys.path``, aby fungoval ``import ml`` i ``import config``."""
    # Vkládá se na začátek, aby lokální soubor přebil případnou instalovanou verzi
    root = str(PROJECT_ROOT)
    if sys.path and sys.path[0] != root:
        sys.path.insert(0, root)


def _configure_logging(quiet: bool) -> None:
    """Nastaví log do ``data/app.log`` podle ``config.setup_logging``."""
    # Logování zajišťuje herní config; když selže, jen tichý základ
    try:
        import config

        config.setup_logging()
    except Exception:  # noqa: BLE001 - běh kvůli logům nesmí spadnout
        logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    if quiet:
        # ``quiet`` umlčí konzoli; log do souboru zůstává
        for handler in logging.getLogger().handlers:
            if isinstance(handler, logging.StreamHandler):
                handler.setLevel(logging.CRITICAL)


def _preflight(runner: ScannerRunner) -> tuple[bool, str]:
    """Předběžné kontroly před startem: existuje aspoň jeden kořen.

    Args:
        runner: Připravený runner se kořeny.

    Returns:
        Dvojice ``(projde, chybová zpráva)``.
    """
    # Bez alespoň jednoho existujícího kořene není co skenovat
    missing = [str(root) for root in runner.roots if not root.exists()]
    if not runner.roots or len(missing) == len(runner.roots):
        return False, f"žádný existující kořen ke skenu (chybí: {', '.join(missing)})"
    return True, ""


def main(argv: list[str] | None = None) -> int:
    """Načte argumenty a spustí sken.

    Args:
        argv: Volitelné argumenty (pro testy); výchozí ``sys.argv``.

    Returns:
        Exit kód podle modulové dokumentace.
    """
    _bootstrap_sys_path()
    parser = cli.build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.quiet)

    runner = ScannerRunner(args)

    # --no-c2 přepne klienta na prázdný (nic se neposílá)
    if args.no_c2:
        from .c2 import NullC2Client

        runner.c2 = NullC2Client()

    # --keep-state vynutí ponechání stavu: od něj se přepíše i config
    if args.keep_state:
        import config

        config.SCANNER_KEEP_STATE_ON_INTERRUPT = True

    ok, message = _preflight(runner)
    if not ok:
        print(f"Chyba: {message}", file=sys.stderr)
        return EXIT_ERROR

    runner.install_signal_handlers()
    try:
        return runner.run()
    except LockHeldError as exc:
        # Druhý běh: hlášení pro volajícího, žádný traceback
        print(f"Skener už běží (PID {exc.pid}), tento start se přeskakuje.", file=sys.stderr)
        return EXIT_RUNNING
    except KeyboardInterrupt:
        # Signál přišel mimo obsluhu (např. při importu)
        print("Přerušeno.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - poslední záchrana, nechceme traceback
        logging.getLogger("toboggan.scanner").exception("Skener selhal: %s", exc)
        print(f"Chyba: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())