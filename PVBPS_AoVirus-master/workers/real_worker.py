"""Worker, který drží samostatný proces skeneru a překládá jeho postup do herní smyčky.

PROČ WORKER NESKENUJE SÁM
    ``BaseWorker`` běží jako daemon vlákno uvnitř hry, takže by umřel spolu s ní.
    Skener má přežít zavření hry, a proto běží jako samostatný proces (``python -m scanner``).
    Tento worker ho jen spouští, hlídá a čte mu výstupní soubor.

CO WORKER DĚLÁ V ``step()``
    - nic neblokuje: přečte jen nové řádky z ``data/scanner/progress.dat`` a z fronty
      hotových nalezení; když nic nové není, vrátí ``None``.
    - nová nalezení sdruží za celou periodu do jednoho ``WorkerResult``, aby se
      fronta nezaplnila tisíci drobných zpráv.
    - ohlásí i fázi, souhrn a chybu, aby HUD (``worker: běží / nečinný``) věděl, co se děje.

CO WORKER DĚLÁ MIMO SMYČKU
    - ``on_start`` odmítne druhé spuštění, když už skener běží (kontrola přes PID
      v ``data/scanner/run.lock``), proto se dvě iterace nikdy nepřekrývají.
    - ``on_stop`` nechá skener dokončit nebo ho slušně vypne.

SOUBORY, KTERÉ ČTE
    ``data/scanner/progress.dat`` — JSONL, poslední zapsané ID, stav a souhrn.
    ``data/scanner/findings.dat`` — JSONL, hotová nalezení k odeslání.
    Pozice čtení se pamatuje v ``data/real_worker_offsets.json``.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import queue
import subprocess  # noqa: F401  (kvůli typům v docstringu)
import sys
from typing import Any

import config
from ml.predictor import Predictor
from workers.base_worker import BaseWorker, WorkerResult

logger = logging.getLogger("toboggan.workers.real")

# Název workeru v registru i v HUD.
WORKER_NAME = "real"

_already_started: bool = False