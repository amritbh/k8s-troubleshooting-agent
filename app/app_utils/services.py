# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Process-wide ADK session/artifact services shared by every serving surface.

Registered under ``shared://`` so the ADK web routes, the A2A path, and the
reasoning_engine adapter share one instance: a session created on any surface
is visible to the others.
"""

from __future__ import annotations

import functools
import os
import re

from google.adk.artifacts import GcsArtifactService, InMemoryArtifactService
from google.adk.cli.service_registry import get_service_registry
from google.adk.cli.utils.service_factory import (
    create_memory_service_from_options,
    create_session_service_from_options,
)

SESSION_SERVICE_URI = "shared://session"
ARTIFACT_SERVICE_URI = "shared://artifact"
MEMORY_SERVICE_URI = "shared://memory"

_AGENT_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_ENGINE_RESOURCE_RE = re.compile(
    r"^projects/([^/]+)/locations/([^/]+)/reasoningEngines/([^/]+)$"
)
_HOST_REGION_RE = re.compile(r"^https://([a-z0-9-]+)-aiplatform\.googleapis\.com")


def _resolve_agent_engine_target(raw_engine_id: str) -> tuple[str | None, str | None, str]:
    """Parse a full Reasoning Engine path or bare ID into (project, location, id)."""
    value = raw_engine_id.strip()
    if match := _ENGINE_RESOURCE_RE.match(value):
        return match.group(1), match.group(2), match.group(3)

    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    location = os.environ.get("GOOGLE_CLOUD_AGENT_ENGINE_LOCATION")
    if not location:
        env_loc = os.environ.get("GOOGLE_CLOUD_LOCATION", "")
        if env_loc and env_loc != "global":
            location = env_loc
    if not location and (app_url := os.environ.get("APP_URL", "")):
        if host_match := _HOST_REGION_RE.match(app_url):
            location = host_match.group(1)
    return project, location or "us-east1", value


@functools.cache
def get_session_service():
    """Process-wide session service shared across every serving surface."""
    if uri := os.environ.get("SESSION_SERVICE_URI"):
        return create_session_service_from_options(
            base_dir=_AGENT_DIR, session_service_uri=uri
        )
    if raw_id := os.environ.get("GOOGLE_CLOUD_AGENT_ENGINE_ID"):
        from google.adk.sessions.vertex_ai_session_service import VertexAiSessionService

        project, location, engine_id = _resolve_agent_engine_target(raw_id)
        return VertexAiSessionService(
            project=project,
            location=location,
            agent_engine_id=engine_id,
        )
    from google.adk.sessions.in_memory_session_service import InMemorySessionService

    return InMemorySessionService()


@functools.cache
def get_memory_service():
    """Process-wide Memory Bank service shared across ADK, A2A, and Agent Runtime routes."""
    if uri := os.environ.get("MEMORY_SERVICE_URI"):
        return create_memory_service_from_options(
            base_dir=_AGENT_DIR, memory_service_uri=uri
        )
    if raw_id := (
        os.environ.get("MEMORY_BANK_AGENT_ENGINE_ID")
        or os.environ.get("GOOGLE_CLOUD_AGENT_ENGINE_ID")
    ):
        from google.adk.memory import VertexAiMemoryBankService

        project, location, engine_id = _resolve_agent_engine_target(raw_id)
        return VertexAiMemoryBankService(
            project=project,
            location=location,
            agent_engine_id=engine_id,
        )
    from google.adk.memory import InMemoryMemoryService

    return InMemoryMemoryService()


@functools.cache
def get_artifact_service():
    """Process-wide artifact service: GCS when a bucket is set, else in-memory."""
    if bucket := os.environ.get("LOGS_BUCKET_NAME"):
        return GcsArtifactService(bucket_name=bucket)
    return InMemoryArtifactService()


_registry = get_service_registry()
_registry.register_session_service("shared", lambda uri, **kw: get_session_service())
_registry.register_artifact_service("shared", lambda uri, **kw: get_artifact_service())
_registry.register_memory_service("shared", lambda uri, **kw: get_memory_service())
