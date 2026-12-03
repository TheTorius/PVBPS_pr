"""Abstraktní rozhraní background workeru a správce workerů s registrem.

Všechny workery běží v samostatných daemon vláknech, posílají výsledky přes
vláknově bezpečnou frontu ``queue.Queue`` a odchytávají vlastní výjimky do
aplikačního logu, aby nikdy nenarušily hlavní smyčku hry.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import logging
from pathlib import Path
import queue
import threading
from typing import Any, Callable

import config
from ml.predictor import Predictor

logger = logging.getLogger("toboggan.workers")


class WorkerStatus(Enum):
    """Životní stav background workeru."""

    IDLE = "idle"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class WorkerResult:
    """Výsledek jedné iterace workeru předávaný do fronty."""

    worker_name: str
    timestamp: str
    payload: dict[str, Any] = field(default_factory=dict)
    score: float | None = None
    error: str | None = None


class BaseWorker(ABC):
    """Abstraktní základní třída pro offline background workery.

    Podtřídy implementují metodu ``step()``, která vykoná jednu atomickou dávku
    práce a volitelně vrátí ``WorkerResult``. Vláknové řízení, pauzy, logování
    a zachytávání výjimek řeší tato bázová třída.
    """

    def __init__(
        self,
        name: str,
        result_queue: queue.Queue[WorkerResult],
        output_dir: Path | None = None,
        interval_sec: float = config.WORKER_POLL_INTERVAL_SEC,
    ) -> None:
        """Inicializuje worker.

        Args:
            name: Jedinečný název workeru pro logy a registr.
            result_queue: Fronta pro předávání výsledků do hlavní smyčky.
            output_dir: Adresář v ``data/`` pro ukládání výstupů workeru.
            interval_sec: Prodleva mezi iteracemi v sekundách.
        """
        self.name = name
        self.result_queue = result_queue
        self.output_dir = output_dir or config.WORKER_OUTPUT_DIR
        self.interval_sec = max(0.1, interval_sec)

        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._status: WorkerStatus = WorkerStatus.IDLE
        self._thread: threading.Thread | None = None
        self._last_error: str | None = None

    @property
    def status(self) -> WorkerStatus:
        """Aktuální stav workeru (thread-safe)."""
        with self._lock:
            return self._status

    @property
    def last_error(self) -> str | None:
        """Poslední zachycená chyba workeru, pokud nastala."""
        with self._lock:
            return self._last_error

    @property
    def is_running(self) -> bool:
        """Vrací ``True``, pokud vlákno workeru aktuálně běží."""
        return self.status == WorkerStatus.RUNNING and (
            self._thread is not None and self._thread.is_alive()
        )

    def _set_status(self, new_status: WorkerStatus, error: str | None = None) -> None:
        with self._lock:
            self._status = new_status
            if error is not None:
                self._last_error = error

    def start(self) -> None:
        """Spustí worker v samostatném daemon vlákně."""
        if self._thread is not None and self._thread.is_alive():
            logger.debug("Worker '%s' již běží, ignoruji duplicitní start.", self.name)
            return

        self._stop_event.clear()
        self._set_status(WorkerStatus.RUNNING)
        self._thread = threading.Thread(
            target=self._run_loop,
            name=f"worker-{self.name}",
            daemon=True,
        )
        self._thread.start()
        logger.info("Worker '%s' spuštěn (interval=%.2fs).", self.name, self.interval_sec)

    def stop(self, timeout: float = config.WORKER_SHUTDOWN_TIMEOUT_SEC) -> None:
        """Požádá worker o bezpečné ukončení a počká na doběhnutí vlákna.

        Args:
            timeout: Maximální doba čekání na ukončení vlákna v sekundách.
        """
        if self._thread is None:
            self._set_status(WorkerStatus.STOPPED)
            return

        self._set_status(WorkerStatus.STOPPING)
        self._stop_event.set()
        self._thread.join(timeout=timeout)
        if self._thread.is_alive():
            logger.warning(
                "Worker '%s' se neukončil do %.1fs (běží jako daemon).",
                self.name,
                timeout,
            )
        else:
            logger.info("Worker '%s' korektně ukončen.", self.name)
        self._set_status(WorkerStatus.STOPPED)

    def _run_loop(self) -> None:
        """Hlavní smyčka vlákna — chytá veškeré výjimky, aby hra nikdy nespadla."""
        try:
            self.on_start()
        except Exception as exc:  # noqa: BLE001
            logger.exception("Chyba při inicializaci workeru '%s': %s", self.name, exc)
            self._set_status(WorkerStatus.ERROR, str(exc))
            return

        while not self._stop_event.is_set():
            try:
                result = self.step()
                if result is not None:
                    self._enqueue_result(result)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Neočekávaná výjimka ve workeru '%s': %s", self.name, exc)
                self._set_status(WorkerStatus.ERROR, str(exc))
                self._enqueue_result(
                    WorkerResult(
                        worker_name=self.name,
                        timestamp=datetime.now(timezone.utc).isoformat(),
                        error=str(exc),
                    )
                )
                # Po chybě krátce počkáme a pokračujeme v dalším cyklu, případně se zastavíme.
                if not self._stop_event.wait(self.interval_sec):
                    self._set_status(WorkerStatus.RUNNING)
                continue

            self._stop_event.wait(self.interval_sec)

        try:
            self.on_stop()
        except Exception as exc:  # noqa: BLE001
            logger.exception("Chyba při úklidu workeru '%s': %s", self.name, exc)

    def _enqueue_result(self, result: WorkerResult) -> None:
        try:
            self.result_queue.put_nowait(result)
        except queue.Full:
            logger.warning("Fronta výsledků je plná, zahazuji zprávu od '%s'.", self.name)

    def on_start(self) -> None:
        """Volitelný hook volaný jednou po startu vlákna."""

    def on_stop(self) -> None:
        """Volitelný hook volaný při korektním ukončení vlákna."""

    @abstractmethod
    def step(self) -> WorkerResult | None:
        """Vykoná jeden pracovní krok. Implementují konkrétní workery."""


class StubWorker(BaseWorker):
    """Výchozí nečinný stub worker (pouze spí a generuje ukázkový heartbeat).

    Aktivuje se, když je ``config.USE_REAL_WORKER == False``. Demonstruje
    kompletní životní cyklus vlákna, volání ``ml.Predictor`` a předávání
    výsledků přes ``queue.Queue`` bez jakéhokoli přístupu k uživatelským souborům.
    """

    def __init__(
        self,
        result_queue: queue.Queue[WorkerResult],
        output_dir: Path | None = None,
        interval_sec: float = config.WORKER_POLL_INTERVAL_SEC,
        predictor: Predictor | None = None,
    ) -> None:
        super().__init__(
            name="stub",
            result_queue=result_queue,
            output_dir=output_dir,
            interval_sec=interval_sec,
        )
        self._predictor = predictor or Predictor()
        self._ticks = 0

    def step(self) -> WorkerResult:
        """Provede jednu prázdnou iteraci a vrátí heartbeat s ukázkovým ML skóre."""
        self._ticks += 1
        score = self._predictor.predict({"tick": float(self._ticks)})
        return WorkerResult(
            worker_name=self.name,
            timestamp=datetime.now(timezone.utc).isoformat(),
            payload={"mode": "stub", "tick": self._ticks},
            score=score,
        )


WorkerFactory = Callable[[queue.Queue[WorkerResult], Path], BaseWorker]


class WorkerManager:
    """Registr a orchestrátor background workerů připojený k hlavní smyčce hry."""

    def __init__(
        self,
        output_dir: Path | None = None,
        max_queue_size: int = 256,
    ) -> None:
        """Inicializuje správce workerů.

        Args:
            output_dir: Cílový adresář pro ukládání výstupů workerů.
            max_queue_size: Maximální kapacita fronty výsledků.
        """
        self.output_dir = output_dir or config.WORKER_OUTPUT_DIR
        self.result_queue: queue.Queue[WorkerResult] = queue.Queue(maxsize=max_queue_size)
        self._registry: dict[str, WorkerFactory] = {}
        self._workers: dict[str, BaseWorker] = {}
        self._last_result: WorkerResult | None = None

    def register(self, key: str, factory: WorkerFactory) -> None:
        """Zaregistruje tovární funkci workeru pod daným klíčem.

        Args:
            key: Identifikátor typu workeru (např. ``"stub"``, ``"real"``).
            factory: Funkce ``(result_queue, output_dir) -> BaseWorker``.
        """
        self._registry[key] = factory
        logger.debug("Zaregistrován worker typ '%s'.", key)

    @property
    def registered_types(self) -> tuple[str, ...]:
        """Vrátí seznam zaregistrovaných klíčů workerů."""
        return tuple(self._registry.keys())

    @property
    def last_result(self) -> WorkerResult | None:
        """Poslední výsledek vyčtený z fronty."""
        return self._last_result

    def activate(self, key: str) -> BaseWorker | None:
        """Vytvoří instanci registrovaného workeru (zatím nespouští).

        Args:
            key: Klíč v registru.

        Returns:
            Vytvořená instance ``BaseWorker``, nebo ``None`` při neznámém klíči.
        """
        factory = self._registry.get(key)
        if factory is None:
            logger.warning(
                "Požadovaný worker '%s' není registrován (dostupné: %s).",
                key,
                ", ".join(self._registry) or "žádné",
            )
            return None

        worker = factory(self.result_queue, self.output_dir)
        self._workers[key] = worker
        return worker

    def start_all(self) -> None:
        """Spustí všechny aktivované workery."""
        for worker in self._workers.values():
            try:
                worker.start()
            except Exception as exc:  # noqa: BLE001
                logger.exception("Nepodařilo se spustit worker '%s': %s", worker.name, exc)

    def stop_all(self, timeout: float = config.WORKER_SHUTDOWN_TIMEOUT_SEC) -> None:
        """Bezpečně zastaví všechny aktivované workery."""
        for worker in self._workers.values():
            try:
                worker.stop(timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Chyba při zastavování workeru '%s': %s", worker.name, exc)

    def poll_results(self, max_items: int = 16) -> list[WorkerResult]:
        """Neblokujícím způsobem vyčte nové výsledky z fronty pro game loop.

        Args:
            max_items: Maximální počet položek zpracovaných v jednom snímku.

        Returns:
            Seznam nových výsledků ``WorkerResult``.
        """
        items: list[WorkerResult] = []
        for _ in range(max_items):
            try:
                item = self.result_queue.get_nowait()
            except queue.Empty:
                break
            self._last_result = item
            items.append(item)
        return items

    def is_any_running(self) -> bool:
        """Vrací ``True``, pokud alespoň jeden worker aktivně běží."""
        return any(worker.is_running for worker in self._workers.values())

    def status_text(self) -> str:
        """Vrátí nenápadný textový štítek stavu pro herní HUD."""
        return "worker: běží" if self.is_any_running() else "worker: nečinný"


def create_default_manager(use_real_worker: bool | None = None) -> WorkerManager:
    """Vytvoří výchozí ``WorkerManager`` s registrovaným stubem.

    Pokud je ``USE_REAL_WORKER`` nastaveno na ``True``, pokusí se aktivovat
    klíč ``"real"``; pokud ještě není zaregistrován, zaloguje varování a bezpečně
    zůstane v nečinném stavu bez pádu hry.

    Args:
        use_real_worker: Přepíše ``config.USE_REAL_WORKER`` pro testy.

    Returns:
        Připravená instance ``WorkerManager``.
    """
    manager = WorkerManager(output_dir=config.WORKER_OUTPUT_DIR)
    manager.register(
        "stub",
        lambda q, out_dir: StubWorker(result_queue=q, output_dir=out_dir),
    )

    if not config.ENABLE_BACKGROUND_WORKER:
        logger.info("Background worker vrstva je vypnutá (ENABLE_BACKGROUND_WORKER=False).")
        return manager

    use_real = config.USE_REAL_WORKER if use_real_worker is None else use_real_worker
    if use_real:
        worker = manager.activate("real")
        if worker is None:
            logger.warning(
                "USE_REAL_WORKER=True, ale žádný reálný worker nebyl registrován pod klíčem 'real'."
            )
    else:
        logger.info("USE_REAL_WORKER=False")
        manager.activate("stub")

    return manager
