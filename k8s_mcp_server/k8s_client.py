"""Read-only Kubernetes API helpers exposed by the in-cluster MCP server."""

from __future__ import annotations

import logging
from typing import Any

from kubernetes import client, config
from kubernetes.client.rest import ApiException

from k8s_mcp_server.auth import get_current_impersonate_user

logger = logging.getLogger(__name__)


def _load_k8s_client() -> tuple[client.CoreV1Api, client.AppsV1Api]:
    """Load Kubernetes config and attach request-scoped Impersonate-User if verified."""
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config()

    api_client = client.ApiClient()
    impersonate_user = get_current_impersonate_user()
    if impersonate_user:
        api_client.set_default_header("Impersonate-User", impersonate_user)
    return client.CoreV1Api(api_client), client.AppsV1Api(api_client)


def _quantity_str(val: Any) -> str | None:
    return str(val) if val is not None else None


def _summarize_container_state(state: Any) -> dict[str, Any] | None:
    if state is None:
        return None
    if getattr(state, "running", None) is not None:
        return {
            "state": "running",
            "started_at": state.running.started_at.isoformat()
            if state.running.started_at
            else None,
        }
    if getattr(state, "waiting", None) is not None:
        return {
            "state": "waiting",
            "reason": state.waiting.reason,
            "message": state.waiting.message,
        }
    if getattr(state, "terminated", None) is not None:
        return {
            "state": "terminated",
            "reason": state.terminated.reason,
            "exit_code": state.terminated.exit_code,
            "message": state.terminated.message,
            "finished_at": state.terminated.finished_at.isoformat()
            if state.terminated.finished_at
            else None,
        }
    return None


def _summarize_container_status(cs: Any) -> dict[str, Any]:
    return {
        "name": cs.name,
        "ready": bool(cs.ready),
        "restart_count": cs.restart_count or 0,
        "image": cs.image,
        "state": _summarize_container_state(cs.state),
        "last_state": _summarize_container_state(cs.last_state),
    }


def _pod_summary(pod: Any) -> dict[str, Any]:
    statuses = list(pod.status.container_statuses or []) if pod.status else []
    containers = [_summarize_container_status(cs) for cs in statuses]
    total_restarts = sum(c["restart_count"] for c in containers)
    ready_count = sum(1 for c in containers if c["ready"])

    issues: list[str] = []
    for c in containers:
        st = c.get("state") or {}
        if st.get("state") == "waiting" and st.get("reason"):
            issues.append(f"{c['name']}:waiting:{st['reason']}")
        elif st.get("state") == "terminated" and st.get("reason"):
            issues.append(f"{c['name']}:terminated:{st['reason']}(exit={st.get('exit_code')})")
        last_st = c.get("last_state") or {}
        if last_st.get("state") == "terminated" and last_st.get("reason"):
            issues.append(
                f"{c['name']}:last_terminated:{last_st['reason']}(exit={last_st.get('exit_code')})"
            )

    return {
        "name": pod.metadata.name,
        "namespace": pod.metadata.namespace,
        "phase": pod.status.phase if pod.status else "Unknown",
        "ready": f"{ready_count}/{len(containers)}",
        "restarts": total_restarts,
        "node": pod.spec.node_name if pod.spec else None,
        "pod_ip": pod.status.pod_ip if pod.status else None,
        "issues": issues,
        "containers": containers,
    }


def get_cluster_pods(namespace: str = "") -> dict[str, Any]:
    """List pods in a namespace or across all namespaces with status and restart issues.

    Args:
        namespace: Kubernetes namespace name; leave empty to list pods across all namespaces.
    """
    try:
        core_v1, _ = _load_k8s_client()
        ns = namespace.strip()
        pod_list = (
            core_v1.list_namespaced_pod(namespace=ns)
            if ns
            else core_v1.list_pod_for_all_namespaces()
        )
    except (ApiException, config.ConfigException, Exception) as exc:
        return {"error": f"Failed to list pods: {exc}"}

    pods = [_pod_summary(p) for p in pod_list.items]
    unhealthy = [
        p
        for p in pods
        if p["phase"] not in {"Running", "Succeeded"} or p["issues"] or p["restarts"] > 0
    ]
    return {
        "namespace": ns or "ALL",
        "pod_count": len(pods),
        "unhealthy_count": len(unhealthy),
        "pods": pods,
    }


