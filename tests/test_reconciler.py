"""Tests del reconciliador sin Docker (usa FakeDockerClient)."""
import unittest

from orchestrator.agent import NodeAgent
from orchestrator.docker_client import FakeDockerClient
from orchestrator.models import ContainerInfo, DeploymentSpec
from orchestrator.reconciler import compute_plan, reconcile_once
from orchestrator.store import Store


def C(name, image="img:1", status="running", healthy=True):
    return ContainerInfo(id=name, name=name, deployment="web",
                         image=image, status=status, healthy=healthy)


class TestComputePlan(unittest.TestCase):
    def test_equilibrio(self):
        spec = DeploymentSpec("web", "img:1", 2)
        plan = compute_plan(spec, [C("web-0"), C("web-1")])
        self.assertTrue(plan.empty())

    def test_faltan(self):
        plan = compute_plan(DeploymentSpec("web", "img:1", 3), [C("web-0")])
        self.assertEqual(plan.to_start, 2)

    def test_sobran(self):
        plan = compute_plan(DeploymentSpec("web", "img:1", 1),
                            [C("web-0"), C("web-1")])
        self.assertEqual(len(plan.to_stop), 1)

    def test_caidos_a_restart(self):
        plan = compute_plan(DeploymentSpec("web", "img:1", 2),
                            [C("web-0"), C("web-1", status="exited", healthy=False)])
        self.assertEqual(plan.to_restart, ["web-1"])
        self.assertEqual(plan.to_start, 0)  # primero revivir, no duplicar


class TestLoop(unittest.TestCase):
    def test_escala_hasta_deseado(self):
        store, docker = Store(), FakeDockerClient()
        agent = NodeAgent("n1", docker)
        store.put(DeploymentSpec("web", "img:1", 2))
        for _ in range(3):
            reconcile_once(store, agent)
        self.assertEqual(len(docker.containers), 2)

    def test_autocuracion(self):
        store, docker = Store(), FakeDockerClient()
        agent = NodeAgent("n1", docker)
        store.put(DeploymentSpec("web", "img:1", 1))
        reconcile_once(store, agent)
        cid = next(iter(docker.containers))
        docker.kill(cid)
        reconcile_once(store, agent)
        self.assertEqual(docker.containers[cid].status, "running")

    def test_rolling_una_en_una(self):
        store, docker = Store(), FakeDockerClient()
        agent = NodeAgent("n1", docker)
        store.put(DeploymentSpec("web", "img:1", 2))
        for _ in range(3):
            reconcile_once(store, agent)
        store.put(DeploymentSpec("web", "img:2", 2))
        max_old_new_mix_ok = True
        for _ in range(10):
            reconcile_once(store, agent)
            imgs = {c.image for c in docker.containers.values()}
            # Nunca 0 contenedores (sin corte) ni más de replicas+1 (solo +1 temporal)
            if len(docker.containers) == 0 or len(docker.containers) > 3:
                max_old_new_mix_ok = False
        self.assertTrue(max_old_new_mix_ok)
        self.assertTrue(all(c.image == "img:2" for c in docker.containers.values()))
        self.assertEqual(len(docker.containers), 2)


if __name__ == "__main__":
    unittest.main()
