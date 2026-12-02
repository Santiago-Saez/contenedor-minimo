"""Punto de entrada: cablea Store + Agente + API + bucle."""
from __future__ import annotations

import argparse
import logging
import threading

from .agent import NodeAgent
from .api import serve
from .reconciler import loop
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main() -> None:
    ap = argparse.ArgumentParser(description="Mini-orquestador de contenedores")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--interval", type=float, default=3.0, help="segundos entre ticks")
    ap.add_argument("--fake", action="store_true", help="usa simulador en vez de Docker real")
    ap.add_argument("--node", default="nodo-1")
    args = ap.parse_args()

    store = Store()
    if args.fake:
        from .docker_client import FakeDockerClient
        docker = FakeDockerClient()
    else:
        from .docker_client import RealDockerClient
        docker = RealDockerClient()
    agent = NodeAgent(node=args.node, docker=docker)  # type: ignore[arg-type]

    serve(store, agent, port=args.port)
    print(f"API en http://localhost:{args.port}  (fake={args.fake}) — Ctrl+C para salir")
    print('Ej: curl -X POST localhost:%d/deployments -H "Content-Type: application/json" '
          "-d '{\"name\":\"web\",\"image\":\"nginx:1.25\",\"replicas\":3}'" % args.port)
    loop(store, agent, interval=args.interval)


if __name__ == "__main__":
    main()
