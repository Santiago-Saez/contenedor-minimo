# Mini-orquestador de contenedores

Orquestador simplificado estilo Kubernetes: API declarativa + agente por nodo + bucle de reconciliación.

```
┌──────────┐  POST /deployments  ┌───────────┐  reconcile()  ┌────────────┐  Docker API  ┌────────────┐
│ usuario  │ ──────────────────► │ API +     │ ────────────► │ NodeAgent  │ ───────────► │ contenedores│
│          │ ◄────────────────── │ Store     │ ◄──────────── │ por nodo   │ ◄─────────── │ reales      │
└──────────┘  GET /status        └───────────┘  observe()    └────────────┘              └────────────┘
                        ▲                              │
                        │        ┌─────────────┐       │
                        └────────│ Reconciler  │◄──────┘
                           tick  │ (bucle)     │
                                 └─────────────┘
```

## Concepto central: estado deseado vs estado real

* **Deseado:** lo que pides en la API (`imagen, réplicas, puertos, env`).
* **Real:** lo que Docker realmente tiene corriendo.
* El reconciliador no reacciona a eventos, **observa y corrige en cada tick** (level-triggered). Ver `orchestrator/reconciler.py` — está comentado línea a línea.

## Arranque rápido (sin Docker, con simulador)

```bash
python3 -m orchestrator.main --fake --port 8080
# en otra terminal:
curl -X POST localhost:8080/deployments -d '{"name":"web","image":"nginx:1.25","replicas":3,"ports":{"8080":"80"},"env":{"FOO":"bar"}}' -H 'Content-Type: application/json'
curl localhost:8080/status | python3 -m json.tool
# cambia imagen -> verás rolling update de una en una:
curl -X POST localhost:8080/deployments -d '{"name":"web","image":"nginx:1.26","replicas":3}' -H 'Content-Type: application/json'
```

## Con Docker real

```bash
pip install -r requirements.txt  # solo requests si quieres; el cliente real usa stdlib http sobre /var/run/docker.sock
python3 -m orchestrator.main --port 8080
```

Estructura:

* `orchestrator/models.py` — `DeploymentSpec`, `ContainerInfo`, `Plan`.
* `orchestrator/reconciler.py` — **el corazón**: `compute_plan()` puro + `reconcile_once()` + `loop()`.
* `orchestrator/agent.py` — agente por nodo: arranca/para vía Docker, healthchecks.
* `orchestrator/docker_client.py` — `DockerClient` (socket unix, stdlib) + `FakeDockerClient` (simulador).
* `orchestrator/api.py` — API HTTP (stdlib `http.server`, sin dependencias).
* `orchestrator/store.py` — estado deseado en memoria, thread-safe.
* `orchestrator/rolling.py` — estrategia de despliegue progresivo.
* `orchestrator/main.py` — cablea todo.
* `tests/test_reconciler.py` — pruebas del bucle sin Docker.
* `demo.py` — demo del rolling sin servidor.
