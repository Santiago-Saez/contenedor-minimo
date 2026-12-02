"""Modelos: estado deseado y estado real."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DeploymentSpec:
    """Estado DESEADO declarado por el usuario vía API."""

    name: str
    image: str
    replicas: int = 1
    ports: dict[str, str] = field(default_factory=dict)  # {host_port: container_port}
    env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("name es obligatorio")
        if not self.image:
            raise ValueError("image es obligatoria")
        if self.replicas < 0:
            raise ValueError("replicas no puede ser negativo")


@dataclass
class ContainerInfo:
    """Estado REAL observado en Docker."""

    id: str
    name: str            # p.ej. "web-0", "web-1"
    deployment: str      # a qué despliegue pertenece
    image: str           # imagen con la que REALMENTE corre
    status: str = "running"   # running | exited | created | ...
    healthy: bool = True      # resultado del último healthcheck

    @property
    def alive(self) -> bool:
        return self.status == "running" and self.healthy


@dataclass
class Plan:
    """Diff deseado-vs-real que el reconciliador debe ejecutar."""

    to_start: int = 0            # cuántos contenedores nuevos crear (imagen deseada)
    to_stop: list[str] = field(default_factory=list)    # ids a parar+eliminar
    to_restart: list[str] = field(default_factory=list)  # ids caídos/no-saludables a reiniciar
    reason: str = ""

    def empty(self) -> bool:
        return not self.to_start and not self.to_stop and not self.to_restart
