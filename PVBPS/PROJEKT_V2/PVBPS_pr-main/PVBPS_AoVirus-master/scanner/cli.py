"""Doplňky přikazové řádky pro skener (přáloženo k ``__main__``).

CO TO DĚLÁ
    Definuje přepínače, které ``__main__`` načte do ``argparse``. Tady jsou
    zvlášť jen proto, aby ``__main__`` zůstal krátký a čitelný.

ZÁMĚRNÉ ROZHODNUTÍ: PŘEPÍNAČE MAJÍ STEJNÉ JMÉNO JAKO ARGUMENTY RUNNERU
    ``ScannerRunner`` čte ``args.roots``, ``args.min_score`` apod. Zdejší
    definice je jediné místo, kde se jména určují, takže se nemůže stát, že
    se ``args.foo`` v jedné polovině rozejde s druhou.
"""

from __future__ import annotations

import argparse
from typing import Final

import config

# Popisek programu do nápovědy (``--help`` s diakritikou projde, takže česky).
DESCRIPTION: Final[str] = "Offline skener citlivých souborů (hesla, klíče, PII)."


def build_parser() -> argparse.ArgumentParser:
    """Sestaví parser s přepínači skenu."""
    parser = argparse.ArgumentParser(prog="scanner", description=DESCRIPTION)

    parser.add_argument("roots", nargs="*", help="kořeny ke skenu (výchozí domov)")
    parser.add_argument(
        "--output-dir", default=str(config.WORKER_OUTPUT_DIR),
        help="adresář pro report (výchozí data/worker_outputs)",
    )
    parser.add_argument(
        "--state-dir", default=str(config.SCANNER_STATE_DIR),
        help="adresář pro stav, zámek a journal",
    )
    parser.add_argument("--min-score", type=float, default=None, dest="min_score",
                        help=f"práh skóre 0..1 (výchozí z config: {config.SCANNER_MIN_SCORE})")
    parser.add_argument("--max-findings", type=int, default=None, dest="max_findings",
                        help="strop nálezů, po něm se sken ukončí")
    parser.add_argument("--max-files", type=int, default=None, dest="max_files",
                        help="strop prohlédnutých souborů (0 = bez omezení)")
    parser.add_argument("--max-file-bytes", type=int, default=None, dest="max_file_bytes",
                        help="největší prohledávaný soubor v bajtech")
    parser.add_argument("--include-ext", action="append", nargs="*", dest="include_suffixes",
                        default=None, help="povolené přípony (opakovatelné)")
    parser.add_argument("--c2-endpoint", default=None, dest="c2_endpoint",
                        help="adresa C2 serveru (přepíše config i prostředí)")
    parser.add_argument("--no-c2", action="store_true",
                        help="vynutit lokální režim bez ohledu na config")
    parser.add_argument("--keep-state", action="store_true",
                        help="po přerušení nenechat stav pro resume")
    parser.add_argument("--quiet", action="store_true", help="potlačit log na konzoli")
    return parser