# In-cluster read-only Kubernetes MCP server + Secret Manager bearer token

resource "random_password" "mcp_auth_token" {
  length  = 40
  special = false
}

resource "google_secret_manager_secret" "mcp_auth_token" {
  secret_id = "k8s-mcp-auth-token"
  project   = var.project_id

  replication {
    auto {}
  }

  depends_on = [resource.google_project_service.services]
}

resource "google_secret_manager_secret_version" "mcp_auth_token" {
  secret      = google_secret_manager_secret.mcp_auth_token.id
  secret_data = random_password.mcp_auth_token.result
}

resource "google_secret_manager_secret_iam_member" "re_mcp_token_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.mcp_auth_token.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:service-${data.google_project.project.number}@gcp-sa-aiplatform-re.iam.gserviceaccount.com"

  depends_on = [google_project_service_identity.vertex_sa]
}

resource "kubernetes_namespace_v1" "mcp" {
  metadata {
    name = "k8s-mcp"
  }
  depends_on = [google_container_cluster.app]
}

resource "kubernetes_service_account_v1" "mcp" {
  metadata {
    name      = "k8s-mcp-server"
    namespace = kubernetes_namespace_v1.mcp.metadata[0].name
  }
}

resource "kubernetes_cluster_role_v1" "mcp_readonly" {
  metadata {
    name = "k8s-mcp-readonly"
  }

  rule {
    api_groups = [""]
    resources  = ["pods", "pods/log", "pods/status", "events", "nodes", "namespaces", "services", "endpoints"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["apps"]
    resources  = ["deployments", "replicasets", "statefulsets", "daemonsets"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["discovery.k8s.io"]
    resources  = ["endpointslices"]
    verbs      = ["get", "list", "watch"]
  }
}

resource "kubernetes_cluster_role_binding_v1" "mcp_readonly" {
  metadata {
    name = "k8s-mcp-readonly"
  }

  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "ClusterRole"
    name      = kubernetes_cluster_role_v1.mcp_readonly.metadata[0].name
  }

  dynamic "subject" {
    for_each = length(var.agent_spiffe_ids) == 0 ? [1] : []
    content {
      kind      = "ServiceAccount"
      name      = kubernetes_service_account_v1.mcp.metadata[0].name
      namespace = kubernetes_namespace_v1.mcp.metadata[0].name
    }
  }

  dynamic "subject" {
    for_each = var.agent_spiffe_ids
    content {
      kind      = "User"
      name      = subject.value
      api_group = "rbac.authorization.k8s.io"
    }
  }
}

resource "kubernetes_cluster_role_v1" "mcp_impersonator" {
  count = length(var.agent_spiffe_ids) > 0 ? 1 : 0

  metadata {
    name = "k8s-mcp-impersonator"
  }

  rule {
    api_groups     = [""]
    resources      = ["users"]
    verbs          = ["impersonate"]
    resource_names = var.agent_spiffe_ids
  }
}

resource "kubernetes_cluster_role_binding_v1" "mcp_impersonator" {
  count = length(var.agent_spiffe_ids) > 0 ? 1 : 0

  metadata {
    name = "k8s-mcp-impersonator"
  }

  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "ClusterRole"
    name      = kubernetes_cluster_role_v1.mcp_impersonator[0].metadata[0].name
  }

  subject {
    kind      = "ServiceAccount"
    name      = kubernetes_service_account_v1.mcp.metadata[0].name
    namespace = kubernetes_namespace_v1.mcp.metadata[0].name
  }
}

resource "kubernetes_secret_v1" "mcp_auth" {
  metadata {
    name      = "k8s-mcp-auth"
    namespace = kubernetes_namespace_v1.mcp.metadata[0].name
  }

  data = {
    MCP_AUTH_TOKEN = random_password.mcp_auth_token.result
  }
}

resource "kubernetes_service_v1" "mcp" {
  metadata {
    name      = "k8s-mcp-server"
    namespace = kubernetes_namespace_v1.mcp.metadata[0].name
    labels = {
      app = "k8s-mcp-server"
    }
  }

  spec {
    type                        = "LoadBalancer"
    load_balancer_source_ranges = length(var.mcp_server_source_ranges) > 0 ? var.mcp_server_source_ranges : null
    port {
      port        = 8080
      target_port = 8080
      protocol    = "TCP"
    }
    selector = {
      app = "k8s-mcp-server"
    }
  }
}

resource "kubernetes_deployment_v1" "mcp" {
  metadata {
    name      = "k8s-mcp-server"
    namespace = kubernetes_namespace_v1.mcp.metadata[0].name
    labels = {
      app = "k8s-mcp-server"
    }
  }

  spec {
    replicas = 1

    selector {
      match_labels = {
        app = "k8s-mcp-server"
      }
    }

    template {
      metadata {
        labels = {
          app = "k8s-mcp-server"
        }
      }

      spec {
        service_account_name = kubernetes_service_account_v1.mcp.metadata[0].name

        container {
          name  = "k8s-mcp-server"
          image = "${var.region}-docker.pkg.dev/${var.project_id}/${var.project_name}/k8s-mcp-server:latest"

          port {
            container_port = 8080
            protocol       = "TCP"
          }

          env {
            name  = "PORT"
            value = "8080"
          }

          env {
            name  = "ALLOWED_AGENT_SPIFFE_IDS"
            value = join(",", var.agent_spiffe_ids)
          }

          env {
            name  = "MCP_OIDC_AUDIENCES"
            value = join(",", var.mcp_oidc_audiences)
          }

          env {
            name = "MCP_AUTH_TOKEN"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.mcp_auth.metadata[0].name
                key  = "MCP_AUTH_TOKEN"
              }
            }
          }

          resources {
            requests = {
              cpu    = "500m"
              memory = "1Gi"
            }
            limits = {
              cpu    = "1"
              memory = "2Gi"
            }
          }

          startup_probe {
            http_get {
              path = "/healthz"
              port = 8080
            }
            initial_delay_seconds = 5
            period_seconds        = 5
            failure_threshold     = 12
          }

          readiness_probe {
            http_get {
              path = "/healthz"
              port = 8080
            }
            initial_delay_seconds = 5
            period_seconds        = 10
          }

          liveness_probe {
            http_get {
              path = "/healthz"
              port = 8080
            }
            initial_delay_seconds = 10
            period_seconds        = 20
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      spec[0].template[0].spec[0].container[0].image,
    ]
  }

  depends_on = [
    kubernetes_namespace_v1.mcp,
    kubernetes_cluster_role_binding_v1.mcp_readonly,
    kubernetes_secret_v1.mcp_auth,
  ]
}
