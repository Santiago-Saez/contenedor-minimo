"""API HTTP (stdlib, sin dependencias): acepta despliegues y expone estado."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .agent import NodeAgent
from .models import DeploymentSpec
from .store import Store


def _body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length") or 0)
    if not length:
        return {}
    return json.loads(handler.rfile.read(length) or b"{}")


def make_handler(store: Store, agent: NodeAgent):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MiniOrch/0.1"

        def _send(self, code: int, obj) -> None:
            data = json.dumps(obj, indent=2).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args) -> None:  # silencioso; usa logging del main
            pass

        # POST /deployments {name, image, replicas, ports, env} -> crea/actualiza
        # GET  /deployments -> lista deseado
        # GET  /deployments/<name>
        # DELETE /deployments/<name>
        # GET  /status -> deseado vs real por despliegue
        def do_POST(self):  # noqa: N802
            if urlparse(self.path).path != "/deployments":
                return self._send(404, {"error": "not found"})
            try:
                d = _body(self)
                spec = DeploymentSpec(name=d["name"], image=d["image"],
                                      replicas=int(d.get("replicas", 1)),
                                      ports=dict(d.get("ports", {})),
                                      env=dict(d.get("env", {})))
            except (KeyError, ValueError, TypeError) as e:
                return self._send(400, {"error": f"despliegue inválido: {e}"})
            store.put(spec)
            # El reconciliador lo aplicará en el próximo tick (segundos).
            return self._send(200, {"ok": True, "deployment": d})

        def do_GET(self):  # noqa: N802
            path = urlparse(self.path).path
            if path == "/deployments":
                return self._send(200, [s.__dict__ for s in store.list()])
            if path == "/status":
                out = []
                for s in store.list():
                    real = agent.observe(s.name)
                    out.append({
                        "deployment": s.__dict__,
                        "desired_replicas": s.replicas,
                        "containers": [c.__dict__ for c in real],
                        "healthy": sum(1 for c in real if agent.is_healthy(c)),
                    })
                return self._send(200, out)
            if path.startswith("/deployments/"):
                spec = store.get(path.split("/")[-1])
                return self._send(200, spec.__dict__) if spec else self._send(404, {"error": "no existe"})
            return self._send(404, {"error": "not found"})

        def do_DELETE(self):  # noqa: N802
            if not self.path.startswith("/deployments/"):
                return self._send(404, {"error": "not found"})
            ok = store.delete(self.path.split("/")[-1])
            return self._send(200 if ok else 404, {"ok": ok})

    return Handler


def serve(store: Store, agent: NodeAgent, port: int = 8080) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(store, agent))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
