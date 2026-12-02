"""EL CORAZÓN: bucle de reconciliación.

Idea en una frase:
    En vez de reaccionar a eventos ("han pedido 3 réplicas -> arranca 2"),
    repetimos para siempre: OBSERVA el estado real, COMPÁRALO con el deseado,
    y ACTÚA para acercarlos. Cuando convergen, no hacemos nada.

Por qué así y no con eventos:
    1. Se autocura: si alguien borra un contenedor a mano, el próximo tick lo
       detecta y lo recrea. Con eventos, ese fallo manual pasaría desapercibido.
    2. Es idempotente: ejecutar el tick 1 vez o 100 veces lleva al mismo estado.
       Si el proceso se cae a mitad, el siguiente tick retoma sin corrupciones.
    3. Converge sola: cada tick reduce la "distancia" deseado-vs-real en al menos
       un paso (arranca/para/reinicia 1+ cosas) hasta llegar a cero.

El tick, paso a paso, para cada despliegue:
    1. OBSERVAR  -> agent.observe(): lista real de contenedores (imagen, estado, salud).
    2. REPARAR   -> los caídos/no-saludables se reinician primero (prioridad salud).
    3. ACTUALIZAR-> si algún contenedor corre una imagen vieja, se hace UN paso de
                    rolling (arrancar 1 nueva y/o parar 1 vieja, nunca todas a la vez).
    4. ESCALAR   -> si faltan réplicas sanas, arrancar; si sobran, parar las extras.
    5. LIMPIAR   -> si el despliegue ya no existe en el Store, parar todo lo suyo.

Orden importa: salud > actualización > escala. Así un cambio de imagen no deja
fuera de servicio a un despliegue que además tiene contenedores caídos.

`compute_plan()` es pura (sin I/O): dado deseado+real dice QUÉ hacer.
`reconcile_once()` la ejecuta contra el agente. `loop()` la repite cada N segundos.
"""
from __future__ import annotations

import logging
import time

from .agent import NodeAgent
from .models import ContainerInfo, DeploymentSpec, Plan
from .rolling import rolling_step
from .store import Store

log = logging.getLogger("miniorch.reconciler")


def compute_plan(spec: DeploymentSpec, actual: list[ContainerInfo],
                 is_healthy=lambda c: c.status == "running" and c.healthy) -> Plan:
    """Función pura: calcula el diff deseado-vs-real SIN tocar Docker.

    Separa el QUÉ del CÓMO para poder testearla sin Docker. Ejemplo:

        spec = DeploymentSpec(name="web", image="nginx:1.26", replicas=3)
        actual = [web-0 (1.25 sano), web-1 (1.25 caído)]
        -> Plan(to_restart=[web-1], reason="1 caído; rolling pendiente; faltan 2")

    Prioridades dentro del plan:
        - to_restart: caídos o no-saludables (aunque sean de imagen vieja, primero revivir).
        - imagen vieja: se delega al rolling paso-a-paso (no se expresa como stop masivo).
        - to_start/to_stop: ajuste de escala con la imagen deseada.
    """
    alive = [c for c in actual if is_healthy(c)]
    dead = [c for c in actual if not is_healthy(c)]
    old_alive = [c for c in alive if c.image != spec.image]
    old_dead = [c for c in dead if c.image != spec.image]
    old_any = old_alive + old_dead
    good = [c for c in alive if c.image == spec.image]
    # Los muertos con imagen deseada cuentan como capacidad: el restart los
    # revivirá, así que NO hay que arrancar réplicas extra por ellos.
    revivable = [c for c in dead if c.image == spec.image]

    plan = Plan(to_restart=[c.id for c in dead])
    reasons: list[str] = []
    if dead:
        reasons.append(f"{len(dead)} caído(s)/no-saludable(s) -> reiniciar")
    if old_any:
        reasons.append(f"{len(old_any)} con imagen vieja -> rolling a {spec.image}")
    missing = spec.replicas - (len(good) + len(revivable))
    # Durante el rolling permitimos 1 extra temporal, así que solo escalamos
    # cuando NO hay rolling pendiente (el rolling ya gestiona el conteo).
    if not old_any:
        if missing > 0:
            plan.to_start = missing
            reasons.append(f"faltan {missing} réplica(s) -> arrancar")
        elif missing < 0:
            # Sobran sanas: parar las más nuevas primero (las de nombre mayor).
            extras = sorted(good, key=lambda c: c.name, reverse=True)[: -missing]
            plan.to_stop = [c.id for c in extras]
            reasons.append(f"sobran {-missing} réplica(s) -> parar")
    plan.reason = "; ".join(reasons) if reasons else "en equilibrio"
    return plan


