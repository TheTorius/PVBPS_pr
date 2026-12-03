"""Hlavní smyčka skenu: průchod stromem, dávka, skórování, uložení, C2.

CO TO DĚLÁ
    Projde zadané kořeny, přeskočí nedotknutelné části systému, každý kandidát
    prožene extraktorem a pravidly, skóruje přes ``ml.Predictor`` a nález
    zapíše do findings i do progressu. Vše, co je hotové, se zaeviduje do
    journalu, takže po pádu jde navázat.

CO SE NESMÍ ROZBIT
    - ``run()`` nesmí vyhodit kvůli jednomu souboru ani kvůli jednomu
      podadresáři: výjimky se chytají po jednom adresáři.
    - Signály (``SIGINT``, ``SIGTERM``, ``SIGBREAK``) nastaví vlajku, smyčka
      doběhne na bezpečné hranici dávky a ukončí se kontrolovaně.
    - Při přerušení se podle ``config.SCANNER_KEEP_STATE_ON_INTERRUPT`` buď
      úplně uklidí, nebo stav nechá pro resume.

ZÁMĚRNÉ ROZHODNUTÍ: PROGRESS SE PÍŠE JEN PO DÁVCE
    Zápis po každém souboru na Windows zdarma není. Progress jde na disk
    jednou za ``PROGRESS_EVERY_SEC`` a na konci dávky, což bohatě stačí pro
    HUD s periodou 1,5 s.

ZÁMĚRNÉ ROZHODNUTÍ: REPORT AŽ NA KONCI
    Report se sestaví jednou po dokončení skenu a uloží se do
    ``data/worker_outputs/``. Odesílání po dávkách by znamenalo desítky
    neúspěšných požadavků na offline stroji.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import signal
import time
from typing import Any, Final

import config
from ml.predictor import Predictor

from . import rules
from .c2 import C2Client
from .features import Extractor
from .state import Store, atomic_write_text

logger = logging.getLogger("toboggan.scanner.runner")

# Jak často (s) se smí přepsat progress při běhu.
PROGRESS_EVERY_SEC: Final[float] = 1.0

# Jak dlouhá dávka (s) než se zapíše progress a zkusí C2.
BATCH_MAX_SEC: Final[float] = 1.5

# Názvy, které se ve stromu nikdy neprocházejí (systémové a obrovské složky).
DEFAULT_SKIP_DIRS: Final[frozenset[str]] = frozenset((
    "$recycle.bin", "system volume information", "$windows.~bt", "windows.old",
    "node_modules", ".venv", "venv", "site-packages", ".git", ".gradle", ".nuget",
    "__pycache__", "cache", "cache2", "temp", "tmp", "onedrivetemp",
    "packages", "winsxs", "assembly", "microsoft.net", "driverstore",
))

# Soubory, které nikdy nemají smysl (zámky, hibernace, swap).
DEFAULT_SKIP_FILES: Final[frozenset[str]] = frozenset((
    "ntuser.dat", "ntuser.dat.log1", "thumbcache_96.db", "pagefile.sys",
    "hiberfil.sys", "swapfile.sys", ".ds_store",
))

# Konfigurace, která se čte z prostředí pro C2 (aby nebylo nutné editovat config).
ENV_C2_ENDPOINT: Final[str] = "SCANNER_C2_ENDPOINT"

# Skryté adresáře, které přesto mají smysl (domovy nástrojů s klíči a configy).
HIDDEN_KEEP: Final[frozenset[str]] = frozenset((
    ".ssh", ".aws", ".gnupg", ".config", ".docker", ".kube",
))


def _now_iso() -> str:
    """Aktuální UTC čas v ISO 8601 (vteřiny)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ScannerRunner:
    """Vykonavatel jednoho skenu. Drží stav a zajišťuje úklid."""

    def __init__(self, args: Any, predictor: Predictor | None = None) -> None:
        # Argumenty z ``__main__``; kořeny z CLI nebo z configu
        self.roots: list[Path] = [Path(p).expanduser() for p in (args.roots or [])] or [
            Path(p).expanduser() for p in config.SCANNER_ROOT_DIRS
        ]
        # Report jde do výstupního adresáře vedle ostatních výstupů workeru
        self.output_dir = Path(args.output_dir or config.WORKER_OUTPUT_DIR)
        self.state_dir = Path(args.state_dir or config.SCANNER_STATE_DIR)

        # Prahy a limity s převzetím z CLI (aby šel sken ladit bez editace configu)
        self.min_score = float(args.min_score if args.min_score is not None else config.SCANNER_MIN_SCORE)
        self.max_findings = int(args.max_findings or config.SCANNER_MAX_FINDINGS)
        self.max_file_bytes = int(args.max_file_bytes or config.SCANNER_MAX_FILE_BYTES)
        self.max_files = int(args.max_files or 0)  # 0 = bez omezení (pro testy)

        # Prediktor je volitelný kvůli testům; bez něj se vytvoří výchozí
        self.predictor = predictor or Predictor()
        self.extractor = Extractor(
            self.predictor,
            include_suffixes=tuple(args.include_suffixes or config.SCANNER_INCLUDE_EXTS),
            max_bytes=self.max_file_bytes,
            sniff_bytes=config.SCANNER_BINARY_SNIFF_BYTES,
        )

        # C2: endpoint z CLI, z prostředí nebo z configu
        endpoint = args.c2_endpoint or os.environ.get(ENV_C2_ENDPOINT, "") or config.C2_ENDPOINT
        self.c2 = C2Client(
            endpoint,
            timeout=config.C2_TIMEOUT_SEC,
            user=os.environ.get("SCANNER_C2_USER", ""),
            password=os.environ.get("SCANNER_C2_PASS", ""),
        )

        # Úložiště stavu a počitadla běhu
        self.store = Store(self.state_dir)
        self.stats: dict[str, int] = {
            "seen": 0, "done": 0, "skipped": 0, "findings": 0, "bytes": 0,
        }
        self._stop = False
        self._last_progress = 0.0
        self._batch_start = 0.0
        self._resumed = False
        # Nálezy od posledního odeslání C2 (po dávce se vyprázdní)
        self._pending: list[dict[str, Any]] = []
        # všechny nálezy běhu pro trvalý report (C2 fronta je jenom poštovní
        # schránka, nemazí se z něj kvůli odeslání)
        self._all_findings: list[dict[str, Any]] = []
        self._batch_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        # Když je vyčerpán limit, běh se ukončí příznakem ``stopped_by_limit``
        self.stopped_by_limit = False

    # ------------------------------------------------------------------
    # Signály a stav
    # ------------------------------------------------------------------
    def install_signal_handlers(self) -> None:
        """Zavěsí obsluhy ukončovacích signálů na přerušení za hranicí dávky."""
        # Windows mají SIGBREAK (zavírání konzolového okna) navíc
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            number = getattr(signal, name, None)
            if number is not None:
                try:
                    signal.signal(number, self._on_signal)
                except (ValueError, OSError):
                    # V cizím vlákně nejde instalovat; zůstane výchozí chování
                    logger.debug("Signál %s nelze instalovat.", name)

    def _on_signal(self, signum: int, frame: Any) -> None:
        """Obsluha signálu: nastaví vlajku a nechá smyčku doběhnout."""
        # V obsluze jen přepínač, těžká práce patří do hlavní smyčky
        logger.info("Přijat signál %s, ukončuji na hranici dávky.", signum)
        self._stop = True

    def _progress_state(self, phase: str, **extra: Any) -> dict[str, Any]:
        """Sestaví stav pro ``progress.dat``."""
        state: dict[str, Any] = {
            "phase": phase,
            "run_id": self._batch_id,
            "pid": os.getpid(),
            "updated": _now_iso(),
            "roots": [str(root) for root in self.roots],
            "stats": dict(self.stats),
            "c2": {"enabled": self.c2.enabled},
        }
        state.update(extra)
        return state

    def _write_progress(self, phase: str, **extra: Any) -> None:
        """Zapíše progress s ochranou proti příliš častému zápisu."""
        now = time.monotonic()
        # Mimo dávku se ptáno méně často; vynucený zápis má ``force`` v extra
        if now - self._last_progress < PROGRESS_EVERY_SEC and not extra.pop("force", False):
            return
        self._last_progress = now
        self.store.write_progress(self._progress_state(phase, **extra))

    # ------------------------------------------------------------------
    # Hlavní běh
    # ------------------------------------------------------------------
    def run(self) -> int:
        """Projde kořeny a vrátí návratový kód (0 hotovo, 130 přerušeno)."""
        self._resumed = self.store.prepare()
        self._write_progress("running", force=True)

        try:
            for root in self.roots:
                if self._stop:
                    break
                self._walk(root)
        finally:
            # C2 na konci běhu s tím, co zbylo; selhání serveru nesmí shodit úklid
            phase = "interrupted" if self._stop else "completed"
            self._flush_pending_report()
            report = self._write_report(phase)
            self._write_progress(phase, force=True, report=str(report) if report else "")
            # Při přerušení se stav maže, ledaže si ho config chce nechat
            keep = bool(config.SCANNER_KEEP_STATE_ON_INTERRUPT and self._stop)
            self.store.close(keep_state=keep)

        logger.info(
            "Sken %s: prošlo %d, hotovo %d, nálezů %d.",
            "přerušen" if self._stop else "dokončen",
            self.stats["seen"], self.stats["done"], self.stats["findings"],
        )
        return 130 if self._stop else 0

    def _walk(self, root: Path) -> None:
        """Projde jeden kořen rekurzivně s přeskočením systémových částí."""
        stack: list[Path] = [root]
        while stack and not self._stop:
            current = stack.pop()
            self._batch_start = time.monotonic()

            # Iterace adresáře: práva a mizející soubory se polykají po jednom.
            # Podadresáře se nasbírají až během téže iterace do zvláštního seznamu.
            pending_dirs: list[Path] = []
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        if self._stop:
                            break
                        # Limit souborů se kontroluje před každým zpracováním
                        if self.max_files and self.stats["seen"] >= self.max_files:
                            self.stopped_by_limit = True
                            self._stop = True
                            break
                        try:
                            if self._is_wanted_dir(entry):
                                pending_dirs.append(Path(entry.path))
                                continue
                            self._visit(entry)
                        except OSError as exc:
                            self.stats["skipped"] += 1
                            logger.debug("Přeskakuji %s: %s", entry.path, exc)
                        # Hranice dávky: progress a C2, aby HUD nezamrzal
                        if time.monotonic() - self._batch_start >= BATCH_MAX_SEC:
                            self._end_batch()
            except OSError as exc:
                logger.debug("Adresář %s nelze číst: %s", current, exc)

            # Podadresáře jdou na zásobník v opačném pořadí, aby zachovaly pořadí
            for sub in reversed(pending_dirs):
                stack.append(sub)

    def _is_wanted_dir(self, entry: os.DirEntry[str]) -> bool:
        """Vrací ``True`` pro adresář, který nemá být přeskočen."""
        # Jen skutečné adresáře, symlinky ne (jinak se strom protahuje)
        if not entry.is_dir(follow_symlinks=False):
            return False
        name = entry.name.lower()
        # Systémové a obrovské složky se přeskakují
        if name in DEFAULT_SKIP_DIRS:
            return False
        # Skryté složky jen s povolenou výjimkou
        if entry.name.startswith(".") and name not in HIDDEN_KEEP:
            return False
        return True

    def _visit(self, entry: os.DirEntry[str]) -> None:
        """Zpracuje jeden záznam adresáře, pokud je soubor a kandidát."""
        # Adresáře sem padají jen nechtěné, ty zpracuje ``_is_wanted_dir``
        if not entry.is_file(follow_symlinks=False):
            return
        path = Path(entry.path)
        self.stats["seen"] += 1

        # Nedotknutelné soubory a nepřípustné přípony
        if path.name.lower() in DEFAULT_SKIP_FILES:
            self.stats["skipped"] += 1
            return
        ok, reason = self.extractor.is_candidate(path)
        if not ok:
            self.stats["skipped"] += 1
            return

        # Stat pro journal a kontrolu, zda soubor mezitím nemizí
        try:
            stat = entry.stat(follow_symlinks=False)
        except OSError:
            self.stats["skipped"] += 1
            return
        if self.store.journal.is_done(str(path), stat.st_mtime, stat.st_size):
            return  # už hotovo z předchozího běhu

        # Extrakce; ponadlimitní soubory a binárky se počítají jako skip
        result = self.extractor.extract(path)
        if not result.ok:
            self.stats["skipped"] += 1
            # Journal i u vynechaných: bez toho by se při každém resume zkoumaly znovu
            self.store.journal.add(str(path), stat.st_mtime, stat.st_size, 0.0)
            return

        # Pravidla nad malými písmeny
        lowered = result.text.lower()
        hits = rules.scan_text(
            lowered,
            emit_phone=config.SCANNER_EMIT_PHONE,
            emit_iban=config.SCANNER_EMIT_IBAN,
        )
        severity = rules.max_severity(hits)
        # Návěsti se promítnou i do vektoru, aby model o tajnostech věděl
        result.features["rule_severity"] = severity
        result.features["rule_hits"] = float(len(hits))
        score = self.predictor.predict(result.features)

        # Práh u souboru bez jediného nálezu je přísnější, aby samotný model
        # nacpal stovky falešných pozitiv z běžných logů
        threshold = self.min_score if hits else self.min_score + 0.15
        if score < threshold:
            self.stats["done"] += 1
            self.store.journal.add(str(path), stat.st_mtime, stat.st_size, score)
            return

        finding = {
            "run_id": self._batch_id,
            "path": str(path),
            "score": round(score, 4),
            "severity": round(severity, 3),
            "size": result.size,
            "mtime": datetime.fromtimestamp(result.modified, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "hits": [{"kind": hit.kind, "value": hit.masked} for hit in hits[:12]],
            "kinds": rules.summarize(hits),
        }
        self.store.findings.add(finding)
        self._pending.append(finding)
        self._all_findings.append(finding)
        self.stats["findings"] += 1
        self.stats["done"] += 1
        self.stats["bytes"] += result.size
        self.store.journal.add(str(path), stat.st_mtime, stat.st_size, score)

        # Dosud vyčerpaný limit: skončit i bez signálu
        if self.stats["findings"] >= self.max_findings:
            self.stopped_by_limit = True
            self._stop = True

    def _end_batch(self) -> None:
        """Ukončí dávku: zapíše progress a zkusí odeslat nahromaděná nalezení."""
        self._write_progress("running", force=True)
        self._flush_pending_report()
        self._batch_start = time.monotonic()

    # ------------------------------------------------------------------
    # C2 a report
    # ------------------------------------------------------------------
    def _flush_pending_report(self) -> None:
        """Odešle nalezení, která se nahromadila, a reaguje na příkaz."""
        if not self._pending:
            return
        batch = self._pending[:]
        self._pending.clear()
        if not self.c2.enabled:
            return

        result = self.c2.send_report(self._batch_id, batch)
        if not result.ok:
            # Odeslání selhalo: vrátit je zpět pro další pokus o dávku
            self._pending[:0] = batch
            self._write_progress("running", force=True, c2_error=result.error)
            return

        # Příkazy z odpovědi
        if result.cmd == "rescan":
            logger.info("C2: rescan, stav se maže.")
            self.store.cleanup()
            self.store.prepare()
        elif result.cmd == "update_threshold" and result.min_score is not None:
            logger.info("C2: nový práh %.3f.", result.min_score)
            self.min_score = result.min_score
        self._write_progress("running", force=True, c2_ok=True)

    def _write_report(self, phase: str) -> Path | None:
        """Zapíše JSON report běhu do ``output_dir`` a vrátí jeho cestu."""
        # Prázdné přerušení před prvním nálezem nemá cenu ukládat
        if phase == "interrupted" and not self._all_findings:
            return None
        self.output_dir.mkdir(parents=True, exist_ok=True)
        name = f"{config.SCANNER_REPORT_PREFIX}{self._batch_id}.json"
        target = self.output_dir / name

        # Statistiky podle druhů nálezů a počty
        by_kind: dict[str, int] = {}
        for finding in self._all_findings:
            for kind, count in finding.get("kinds", {}).items():
                by_kind[kind] = by_kind.get(kind, 0) + int(count)

        report = {
            "run_id": self._batch_id,
            "phase": phase,
            "model_version": self.predictor.MODEL_VERSION,
            "min_score": self.min_score,
            "roots": [str(root) for root in self.roots],
            "stats": dict(self.stats),
            "stopped_by_limit": self.stopped_by_limit,
            "by_kind": by_kind,
            "findings": self._all_findings,
        }
        atomic_write_text(target, json.dumps(report, ensure_ascii=False, indent=2))
        return target