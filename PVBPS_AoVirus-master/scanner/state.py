"""Stavový stroj skenu: zámek procesu, atomické úložiště, journal, resume a úklid.

CO TO DĚLÁ
    Drží veškerý měnitelný stav jednoho běhu skenu v ``config.SCANNER_STATE_DIR``:

    ``run.lock``      — PID běžícího procesu (výhradní zámek proti dvojímu běhu)
    ``journal.dat``   — dokončené soubory (cesta + mtime + size) pro resume
    ``findings.dat``  — hotová nalezení, čekající na odeslání/uložení
    ``progress.dat``  — stav a souhrn pro HUD a C2 (poslední zapisovaná data)

    Všechny ``.dat`` soubory jsou binární, délkově prefixované a zapisované
    atomicky (``.tmp`` + ``os.replace``). Přerušený zápis tak nikdy nenechá
    poloviční řádek na místě platného souboru.

CO SE NESMÍ ROZBIT
    - ``acquire_lock()`` musí rozlišit živý cizí zámek od mrtvého po pádu.
    - ``cleanup()`` smí mazat jen soubory, které sám skener vytvořil.
    - Formát journalu musí umět přečíst jen členové stejné verze a rozbitý
      poslední záznam ignorovat, ne na něm spadnout.

ZÁMĚRNÉ ROZHODNUTÍ: PROČ PID A NE BLOKOVANÝ SOUBOR
    Blokovaný soubor (``flock``) Windows neumí napříč jazyky čistě a úklid po
    násilném zabití by stejně zůstal. PID navíc dovolí zámek po pádu včas
    převzít: zjistí-li se, že proces s tím PID už nežije, zahodí se.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import struct
import time
from typing import Any, Final

logger = logging.getLogger("toboggan.scanner.state")

# Názvy souborů stavu; drží se na jednom místě kvůli úklidu.
LOCK_NAME: Final[str] = "run.lock"
JOURNAL_NAME: Final[str] = "journal.dat"
FINDINGS_NAME: Final[str] = "findings.dat"
PROGRESS_NAME: Final[str] = "progress.dat"

# Všechny soubory, které úklid na konci/interrupce maže.
STATE_FILES: Final[tuple[str, ...]] = (LOCK_NAME, JOURNAL_NAME, FINDINGS_NAME, PROGRESS_NAME)

# Verze formátu journalu; jiná verze se při čtení odhodí.
JOURNAL_FORMAT_VERSION: Final[int] = 1

# Stáří zámku, po němž se zámek považuje za mrtvý i bez kontroly života procesu.
LOCK_STALE_SEC: Final[float] = 30.0


# ---------------------------------------------------------------------------
# Atomické zápisy
# ---------------------------------------------------------------------------
def atomic_write(path: Path, data: bytes) -> None:
    """Zapíše ``data`` do ``path`` tak, aby čtenář nikdy neviděl polovinu.

    Args:
        path: Cíl zápisu; dočasný soubor vzniká vedle něj se stejným jménem + ``.tmp``.
        data: Bajty k zapsání.
    """
    tmp = path.with_name(path.name + ".tmp")
    # Zápis do dočasného souboru vedle cíle (stejný filesystém = atomický replace)
    with tmp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        # fsync vytlačí data na disk i při výpadku proudu
        try:
            os.fsync(handle.fileno())
        except OSError:  # některé filesystémy fsync neumí, pro sken to nevadí
            pass
    # Teprve teď se cíl nahradí jedním krokem
    os.replace(tmp, path)


def atomic_write_text(path: Path, text: str) -> None:
    """Zapíše text UTF-8 přes ``atomic_write``."""
    atomic_write(path, text.encode("utf-8"))


# ---------------------------------------------------------------------------
# Záznam v journalu
# ---------------------------------------------------------------------------
# Délkový prefix: 4 bajty little-endian + payload. Umožňuje přeskočit
# rozbitý poslední záznam, aniž by se čekalo na oddělovač uvnitř cesty.
_LEN = struct.Struct("<I")


def encode_record(path: str, modified: float, size: int, score: float) -> bytes:
    """Zakóduje jeden záznam journalu jako délkově prefixovaný JSON.

    Args:
        path: Absolutní cesta k souboru.
        modified: ``st_mtime`` z doby dokončení.
        size: Velikost souboru v bajtech.
        score: Skóre, se kterým soubor prošel.

    Returns:
        Bajty připravené k přidání na konec journalu.
    """
    payload = json.dumps(
        {"v": JOURNAL_FORMAT_VERSION, "p": path, "m": modified, "s": size, "sc": round(score, 4)},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return _LEN.pack(len(payload)) + payload


class Journal:
    """Append-only seznam dokončených souborů pro resume po pádu.

    Čte se celý do paměti při startu (jsou to jen cesty a čísla, u statisíců
    položek jednotky MB). Zápisy jdou na konec souboru bez přepisování.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        # Klíč = cesta, hodnota = (mtime, size) z doby dokončení
        self._done: dict[str, tuple[float, int]] = {}
        self._handle: Any = None

    def load(self) -> int:
        """Načte existující journal; rozbitý poslední záznam jen přeskočí.

        Returns:
            Počet přečtených platných záznamů (0 když journal neexistuje).
        """
        self._done.clear()
        if not self.path.exists():
            return 0
        try:
            raw = self.path.read_bytes()
        except OSError as exc:
            logger.warning("Journal %s nelze přečíst: %s", self.path, exc)
            return 0

        offset = 0
        while offset + _LEN.size <= len(raw):
            (length,) = _LEN.unpack_from(raw, offset)
            start = offset + _LEN.size
            end = start + length
            # Nedostatečný zbytek = přerušený zápis na konci, zbytek zahodit
            if end > len(raw):
                break
            try:
                item = json.loads(raw[start:end].decode("utf-8"))
                # Cizí verze formátu se ignoruje
                if int(item.get("v", 0)) == JOURNAL_FORMAT_VERSION:
                    self._done[str(item["p"])] = (float(item["m"]), int(item["s"]))
            except (ValueError, KeyError, TypeError):
                # Rozbitý záznam: přeskočí se, ostatní zůstanou
                pass
            offset = end
        return len(self._done)

    def open_append(self) -> None:
        """Otevře journal pro přidávání záznamů."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("ab+")

    def close(self) -> None:
        """Zavře a vyprázdní zápisový handle."""
        if self._handle is None:
            return
        try:
            self._handle.flush()
            os.fsync(self._handle.fileno())
        except OSError:
            pass
        self._handle.close()
        self._handle = None

    def is_done(self, path: str, modified: float, size: int) -> bool:
        """Vrátí ``True``, pokud je soubor už zpracovaný a od té doby nezměněný."""
        # Změna mtime nebo velikosti = soubor se mezitím editoval, skenovat znovu
        known = self._done.get(path)
        return known is not None and known[0] == modified and known[1] == size

    def add(self, path: str, modified: float, size: int, score: float) -> None:
        """Zapíše dokončený soubor do journalu."""
        self._done[path] = (modified, size)
        if self._handle is not None:
            try:
                self._handle.write(encode_record(path, modified, size, score))
            except OSError as exc:
                logger.warning("Zápis do journalu selhal: %s", exc)

    def __len__(self) -> int:
        """Počet dokončených souborů v journalu."""
        return len(self._done)


# ---------------------------------------------------------------------------
# Nalezení
# ---------------------------------------------------------------------------
class FindingsStore:
    """JSONL soubor hotových nalezení, který čte worker a později report."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: Any = None

    def open_append(self, resume: bool) -> None:
        """Otevře soubor pro přidávání (při resume se drží existující obsah)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Bez resume se obsah zahodí, protože čerstvý sken ho znovu vygeneruje
        if not resume and self.path.exists():
            self.path.unlink()
        self._handle = self.path.open("a", encoding="utf-8")

    def add(self, finding: dict[str, Any]) -> None:
        """Zapíše jedno nalezení jako jeden JSON řádek a hned ho vytlačí ven."""
        if self._handle is None:
            return
        # Řádek musí být hotový v jednom zápisu, jinak ho worker přečte napůl
        self._handle.write(json.dumps(finding, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._handle.flush()

    def close(self) -> None:
        """Zavře zápisový handle."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None


