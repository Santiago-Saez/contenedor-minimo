"""Store: guarda el estado DESEADO (lo que pide la API). Thread-safe."""
from __future__ import annotations

import threading

from .models import DeploymentSpec


class Store:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._deployments: dict[str, DeploymentSpec] = {}

    def put(self, spec: DeploymentSpec) -> None:
        with self._lock:
            self._deployments[spec.name] = spec

    def delete(self, name: str) -> bool:
        with self._lock:
            return self._deployments.pop(name, None) is not None

    def get(self, name: str) -> DeploymentSpec | None:
        with self._lock:
            return self._deployments.get(name)

    def list(self) -> list[DeploymentSpec]:
        with self._lock:
            return list(self._deployments.values())
