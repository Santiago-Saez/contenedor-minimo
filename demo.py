"""Demo sin servidor: muestra rolling de una en una + autocuración."""
from orchestrator.agent import NodeAgent
from orchestrator.docker_client import FakeDockerClient
from orchestrator.models import DeploymentSpec
from orchestrator.reconciler import reconcile_once
from orchestrator.store import Store


def show(tag, docker):
    print(f"--- {tag}")
    for c in sorted(docker.containers.values(), key=lambda x: x.name):
        print(f"    {c.name:8} {c.image:12} {c.status:8} healthy={c.healthy}")


store, docker = Store(), FakeDockerClient()
agent = NodeAgent("nodo-1", docker)

store.put(DeploymentSpec(name="web", image="nginx:1.25", replicas=3))
for i in range(4):
    print(reconcile_once(store, agent))
show("3 réplicas 1.25", docker)

# Cambio de imagen -> rolling progresivo, un paso por tick
store.put(DeploymentSpec(name="web", image="nginx:1.26", replicas=3))
for i in range(8):
    r = reconcile_once(store, agent)
    print(f"tick {i}: {r}")
    show(f"tras tick {i}", docker)

# Caída de un contenedor -> el bucle lo reinicia
victim = next(iter(docker.containers))
docker.kill(victim)
print(f"\n!! simulamos caída de {victim}")
print(reconcile_once(store, agent))
show("tras autocuración", docker)
