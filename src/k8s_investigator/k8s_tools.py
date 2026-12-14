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


def _resolve_deployment_from_pod(
    pod_name: str,
    namespace: str,
    context: str,
) -> tuple[bool, str | dict[str, Any]]:
    """Resolve the owning Deployment name for a Pod via its ReplicaSet ownerReference."""
    ok, pod_data = _run_kubectl_json(["get", "pod", pod_name, "-n", namespace], context=context)
    if not ok:
        return False, pod_data

    owners = pod_data.get("metadata", {}).get("ownerReferences") or []
    rs_owner = next((o for o in owners if o.get("kind") == "ReplicaSet"), None)
    if not rs_owner or not rs_owner.get("name"):
        owner_kinds = [f"{o.get('kind')}/{o.get('name')}" for o in owners]
        return False, {
            "error": (
                f"Pod '{pod_name}' is not owned by a ReplicaSet "
                f"(owners: {owner_kinds or ['none']})."
            )
        }

    ok_rs, rs_data = _run_kubectl_json(
        ["get", "rs", rs_owner["name"], "-n", namespace],
        context=context,
    )
    if not ok_rs:
        return False, rs_data

    rs_owners = rs_data.get("metadata", {}).get("ownerReferences") or []
    dep_owner = next((o for o in rs_owners if o.get("kind") == "Deployment"), None)
    if not dep_owner or not dep_owner.get("name"):
        return False, {
            "error": f"ReplicaSet '{rs_owner['name']}' is not owned by a Deployment."
        }
    return True, str(dep_owner["name"])


def _extract_rs_revision_entry(rs_item: dict[str, Any]) -> dict[str, Any]:
    """Extract revision number, image tags, resources, and env key names from a ReplicaSet."""
    meta = rs_item.get("metadata", {})
    annotations = meta.get("annotations") or {}
    rev_raw = annotations.get("deployment.kubernetes.io/revision")
    revision = int(rev_raw) if rev_raw and str(rev_raw).isdigit() else 0

    pod_spec = rs_item.get("spec", {}).get("template", {}).get("spec", {})
    containers = []
    for c in pod_spec.get("containers", []):
        env_names = sorted(e.get("name") for e in (c.get("env") or []) if e.get("name"))
        env_from_refs = []
        for ef in c.get("envFrom") or []:
            if "configMapRef" in ef:
                env_from_refs.append(f"configmap:{ef['configMapRef'].get('name')}")
            elif "secretRef" in ef:
                env_from_refs.append(f"secret:{ef['secretRef'].get('name')}")
        containers.append(
            {
                "name": c.get("name"),
                "image": c.get("image"),
                "resources": c.get("resources", {}),
                "env_names": env_names,
                "env_from_refs": sorted(env_from_refs),
            }
        )

    status = rs_item.get("status", {})
    return {
        "revision": revision,
        "replicaset": meta.get("name"),
        "created_at": meta.get("creationTimestamp"),
        "change_cause": annotations.get("kubernetes.io/change-cause"),
        "replicas": status.get("replicas", 0),
        "ready_replicas": status.get("readyReplicas", 0),
        "containers": containers,
    }


def _diff_revisions(latest: dict[str, Any], previous: dict[str, Any]) -> list[dict[str, Any]]:
    """Compare container images, resources, and env keys between two Deployment revisions."""
    prev_by_name = {c["name"]: c for c in previous.get("containers", [])}
    latest_by_name = {c["name"]: c for c in latest.get("containers", [])}
    diffs: list[dict[str, Any]] = []

    for cname, cur in latest_by_name.items():
        old = prev_by_name.get(cname)
        if old is None:
            diffs.append({"container": cname, "change": "container_added", "new_image": cur.get("image")})
            continue
        if cur.get("image") != old.get("image"):
            diffs.append(
                {
                    "container": cname,
                    "change": "image_updated",
                    "previous_image": old.get("image"),
                    "current_image": cur.get("image"),
                }
            )
        if cur.get("resources") != old.get("resources"):
            diffs.append(
                {
                    "container": cname,
                    "change": "resources_updated",
                    "previous_resources": old.get("resources"),
                    "current_resources": cur.get("resources"),
                }
            )
        added_env = sorted(set(cur.get("env_names", [])) - set(old.get("env_names", [])))
        removed_env = sorted(set(old.get("env_names", [])) - set(cur.get("env_names", [])))
        if added_env or removed_env:
            diffs.append(
                {
                    "container": cname,
                    "change": "env_keys_updated",
                    "added_env_keys": added_env,
                    "removed_env_keys": removed_env,
                }
            )
        if cur.get("env_from_refs") != old.get("env_from_refs"):
            diffs.append(
                {
                    "container": cname,
                    "change": "env_from_updated",
                    "previous_refs": old.get("env_from_refs"),
                    "current_refs": cur.get("env_from_refs"),
                }
            )

    for cname in sorted(set(prev_by_name) - set(latest_by_name)):
        diffs.append({"container": cname, "change": "container_removed"})

    return diffs


