"""Unit tests for read-only kubectl cluster inspection tools."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from k8s_investigator import k8s_tools


def test_list_contexts_and_error_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        if cmd[:3] == ["kubectl", "config", "current-context"]:
            return SimpleNamespace(returncode=0, stdout="kind-demo\n", stderr="")
        if cmd[:3] == ["kubectl", "config", "get-contexts"]:
            return SimpleNamespace(returncode=0, stdout="kind-demo\nminikube\n", stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = k8s_tools.list_k8s_contexts()
    assert res == {"current_context": "kind-demo", "contexts": ["kind-demo", "minikube"]}


def test_kubectl_missing_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_missing(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("kubectl")

    monkeypatch.setattr(subprocess, "run", raise_missing)
    res = k8s_tools.get_cluster_pods()
    assert "kubectl binary not found" in res["error"]

    def raise_timeout(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="kubectl", timeout=15)

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    res_timeout = k8s_tools.get_node_conditions()
    assert "timed out" in res_timeout["error"]


def test_get_cluster_pods_details_events_nodes_and_logs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pods_payload = {
        "items": [
            {
                "metadata": {"name": "api-0", "namespace": "prod"},
                "spec": {"nodeName": "worker-1"},
                "status": {
                    "phase": "Running",
                    "containerStatuses": [
                        {
                            "name": "api",
                            "ready": False,
                            "restartCount": 4,
                            "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                            "lastState": {"terminated": {"reason": "OOMKilled"}},
                        }
                    ],
                },
            }
        ]
    }
    pod_detail_payload = {
        "metadata": {"name": "api-0", "namespace": "prod"},
        "spec": {
            "nodeName": "worker-1",
            "containers": [
                {
                    "name": "api",
                    "image": "ghcr.io/org/api:1.2.3",
                    "resources": {"limits": {"memory": "512Mi"}},
                }
            ],
        },
        "status": {
            "phase": "Running",
            "conditions": [{"type": "Ready", "status": "False"}],
            "containerStatuses": [
                {
                    "name": "api",
                    "ready": False,
                    "restartCount": 4,
                    "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                    "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}},
                }
            ],
        },
    }
    events_payload = {
        "items": [
            {
                "metadata": {"namespace": "prod"},
                "type": "Warning",
                "reason": "BackOff",
                "involvedObject": {"kind": "Pod", "name": "api-0"},
                "count": 3,
                "lastTimestamp": "2026-12-13T10:02:10Z",
                "message": "Back-off restarting failed container",
            }
        ]
    }
    nodes_payload = {
        "items": [
            {
                "metadata": {"name": "worker-1"},
                "status": {
                    "allocatable": {"cpu": "4", "memory": "16Gi"},
                    "conditions": [
                        {"type": "Ready", "status": "True", "reason": "KubeletReady", "message": "ok"}
                    ],
                },
            }
        ]
    }

    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        assert "--context" in cmd
        assert "prod-ctx" in cmd
        if "pods" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(pods_payload), stderr="")
        if "pod" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(pod_detail_payload), stderr="")
        if "events" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(events_payload), stderr="")
        if "nodes" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(nodes_payload), stderr="")
        if "logs" in cmd:
            return SimpleNamespace(
                returncode=0,
                stdout="2026-12-13T10:01:50Z ERROR OOMKilled (exit code 137)\n",
                stderr="",
            )
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)

    pods = k8s_tools.get_cluster_pods(namespace="prod", context="prod-ctx")
    assert pods["pod_count"] == 1
    assert pods["pods"][0]["waiting_reasons"] == ["CrashLoopBackOff"]
    assert pods["pods"][0]["last_terminated_reasons"] == ["OOMKilled"]

    detail = k8s_tools.get_pod_details("api-0", namespace="prod", context="prod-ctx")
    assert detail["containers"][0]["resources"] == {"limits": {"memory": "512Mi"}}

    events = k8s_tools.get_k8s_events(namespace="prod", context="prod-ctx")
    assert events["event_count"] == 1
    assert events["events"][0]["object"] == "Pod/api-0"

    nodes = k8s_tools.get_node_conditions(context="prod-ctx")
    assert nodes["nodes"][0]["name"] == "worker-1"

    ok, raw_logs = k8s_tools.fetch_raw_pod_logs("api-0", namespace="prod", previous=True, context="prod-ctx")
    assert ok is True
    assert "OOMKilled" in raw_logs


def test_get_deployment_history_from_pod_and_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "error" in k8s_tools.get_deployment_history()

    pod_payload = {
        "metadata": {
            "name": "orders-api-rev2-xyz",
            "ownerReferences": [{"kind": "ReplicaSet", "name": "orders-api-rev2"}],
        }
    }
    rs_single_payload = {
        "metadata": {
            "name": "orders-api-rev2",
            "ownerReferences": [{"kind": "Deployment", "name": "orders-api"}],
        }
    }
    dep_payload = {
        "metadata": {"name": "orders-api", "namespace": "prod"},
        "spec": {"selector": {"matchLabels": {"app": "orders-api"}}},
    }
    rs_list_payload = {
        "items": [
            {
                "metadata": {
                    "name": "orders-api-rev1",
                    "creationTimestamp": "2026-12-13T09:00:00Z",
                    "ownerReferences": [{"kind": "Deployment", "name": "orders-api"}],
                    "annotations": {"deployment.kubernetes.io/revision": "1"},
                },
                "spec": {
                    "template": {
                        "spec": {
                            "containers": [
                                {
                                    "name": "orders-api",
                                    "image": "ghcr.io/org/orders-api:v2.4.0",
                                    "resources": {"limits": {"memory": "1Gi"}},
                                    "env": [{"name": "DB_HOST", "value": "pg"}],
                                }
                            ]
                        }
                    }
                },
                "status": {"replicas": 0, "readyReplicas": 0},
            },
            {
                "metadata": {
                    "name": "orders-api-rev2",
                    "creationTimestamp": "2026-12-13T09:55:00Z",
                    "ownerReferences": [{"kind": "Deployment", "name": "orders-api"}],
                    "annotations": {
                        "deployment.kubernetes.io/revision": "2",
                        "kubernetes.io/change-cause": "Upgrade to v2.4.1 and tune memory",
                    },
                },
                "spec": {
                    "template": {
                        "spec": {
                            "containers": [
                                {
                                    "name": "orders-api",
                                    "image": "ghcr.io/org/orders-api:v2.4.1",
                                    "resources": {"limits": {"memory": "512Mi"}},
                                    "env": [
                                        {"name": "DB_HOST", "value": "pg"},
                                        {"name": "CACHE_WARMUP", "value": "true"},
                                    ],
                                    "envFrom": [{"configMapRef": {"name": "orders-cfg"}}],
                                }
                            ]
                        }
                    }
                },
                "status": {"replicas": 1, "readyReplicas": 0},
            },
        ]
    }

    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        if cmd[:3] == ["kubectl", "get", "pod"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(pod_payload), stderr="")
        if cmd[:3] == ["kubectl", "get", "rs"] and "orders-api-rev2" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(rs_single_payload), stderr="")
        if cmd[:3] == ["kubectl", "get", "deployment"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(dep_payload), stderr="")
        if cmd[:3] == ["kubectl", "get", "rs"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(rs_list_payload), stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)

    history = k8s_tools.get_deployment_history(pod_name="orders-api-rev2-xyz", namespace="prod")
    assert history["deployment"] == "orders-api"
    assert history["total_revisions_found"] == 2
    assert [r["revision"] for r in history["revisions"]] == [2, 1]
    assert history["revisions"][0]["change_cause"] == "Upgrade to v2.4.1 and tune memory"

    changes = {c["change"]: c for c in history["changes_from_previous"]}
    assert changes["image_updated"]["previous_image"] == "ghcr.io/org/orders-api:v2.4.0"
    assert changes["image_updated"]["current_image"] == "ghcr.io/org/orders-api:v2.4.1"
    assert changes["resources_updated"]["current_resources"] == {"limits": {"memory": "512Mi"}}
    assert changes["env_keys_updated"]["added_env_keys"] == ["CACHE_WARMUP"]
    assert changes["env_from_updated"]["current_refs"] == ["configmap:orders-cfg"]


def test_get_deployment_history_non_replicaset_pod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pod_payload = {
        "metadata": {
            "name": "db-0",
            "ownerReferences": [{"kind": "StatefulSet", "name": "db"}],
        }
    }
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=json.dumps(pod_payload), stderr=""
        ),
    )

    res = k8s_tools.get_deployment_history(pod_name="db-0")
    assert "not owned by a ReplicaSet" in res["error"]


def test_get_service_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    svc_payload = {
        "items": [
            {
                "metadata": {"name": "payments-api", "namespace": "prod"},
                "spec": {
                    "type": "ClusterIP",
                    "selector": {"app": "payments-api"},
                    "ports": [{"name": "http", "port": 80, "targetPort": 8080}],
                },
            }
        ]
    }
    ep_payload = {
        "items": [
            {
                "metadata": {"name": "payments-api", "namespace": "prod"},
                "subsets": [
                    {
                        "ports": [{"port": 8080}],
                        "notReadyAddresses": [
                            {"ip": "10.244.0.9", "targetRef": {"name": "payments-api-0"}}
                        ],
                    }
                ],
            }
        ]
    }

    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        if cmd[:3] == ["kubectl", "get", "services"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(svc_payload), stderr="")
        if cmd[:3] == ["kubectl", "get", "endpoints"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(ep_payload), stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = k8s_tools.get_service_endpoints(namespace="prod")
    assert res["service_count"] == 1
    svc = res["services"][0]
    assert svc["has_ready_endpoints"] is False
    assert svc["not_ready_endpoints"][0]["pod"] == "payments-api-0"
