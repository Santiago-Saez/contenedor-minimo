"""Agente por nodo: el único que habla con Docker. El reconciliador le pide cosas simples."""
from __future__ import annotations

from .docker_client import DockerClient
from .models import ContainerInfo, DeploymentSpec


class NodeAgent:
    """Un agente por máquina. Sabe arrancar/parar/reiniciar y chequear salud.

    Separarlo del reconciliador permite: varios nodos, cambiar Docker por
    containerd sin tocar la lógica, y testear el bucle con un fake.
    """

    def __init__(self, node: str, docker: DockerClient, health_path: str = "/") -> None:
        self.node = node
        self.docker = docker
        self.health_path = health_path

    # -- observación ---------------------------------------------------------
    def observe(self, deployment: str) -> list[ContainerInfo]:
        """Estado REAL actual de un despliegue en este nodo."""
        try:
            return self.docker.list_containers(deployment)
        except Exception:
            return []  # si Docker no responde, el reconciliador reintentará en el próximo tick

    def is_healthy(self, c: ContainerInfo) -> bool:
        """Comprobación de salud.

        Nivel 1 (siempre): el proceso sigue corriendo y el último healthcheck no falló.
        Nivel 2 (opcional, si el contenedor expone HTTP): GET <ip>:<puerto>/health.
        Aquí implementamos el nivel 1; el nivel 2 se haría con urllib contra el
        puerto mapeado y marcaría c.healthy=False si falla.
        """
        return c.status == "running" and c.healthy

    # -- acciones ------------------------------------------------------------
    def start_one(self, spec: DeploymentSpec, index: int) -> ContainerInfo:
        name = f"{spec.name}-{index}"
        return self.docker.run_container(deployment=spec.name, name=name,
                                         image=spec.image, ports=spec.ports, env=spec.env)

    def stop(self, container_id: str) -> None:
        self.docker.stop_and_remove(container_id)

    def restart(self, container_id: str) -> None:
        self.docker.restart(container_id)

    def next_free_index(self, existing: list[ContainerInfo], prefix: str) -> int:
        """Busca el primer índice libre para el nombre <despliegue>-<i> (evita colisiones)."""
        taken = {c.name for c in existing if c.name.startswith(prefix + "-")}
        i = 0
        while f"{prefix}-{i}" in taken:
            i += 1
        return i