def get_deployment_history(
    deployment_name: str = "",
    pod_name: str = "",
    namespace: str = "default",
    max_revisions: int = 5,
    context: str = "",
) -> dict[str, Any]:
    """Inspect Deployment rollout revisions and highlight image, resource, or env changes."""
    ns = namespace or "default"
    if not deployment_name and not pod_name:
        return {"error": "Provide either deployment_name or pod_name."}

    resolved_name = deployment_name
    if not resolved_name:
        ok_dep, dep_or_err = _resolve_deployment_from_pod(pod_name, ns, context)
        if not ok_dep:
            return dep_or_err  # type: ignore[return-value]
        resolved_name = str(dep_or_err)

    ok_dep_obj, dep_data = _run_kubectl_json(
        ["get", "deployment", resolved_name, "-n", ns],
        context=context,
    )
    if not ok_dep_obj:
        return dep_data

    match_labels = dep_data.get("spec", {}).get("selector", {}).get("matchLabels") or {}
    rs_args = ["get", "rs", "-n", ns]
    if match_labels:
        selector_str = ",".join(f"{k}={v}" for k, v in sorted(match_labels.items()))
        rs_args.extend(["-l", selector_str])

    ok_rs_list, rs_list_data = _run_kubectl_json(rs_args, context=context)
    if not ok_rs_list:
        return rs_list_data

    owned_revisions: list[dict[str, Any]] = []
    for item in rs_list_data.get("items", []):
        owners = item.get("metadata", {}).get("ownerReferences") or []
        if any(o.get("kind") == "Deployment" and o.get("name") == resolved_name for o in owners):
            owned_revisions.append(_extract_rs_revision_entry(item))

    owned_revisions.sort(key=lambda r: (r["revision"], r.get("created_at") or ""), reverse=True)
    cap = max(1, min(max_revisions, 20))
    revisions = owned_revisions[:cap]

    changes_from_previous: list[dict[str, Any]] = []
    if len(revisions) >= 2:
        changes_from_previous = _diff_revisions(revisions[0], revisions[1])

    return {
        "deployment": resolved_name,
        "namespace": ns,
        "total_revisions_found": len(owned_revisions),
        "revisions": revisions,
        "changes_from_previous": changes_from_previous,
    }


def get_service_endpoints(
    service_name: str = "",
    namespace: str = "default",
    context: str = "",
) -> dict[str, Any]:
    """Inspect Kubernetes Service selectors, ports, and ready vs not-ready Endpoints."""
    ns = namespace or "default"
    svc_args = ["get", "service", service_name, "-n", ns] if service_name else ["get", "services", "-n", ns]
    ep_args = ["get", "endpoints", service_name, "-n", ns] if service_name else ["get", "endpoints", "-n", ns]

    ok_svc, svc_data = _run_kubectl_json(svc_args, context=context)
    if not ok_svc:
        return svc_data
    ok_ep, ep_data = _run_kubectl_json(ep_args, context=context)
    if not ok_ep:
        return ep_data

    svc_items = [svc_data] if service_name else svc_data.get("items", [])
    ep_items = [ep_data] if service_name else ep_data.get("items", [])
    ep_by_name = {item.get("metadata", {}).get("name"): item for item in ep_items}

    services: list[dict[str, Any]] = []
    for svc in svc_items:
        meta = svc.get("metadata", {})
        spec = svc.get("spec", {})
        name = meta.get("name")
        ep_obj = ep_by_name.get(name, {})

        ready_targets: list[dict[str, Any]] = []
        not_ready_targets: list[dict[str, Any]] = []
        for subset in ep_obj.get("subsets") or []:
            ports = [p.get("port") for p in (subset.get("ports") or [])]
            for addr in subset.get("addresses") or []:
                ref = addr.get("targetRef") or {}
                ready_targets.append(
                    {"ip": addr.get("ip"), "pod": ref.get("name"), "ports": ports}
                )
            for addr in subset.get("notReadyAddresses") or []:
                ref = addr.get("targetRef") or {}
                not_ready_targets.append(
                    {"ip": addr.get("ip"), "pod": ref.get("name"), "ports": ports}
                )

        services.append(
            {
                "name": name,
                "namespace": meta.get("namespace"),
                "type": spec.get("type"),
                "selector": spec.get("selector") or {},
                "ports": [
                    {
                        "name": p.get("name"),
                        "port": p.get("port"),
                        "target_port": p.get("targetPort"),
                    }
                    for p in (spec.get("ports") or [])
                ],
                "ready_endpoints": ready_targets,
                "not_ready_endpoints": not_ready_targets,
                "has_ready_endpoints": bool(ready_targets),
            }
        )

    return {"service_count": len(services), "services": services}
