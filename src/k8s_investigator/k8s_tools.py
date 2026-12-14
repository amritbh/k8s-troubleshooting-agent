"""Read-only Kubernetes cluster inspection tools wrapping `kubectl`."""

from __future__ import annotations

import json
import subprocess
from typing import Any

_DEFAULT_TIMEOUT_SECONDS = 15


def _run_kubectl(
    args: list[str],
    context: str = "",
    timeout: int = _DEFAULT_TIMEOUT_SECONDS,
) -> tuple[bool, str]:
    """Execute a read-only kubectl command and return (ok, stdout_or_error)."""
    cmd = ["kubectl"]
    if context:
        cmd.extend(["--context", context])
    cmd.extend(args)

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return False, "kubectl binary not found in PATH."
    except subprocess.TimeoutExpired:
        return False, f"kubectl command timed out after {timeout}s: {' '.join(cmd)}"

    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        return False, err
    return True, proc.stdout


def _run_kubectl_json(
    args: list[str],
    context: str = "",
    timeout: int = _DEFAULT_TIMEOUT_SECONDS,
) -> tuple[bool, dict[str, Any]]:
    ok, output = _run_kubectl([*args, "-o", "json"], context=context, timeout=timeout)
    if not ok:
        return False, {"error": output}
    try:
        data = json.loads(output)
    except json.JSONDecodeError as exc:
        return False, {"error": f"Failed to parse kubectl JSON output: {exc}"}
    return True, data


def list_k8s_contexts() -> dict[str, Any]:
    """List available kubeconfig contexts and identify the current active context."""
    ok_current, current_out = _run_kubectl(["config", "current-context"])
    ok_all, all_out = _run_kubectl(["config", "get-contexts", "-o", "name"])
    if not ok_all:
        return {"error": all_out}
    contexts = [line.strip() for line in all_out.splitlines() if line.strip()]
    return {
        "current_context": current_out.strip() if ok_current else None,
        "contexts": contexts,
    }


def get_cluster_pods(
    namespace: str = "default",
    all_namespaces: bool = False,
    label_selector: str = "",
    context: str = "",
) -> dict[str, Any]:
    """List pods in a namespace (or all namespaces) with status, restarts, and node info."""
    args = ["get", "pods"]
    if all_namespaces:
        args.append("--all-namespaces")
    else:
        args.extend(["-n", namespace or "default"])
    if label_selector:
        args.extend(["-l", label_selector])

    ok, data = _run_kubectl_json(args, context=context)
    if not ok:
        return data

    pods_summary: list[dict[str, Any]] = []
    for item in data.get("items", []):
        meta = item.get("metadata", {})
        spec = item.get("spec", {})
        status = item.get("status", {})
        c_statuses = status.get("containerStatuses") or []
        restarts = sum(int(cs.get("restartCount", 0)) for cs in c_statuses)
        ready_count = sum(1 for cs in c_statuses if cs.get("ready"))
        waiting_reasons = [
            cs.get("state", {}).get("waiting", {}).get("reason")
            for cs in c_statuses
            if cs.get("state", {}).get("waiting", {}).get("reason")
        ]
        terminated_reasons = [
            cs.get("lastState", {}).get("terminated", {}).get("reason")
            for cs in c_statuses
            if cs.get("lastState", {}).get("terminated", {}).get("reason")
        ]
        pods_summary.append(
            {
                "name": meta.get("name"),
                "namespace": meta.get("namespace"),
                "phase": status.get("phase"),
                "ready": f"{ready_count}/{len(c_statuses)}",
                "restarts": restarts,
                "node": spec.get("nodeName"),
                "waiting_reasons": waiting_reasons,
                "last_terminated_reasons": terminated_reasons,
            }
        )

    return {"pod_count": len(pods_summary), "pods": pods_summary}