# ---------------------------------------------------------------------------
# Zámek procesu
# ---------------------------------------------------------------------------
def _pid_alive(pid: int) -> bool:
    """Zjistí, zda proces s daným PID stále běží."""
    if pid <= 0:
        return False
    try:
        # ``os.kill(pid, 0)`` neposílá signál, jen zkouší existenci
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Proces existuje, ale patří jinému uživateli
        return True
    except OSError:
        return False
    return True


class LockHeldError(RuntimeError):
    """Druhé spuštění skenu, když už jiný běží."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        super().__init__(f"skener už běží (PID {pid})")


class RunLock:
    """Výhradní zámek jednoho běhu skenu, založený na PID v ``run.lock``."""

    def __init__(self, state_dir: Path) -> None:
        self.path = state_dir / LOCK_NAME
        self.held = False
        self.resumed = False

    def acquire(self) -> bool:
        """Zkusí zámek získat.

        Returns:
            ``True``, když se běh připojí k dřívějšímu nedokončenému běhu
            (resume). ``False`` u čistého nového běhu.

        Raises:
            LockHeldError: Když zámek drží živý jiný proces.
            OSError: Když zámek nejde zapisovat.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                info = json.loads(self.path.read_text(encoding="utf-8"))
                other_pid = int(info.get("pid", 0))
                started = float(info.get("started", 0.0))
            except (ValueError, OSError):
                other_pid, started = 0, 0.0

            # Zámek od živého cizího procesu = druhý běh se odmítne
            if other_pid and other_pid != os.getpid() and _pid_alive(other_pid):
                raise LockHeldError(other_pid)
            # Mrtvý zámek: proces neexistuje a zámek je starší než lhůta
            if other_pid and (not _pid_alive(other_pid)) and (time.time() - started) > LOCK_STALE_SEC:
                self.resumed = True
                logger.info("Přebírám mrtvý zámek po PID %s, pokračuji v přerušeném běhu.", other_pid)

        self._write()
        self.held = True
        return self.resumed

    def _write(self) -> None:
        """Zapíše vlastní PID a čas do zámku atomicky."""
        data = json.dumps({"pid": os.getpid(), "started": time.time()}).encode("utf-8")
        atomic_write(self.path, data)

    def release(self) -> None:
        """Uvolní zámek (soubor zámku smaže)."""
        if not self.held:
            return
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Zámek %s nelze smazat: %s", self.path, exc)
        self.held = False


