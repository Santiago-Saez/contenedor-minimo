"""Cliente Docker: interfaz + implementación real (socket unix, stdlib) + fake para demo/tests."""
from __future__ import annotations

import http.client
import json
import socket
import urllib.parse
from typing import Protocol

from .models import ContainerInfo


class DockerClient(Protocol):
    """Lo único que el agente necesita de Docker. Así el reconciliador no depende de Docker."""

    def list_containers(self, label_deployment: str) -> list[ContainerInfo]: ...
    def run_container(self, deployment: str, name: str, image: str,
                      ports: dict[str, str], env: dict[str, str]) -> ContainerInfo: ...
    def stop_and_remove(self, container_id: str) -> None: ...
    def restart(self, container_id: str) -> None: ...


# ---------------------------------------------------------------------------
# Implementación real: habla con /var/run/docker.sock (Engine API v1.x).
# Solo usa stdlib (http.client sobre unix socket) para no obligar a instalar nada.
# ---------------------------------------------------------------------------
class RealDockerClient:
    def __init__(self, sock_path: str = "/var/run/docker.sock") -> None:
        self.sock_path = sock_path

    def _conn(self) -> http.client.HTTPConnection:
        conn = http.client.HTTPConnection("localhost")
        # Truco: sustituir el socket TCP por un unix socket.
        conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.sock.connect(self.sock_path)
        return conn

    def _get(self, path: str):
        conn = self._conn()
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        if resp.status >= 400:
            raise RuntimeError(f"Docker GET {path}: {resp.status} {body[:200]!r}")
        return json.loads(body or b"[]")

    def _post(self, path: str, payload: dict | None = None):
        conn = self._conn()
        body = json.dumps(payload or {}).encode()
        conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        if resp.status >= 400:
            raise RuntimeError(f"Docker POST {path}: {resp.status} {data[:300]!r}")
        return json.loads(data or b"{}")

    def _delete(self, path: str) -> None:
        conn = self._conn()
        conn.request("DELETE", path)
        resp = conn.getresponse()
        resp.read()
        conn.close()
        if resp.status not in (200, 204, 404):
            raise RuntimeError(f"Docker DELETE {path}: {resp.status}")

    # -- interfaz DockerClient ------------------------------------------------
    def list_containers(self, label_deployment: str) -> list[ContainerInfo]:
        # Filtramos por label miniorch.deployment=<nombre>
        filters = json.dumps({"label": [f"miniorch.deployment={label_deployment}"],
                              "status": ["created", "running", "exited", "paused"]})
        data = self._get("/v1.43/containers/json?all=1&filters=" + urllib.parse.quote(filters))
        out: list[ContainerInfo] = []
        for c in data:
            labels = (c.get("Labels") or {})
            image = c.get("Image", "")
            state = c.get("State", "")
            # Docker devuelve Names como ["/web-0"]; nos quedamos el primero sin "/".
            raw = (c.get("Names") or ["?"])[0].lstrip("/")
            status = "running" if state == "running" else "exited"
            healthy = "(unhealthy)" not in (c.get("Status") or "")
            out.append(ContainerInfo(id=c["Id"][:12], name=raw,
                                     deployment=labels.get("miniorch.deployment", label_deployment),
                                     image=image, status=status, healthy=healthy))
        return out

    def run_container(self, deployment: str, name: str, image: str,
                      ports: dict[str, str], env: dict[str, str]) -> ContainerInfo:
        # PortBindings: {"80/tcp": [{"HostPort": "8080"}]}
        exposed = {f"{cp}/tcp": {} for cp in ports.values()}
        bindings = {f"{cp}/tcp": [{"HostPort": str(hp)}] for hp, cp in ports.items()}
        payload = {
            "Image": image,
            "name": name,
            "Env": [f"{k}={v}" for k, v in env.items()],
            "Labels": {"miniorch.deployment": deployment, "miniorch.managed": "true"},
            "ExposedPorts": exposed,
            "HostConfig": {"PortBindings": bindings, "RestartPolicy": {"Name": "no"}},
        }
        created = self._post(f"/v1.43/containers/create?name={urllib.parse.quote(name)}", payload)
        cid: str = created["Id"]
        self._post(f"/v1.43/containers/{cid}/start")
        return ContainerInfo(id=cid[:12], name=name, deployment=deployment, image=image)

    def stop_and_remove(self, container_id: str) -> None:
        try:
            self._post(f"/v1.43/containers/{container_id}/stop?t=5")
        except RuntimeError:
            pass  # si ya estaba parado, seguimos a eliminarlo
        try:
            self._delete(f"/v1.43/containers/{container_id}?force=1")
        except RuntimeError:
            pass

    def restart(self, container_id: str) -> None:
        self._post(f"/v1.43/containers/{container_id}/restart?t=5")


# ---------------------------------------------------------------------------
# Fake para tests/demo sin Docker. Simula caídas aleatorias si se le pide.
# ---------------------------------------------------------------------------
class FakeDockerClient:
    """Simulador en memoria. `fail_next_healthcheck_for` permite probar reinicios."""

    def __init__(self) -> None:
        self.containers: dict[str, ContainerInfo] = {}
        self._n = 0
        self.unhealthy_ids: set[str] = set()
        self.log: list[str] = []

    def list_containers(self, label_deployment: str) -> list[ContainerInfo]:
        return [c for c in self.containers.values() if c.deployment == label_deployment]

    def run_container(self, deployment: str, name: str, image: str,
                      ports: dict[str, str], env: dict[str, str]) -> ContainerInfo:
        self._n += 1
        cid = f"fake{self._n:04d}"
        c = ContainerInfo(id=cid, name=name, deployment=deployment, image=image,
                          status="running", healthy=cid not in self.unhealthy_ids)
        self.containers[cid] = c
        self.log.append(f"run {name} {image}")
        return c

    def stop_and_remove(self, container_id: str) -> None:
        c = self.containers.pop(container_id, None)
        self.log.append(f"stop {c.name if c else container_id}")

    def restart(self, container_id: str) -> None:
        c = self.containers.get(container_id)
        if c:
            c.status = "running"
            c.healthy = container_id not in self.unhealthy_ids
            self.log.append(f"restart {c.name}")

    # helpers de simulación
    def kill(self, container_id: str) -> None:
        """Simula que un contenedor se cae (exit)."""
        if container_id in self.containers:
            self.containers[container_id].status = "exited"

    def mark_unhealthy(self, container_id: str) -> None:
        self.unhealthy_ids.add(container_id)
        if container_id in self.containers:
            self.containers[container_id].healthy = False