def get_pod_details(
    pod_name: str,
    namespace: str = "default",
    context: str = "",
) -> dict[str, Any]:
    """Inspect a specific pod's conditions, container states, exit codes, and resource limits."""
    ok, data = _run_kubectl_json(
        ["get", "pod", pod_name, "-n", namespace or "default"],
        context=context,
    )
    if not ok:
        return data

    meta = data.get("metadata", {})
    spec = data.get("spec", {})
    status = data.get("status", {})

    spec_containers = {c.get("name"): c for c in spec.get("containers", [])}
    containers_detail: list[dict[str, Any]] = []
    for cs in status.get("containerStatuses") or []:
        cname = cs.get("name")
        c_spec = spec_containers.get(cname, {})
        containers_detail.append(
            {
                "name": cname,
                "image": c_spec.get("image") or cs.get("image"),
                "ready": cs.get("ready"),
                "restart_count": cs.get("restartCount", 0),
                "resources": c_spec.get("resources", {}),
                "state": cs.get("state", {}),
                "last_state": cs.get("lastState", {}),
            }
        )

    return {
        "name": meta.get("name"),
        "namespace": meta.get("namespace"),
        "node": spec.get("nodeName"),
        "phase": status.get("phase"),
        "reason": status.get("reason"),
        "message": status.get("message"),
        "conditions": status.get("conditions", []),
        "containers": containers_detail,
    }


def get_k8s_events(
    namespace: str = "default",
    all_namespaces: bool = False,
    field_selector: str = "",
    limit: int = 30,
    context: str = "",
) -> dict[str, Any]:
    """Fetch recent Kubernetes events sorted chronologically."""
    args = ["get", "events", "--sort-by=.lastTimestamp"]
    if all_namespaces:
        args.append("--all-namespaces")
    else:
        args.extend(["-n", namespace or "default"])
    if field_selector:
        args.extend(["--field-selector", field_selector])

    ok, data = _run_kubectl_json(args, context=context)
    if not ok:
        return data

    cap = max(1, min(limit, 100))
    items = data.get("items", [])[-cap:]
    events = [
        {
            "namespace": ev.get("metadata", {}).get("namespace"),
            "type": ev.get("type"),
            "reason": ev.get("reason"),
            "object": (
                f"{ev.get('involvedObject', {}).get('kind', '')}/"
                f"{ev.get('involvedObject', {}).get('name', '')}"
            ),
            "count": ev.get("count"),
            "last_timestamp": ev.get("lastTimestamp") or ev.get("eventTime"),
            "message": ev.get("message"),
        }
        for ev in items
    ]
    return {"event_count": len(events), "events": events}


def get_node_conditions(
    node_name: str = "",
    context: str = "",
) -> dict[str, Any]:
    """Inspect Kubernetes node health conditions (Ready, MemoryPressure, DiskPressure, PIDPressure)."""
    args = ["get", "node", node_name] if node_name else ["get", "nodes"]
    ok, data = _run_kubectl_json(args, context=context)
    if not ok:
        return data

    items = [data] if node_name else data.get("items", [])
    nodes: list[dict[str, Any]] = []
    for node in items:
        meta = node.get("metadata", {})
        status = node.get("status", {})
        conditions = [
            {
                "type": c.get("type"),
                "status": c.get("status"),
                "reason": c.get("reason"),
                "message": c.get("message"),
            }
            for c in status.get("conditions", [])
        ]
        nodes.append(
            {
                "name": meta.get("name"),
                "allocatable": status.get("allocatable", {}),
                "conditions": conditions,
            }
        )
    return {"node_count": len(nodes), "nodes": nodes}


def fetch_raw_pod_logs(
    pod_name: str,
    namespace: str = "default",
    container: str = "",
    previous: bool = False,
    tail_lines: int = 200,
    context: str = "",
) -> tuple[bool, str]:
    """Fetch pod container logs via `kubectl logs --timestamps`."""
    ns = namespace or "default"
    tail = max(1, min(tail_lines, 2000))
    args = ["logs", pod_name, "-n", ns, "--timestamps", f"--tail={tail}"]
    if container:
        args.extend(["-c", container])
    if previous:
        args.append("--previous")
    return _run_kubectl(args, context=context)