# ---------------------------------------------------------------------------
# Stav a úklid
# ---------------------------------------------------------------------------
class Store:
    """Sjednocuje složku stavu, journal a nalezení a nabízí úklid."""

    def __init__(self, state_dir: Path) -> None:
        self.dir = state_dir
        self.lock = RunLock(state_dir)
        self.journal = Journal(state_dir / JOURNAL_NAME)
        self.findings = FindingsStore(state_dir / FINDINGS_NAME)
        self.progress_path = state_dir / PROGRESS_NAME

    def prepare(self) -> bool:
        """Zajistí složku, zámek a otevřené soubory.

        Returns:
            ``True`` při pokračování v přerušeném běhu, ``False`` u čistého.

        Raises:
            LockHeldError: Při dvojím spuštění.
        """
        self.dir.mkdir(parents=True, exist_ok=True)
        resumed = self.lock.acquire()
        # Resume jen když opravdu existuje nedokončený journal
        if resumed:
            resumed = self.journal.load() > 0
        self.journal.open_append()
        self.findings.open_append(resume=resumed)
        return resumed

    def write_progress(self, state: dict[str, Any]) -> None:
        """Uloží stav a souhrn pro HUD i C2."""
        try:
            atomic_write_text(self.progress_path, json.dumps(state, ensure_ascii=False))
        except OSError as exc:
            logger.warning("Progress nelze zapsat: %s", exc)

    def close(self, keep_state: bool) -> None:
        """Zavře soubory a podle ``keep_state`` stav buď nechá, nebo smaže."""
        self.journal.close()
        self.findings.close()
        if keep_state:
            # Zámek zůstává: mrtvý zámek při dalším spuštění znamená resume
            self.lock.held = False
            return
        self.cleanup()

    def cleanup(self) -> None:
        """Smaže všechny soubory stavu (běh dokončen nebo má být zapomenut)."""
        for name in STATE_FILES:
            target = self.dir / name
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Úklid: %s nelze smazat: %s", target, exc)
        self.lock.held = False