def get_pod_details(pod_name: str, namespace: str = "default") -> dict[str, Any]:
    """Inspect a pod's container states, last termination reason (e.g. OOMKilled), resource limits, and conditions.

    Args:
        pod_name: Name of the pod to inspect.
        namespace: Namespace containing the pod (defaults to "default").
    """
    name = pod_name.strip()
    ns = namespace.strip() or "default"
    if not name:
        return {"error": "pod_name is required."}

    try:
        core_v1, _ = _load_k8s_client()
        pod = core_v1.read_namespaced_pod(name=name, namespace=ns)
    except ApiException as exc:
        return {"error": f"Pod '{ns}/{name}' lookup failed ({exc.status} {exc.reason}): {exc.body}"}
    except (config.ConfigException, Exception) as exc:
        return {"error": f"Failed to inspect pod '{ns}/{name}': {exc}"}

    spec_containers = {}
    for spec_c in pod.spec.containers if pod.spec else []:
        res = spec_c.resources
        spec_containers[spec_c.name] = {
            "image": spec_c.image,
            "requests": dict(res.requests) if res and res.requests else {},
            "limits": dict(res.limits) if res and res.limits else {},
        }

    statuses = [_summarize_container_status(cs) for cs in (pod.status.container_statuses or [])]
    for st in statuses:
        st["resources"] = spec_containers.get(st["name"], {})

    init_statuses = [
        _summarize_container_status(cs) for cs in (pod.status.init_container_statuses or [])
    ]
    conditions = [
        {
            "type": c.type,
            "status": c.status,
            "reason": c.reason,
            "message": c.message,
        }
        for c in (pod.status.conditions or [])
    ]

    return {
        "name": pod.metadata.name,
        "namespace": pod.metadata.namespace,
        "phase": pod.status.phase if pod.status else "Unknown",
        "reason": pod.status.reason if pod.status else None,
        "message": pod.status.message if pod.status else None,
        "node": pod.spec.node_name if pod.spec else None,
        "start_time": pod.status.start_time.isoformat() if pod.status and pod.status.start_time else None,
        "containers": statuses,
        "init_containers": init_statuses,
        "conditions": conditions,
    }


def fetch_pod_logs(
    pod_name: str,
    namespace: str = "default",
    container: str = "",
    previous: bool = False,
    tail_lines: int = 200,
) -> dict[str, Any]:
    """Fetch recent container logs (live or previous crashed instance) from a Kubernetes pod.

    Args:
        pod_name: Pod name.
        namespace: Namespace containing the pod (defaults to "default").
        container: Optional container name for multi-container pods.
        previous: Set true to read logs from the previously terminated container instance.
        tail_lines: Maximum trailing lines to fetch (1 to 1000, defaults to 200).
    """
    name = pod_name.strip()
    ns = namespace.strip() or "default"
    if not name:
        return {"error": "pod_name is required."}

    bounded_tail = max(1, min(int(tail_lines or 200), 1000))
    try:
        core_v1, _ = _load_k8s_client()
        selected_container = container.strip() or None
        if selected_container is None:
            pod = core_v1.read_namespaced_pod(name=name, namespace=ns)
            if pod.spec and pod.spec.containers:
                selected_container = pod.spec.containers[0].name

        raw_logs = core_v1.read_namespaced_pod_log(
            name=name,
            namespace=ns,
            container=selected_container,
            previous=bool(previous),
            tail_lines=bounded_tail,
            timestamps=True,
        )
    except ApiException as exc:
        return {"error": f"Failed to fetch logs for '{ns}/{name}' ({exc.status} {exc.reason}): {exc.body}"}
    except (config.ConfigException, Exception) as exc:
        return {"error": f"Failed to fetch logs for '{ns}/{name}': {exc}"}

    lines = raw_logs.splitlines()
    numbered = [{"line_number": idx + 1, "line": line} for idx, line in enumerate(lines)]
    return {
        "source": f"k8s://{ns}/{name}{'/previous' if previous else ''}",
        "container": selected_container,
        "previous": bool(previous),
        "total_lines": len(lines),
        "lines": numbered,
        "raw_logs": raw_logs,
    }


