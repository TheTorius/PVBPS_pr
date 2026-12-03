"""Background worker vrstva — abstraktní rozhraní, stub a správce s registrem."""

from .base_worker import (
    BaseWorker,
    StubWorker,
    WorkerFactory,
    WorkerManager,
    WorkerResult,
    WorkerStatus,
    create_default_manager,
)

__all__ = [
    "BaseWorker",
    "StubWorker",
    "WorkerFactory",
    "WorkerManager",
    "WorkerResult",
    "WorkerStatus",
    "create_default_manager",
]