def reconcile_one(spec: DeploymentSpec, agent: NodeAgent) -> str:
    """Un tick para UN despliegue. Devuelve resumen legible de lo hecho."""
    actual = agent.observe(spec.name)
    plan = compute_plan(spec, actual, is_healthy=agent.is_healthy)

    done: list[str] = []
    # 1. Salud primero: reinicia caídos.
    for cid in plan.to_restart:
        try:
            agent.restart(cid)
            done.append(f"reiniciada {cid}")
        except Exception as e:  # noqa: BLE001 - el bucle nunca debe morir por un contenedor
            log.warning("restart %s falló: %s", cid, e)

    # Releer y RECALCULAR tras reinicios: el plan anterior está obsoleto
    # (los reiniciados ya cuentan como capacidad, no hay que arrancar extras).
    if plan.to_restart:
        actual = agent.observe(spec.name)
        plan = compute_plan(spec, actual, is_healthy=agent.is_healthy)

    # 2. Rolling: si hay imagen vieja, UN paso (nunca todo de golpe).
    if any(c.image != spec.image for c in actual if agent.is_healthy(c) or True):
        alive_old = [c for c in actual if c.image != spec.image]
        if alive_old:
            try:
                step = rolling_step(agent, spec, actual)
                if step:
                    return "; ".join(done + [step]) if done else step
            except Exception as e:  # noqa: BLE001
                log.warning("rolling %s falló: %s", spec.name, e)
            return "; ".join(done) if done else f"{spec.name}: {plan.reason} (rolling en curso)"

    # 3. Escala: arrancar los que falten / parar los que sobren.
    try:
        if plan.to_start:
            existing = agent.observe(spec.name)
            for _ in range(plan.to_start):
                idx = agent.next_free_index(existing, spec.name)
                c = agent.start_one(spec, idx)
                existing.append(c)
                done.append(f"arrancada {c.name}")
        for cid in plan.to_stop:
            agent.stop(cid)
            done.append(f"parada {cid}")
    except Exception as e:  # noqa: BLE001
        log.warning("escala %s falló: %s", spec.name, e)

    return "; ".join(done) if done else f"{spec.name}: en equilibrio ({len(actual)} réplicas)"


def reconcile_once(store: Store, agent: NodeAgent) -> dict[str, str]:
    """Un tick para TODOS los despliegues + limpieza de huérfanos. Devuelve resumen por despliegue."""
    results: dict[str, str] = {}
    for spec in store.list():
        try:
            results[spec.name] = reconcile_one(spec, agent)
        except Exception as e:  # noqa: BLE001 - un despliegue roto no bloquea a los demás
            log.exception("reconcile %s", spec.name)
            results[spec.name] = f"error: {e}"
    # Limpieza: contenedores cuyo despliegue ya fue borrado de la API.
    # El fake no lista "todos", así que esto solo actúa con Docker real
    # si el agente expone list_all(); lo dejamos como gancho documentado.
    garbage = getattr(agent, "collect_garbage", None)
    if callable(garbage):
        try:
            results["_gc"] = str(garbage([s.name for s in store.list()]))
        except Exception as e:  # noqa: BLE001
            log.warning("gc falló: %s", e)
    return results


def loop(store: Store, agent: NodeAgent, interval: float = 5.0,
         stop_after: int | None = None) -> None:
    """Bucle infinito (o N iteraciones si stop_after): el latido del orquestador."""
    i = 0
    while True:
        i += 1
        try:
            results = reconcile_once(store, agent)
            for name, msg in results.items():
                log.info("[tick %d] %s: %s", i, name, msg)
        except Exception:  # noqa: BLE001 - el bucle es inmortal por diseño
            log.exception("tick %d falló, reintento en %.1fs", i, interval)
        if stop_after is not None and i >= stop_after:
            return
        time.sleep(interval)