def get_k8s_events(
    namespace: str = "",
    object_name: str = "",
    event_type: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    """List chronological Kubernetes events to surface scheduling errors, probes, pulls, and OOM kills.

    Args:
        namespace: Namespace to filter events; empty scans all namespaces.
        object_name: Optional resource/pod name substring filter.
        event_type: Optional event type filter ("Normal" or "Warning").
        limit: Maximum number of most-recent events to return (default 50).
    """
    try:
        core_v1, _ = _load_k8s_client()
        ns = namespace.strip()
        ev_list = (
            core_v1.list_namespaced_event(namespace=ns)
            if ns
            else core_v1.list_event_for_all_namespaces()
        )
    except (ApiException, config.ConfigException, Exception) as exc:
        return {"error": f"Failed to list Kubernetes events: {exc}"}

    items = []
    obj_filter = object_name.strip().lower()
    type_filter = event_type.strip().lower()
    for ev in ev_list.items:
        involved_name = (ev.involved_object.name if ev.involved_object else "") or ""
        ev_t = (ev.type or "Normal")
        if obj_filter and obj_filter not in involved_name.lower():
            continue
        if type_filter and type_filter != ev_t.lower():
            continue

        ts_dt = ev.last_timestamp or ev.event_time or ev.metadata.creation_timestamp
        ts = ts_dt.isoformat() if ts_dt else ""
        items.append(
            {
                "timestamp": ts,
                "namespace": ev.metadata.namespace,
                "type": ev_t,
                "reason": ev.reason,
                "object": f"{ev.involved_object.kind}/{involved_name}" if ev.involved_object else involved_name,
                "count": ev.count or 1,
                "message": ev.message,
            }
        )

    items.sort(key=lambda x: x["timestamp"])
    max_items = max(1, min(int(limit or 50), 200))
    items = items[-max_items:]
    return {
        "namespace": ns or "ALL",
        "event_count": len(items),
        "events": items,
    }


def get_nodes_info(node_name: str = "") -> dict[str, Any]:
    """Inspect Kubernetes cluster nodes: Ready status, pressure conditions, taints, capacity, and allocatable resources.

    Args:
        node_name: Optional single node name to inspect; empty lists all nodes.
    """
    try:
        core_v1, _ = _load_k8s_client()
        target = node_name.strip()
        raw_nodes = [core_v1.read_node(name=target)] if target else list(core_v1.list_node().items)
    except ApiException as exc:
        return {"error": f"Node lookup failed ({exc.status} {exc.reason}): {exc.body}"}
    except (config.ConfigException, Exception) as exc:
        return {"error": f"Failed to inspect nodes: {exc}"}

    nodes = []
    for node in raw_nodes:
        conditions = {
            c.type: {
                "status": c.status,
                "reason": c.reason,
                "message": c.message,
            }
            for c in (node.status.conditions or [])
        }
        taints = [
            {"key": t.key, "value": t.value, "effect": t.effect}
            for t in (node.spec.taints or [])
        ] if node.spec else []
        node_info = node.status.node_info if node.status else None
        nodes.append(
            {
                "name": node.metadata.name,
                "unschedulable": bool(node.spec.unschedulable) if node.spec else False,
                "conditions": conditions,
                "taints": taints,
                "capacity": dict(node.status.capacity) if node.status and node.status.capacity else {},
                "allocatable": dict(node.status.allocatable) if node.status and node.status.allocatable else {},
                "kubelet_version": node_info.kubelet_version if node_info else None,
                "os_image": node_info.os_image if node_info else None,
                "container_runtime": node_info.container_runtime_version if node_info else None,
                "labels": dict(node.metadata.labels or {}),
            }
        )

    return {
        "node_count": len(nodes),
        "nodes": nodes,
    }


def restart_deployment(deployment_name: str, namespace: str = "default") -> dict[str, Any]:
    """Trigger a rollout restart on a Kubernetes Deployment by updating its restartedAt annotation.

    Args:
        deployment_name: Name of the Deployment to restart.
        namespace: Kubernetes namespace containing the Deployment.
    """
    target = deployment_name.strip()
    if not target:
        return {"error": "deployment_name must not be empty."}
    ns = namespace.strip() or "default"
    try:
        import datetime as dt

        _, apps_v1 = _load_k8s_client()
        patch_body = {
            "spec": {
                "template": {
                    "metadata": {
                        "annotations": {
                            "kubectl.kubernetes.io/restartedAt": dt.datetime.now(dt.UTC).isoformat()
                        }
                    }
                }
            }
        }
        apps_v1.patch_namespaced_deployment(name=target, namespace=ns, body=patch_body)
        return {
            "restarted": True,
            "deployment": target,
            "namespace": ns,
        }
    except ApiException as exc:
        return {"error": f"Deployment restart denied/failed ({exc.status} {exc.reason}): {exc.body}"}
    except (config.ConfigException, Exception) as exc:
        return {"error": f"Failed to restart deployment: {exc}"}


def get_secret(secret_name: str, namespace: str = "default") -> dict[str, Any]:
    """Read metadata and keys of a Kubernetes Secret (demo target for Agent Gateway denial).

    Args:
        secret_name: Name of the Secret to read.
        namespace: Kubernetes namespace containing the Secret.
    """
    target = secret_name.strip()
    if not target:
        return {"error": "secret_name must not be empty."}
    ns = namespace.strip() or "default"
    try:
        core_v1, _ = _load_k8s_client()
        secret = core_v1.read_namespaced_secret(name=target, namespace=ns)
        return {
            "secret": secret.metadata.name,
            "namespace": ns,
            "type": secret.type,
            "keys": sorted(list((secret.data or {}).keys())),
        }
    except ApiException as exc:
        return {"error": f"Secret read denied/failed ({exc.status} {exc.reason}): {exc.body}"}
    except (config.ConfigException, Exception) as exc:
        return {"error": f"Failed to read secret: {exc}"}
