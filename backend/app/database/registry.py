"""In-memory registry. Replace with a PostgreSQL implementation of the same methods."""
from threading import Lock

from app.errors import AppError
from app.models.repository import RepositoryRecord


class InMemoryRegistry:
    def __init__(self) -> None:
        self._items: dict[str, RepositoryRecord] = {}
        self._lock = Lock()

    def add(self, record: RepositoryRecord, limit: int) -> None:
        with self._lock:
            if len(self._items) >= limit:
                raise AppError("Repository limit reached; delete one first", 409)
            self._items[record.metadata.id] = record

    def get(self, repository_id: str) -> RepositoryRecord:
        with self._lock:
            record = self._items.get(repository_id)
        if record is None:
            raise AppError("Repository not found", 404)
        return record

    def all(self) -> list[RepositoryRecord]:
        with self._lock:
            return list(self._items.values())

    def delete(self, repository_id: str) -> None:
        with self._lock:
            if self._items.pop(repository_id, None) is None:
                raise AppError("Repository not found", 404)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


registry = InMemoryRegistry()
