"""Despliegue progresivo (rolling update): cambiar de imagen sin cortar el servicio.

Regla: nunca bajes el número de réplicas sanas por debajo del deseado.
Por eso se sustituye DE UNA EN UNA: arrancar 1 nueva -> esperar sana -> parar 1 vieja.
El reconciliador llama a esto un paso por tick; repetir ticks completa el rollout.
"""
from __future__ import annotations

from .agent import NodeAgent
from .models import ContainerInfo, DeploymentSpec


def rolling_step(agent: NodeAgent, spec: DeploymentSpec,
                 actual: list[ContainerInfo]) -> str:
    """Ejecuta UN paso del rolling. Devuelve descripción de lo hecho (o '').

    Precondición: hay al menos 1 contenedor con imagen vieja.
    """
    old = [c for c in actual if c.image != spec.image]
    new = [c for c in actual if c.image == spec.image]
    if not old:
        return ""

    # 1. Si ya arrancamos una nueva pero aún no está sana, esperamos (no avanzar).
    pending_new = [c for c in new if not agent.is_healthy(c)]
    if pending_new:
        return f"esperando que {pending_new[0].name} esté sana"

    # 2. Si tenemos más contenedores de los deseados (transitorio del rolling),
    #    quitamos una vieja y listo.
    if len(actual) >= spec.replicas + 1:
        victim = sorted(old, key=lambda c: c.name)[0]
        agent.stop(victim.id)
        return f"rolling: parada {victim.name} ({victim.image})"

    # 3. Si aún hay hueco, arrancamos una nueva de la imagen deseada.
    #    Permitimos +1 temporal por encima de replicas para no cortar servicio.
    if len(actual) <= spec.replicas:
        idx = agent.next_free_index(actual, spec.name)
        c = agent.start_one(spec, idx)
        # En el fake el contenedor nace sano; con Docker real el próximo tick
        # lo verá sano tras el healthcheck y entonces parará una vieja.
        return f"rolling: arrancada {c.name} ({spec.image})"

    # 4. Caso raro: estamos por encima pero sin margen claro -> quita una vieja.
    victim = sorted(old, key=lambda c: c.name)[0]
    agent.stop(victim.id)
    return f"rolling: parada {victim.name} ({victim.image})"
