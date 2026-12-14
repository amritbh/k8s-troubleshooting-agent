"""Synthesize multi-turn ADK evaluation traces with an explicit simulator model.

Workaround for `agents-cli eval dataset synthesize`, whose staged runner does not
forward `--model` into ADK's `LlmBackedUserSimulatorConfig` (defaulting to
`gemini-2.5-flash`, which is unavailable on some newer Vertex AI projects).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import os
import sys
import uuid
from pathlib import Path
from typing import Any

import agentplatform
from agentplatform import types
from dotenv import load_dotenv
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.evaluation.conversation_scenarios import ConversationScenario
from google.adk.evaluation.eval_case import SessionInput as ADKSessionInput
from google.adk.evaluation.evaluation_generator import EvaluationGenerator
from google.adk.evaluation.simulation.llm_backed_user_simulator import (
    LlmBackedUserSimulator,
    LlmBackedUserSimulatorConfig,
)
from google.genai import types as genai_types


def _invocations_to_turns(invocations: list[Any]) -> list[dict[str, Any]]:
    turns: list[dict[str, Any]] = []
    for idx, invocation in enumerate(invocations):
        events: list[dict[str, Any]] = []
        ts = datetime.datetime.fromtimestamp(invocation.creation_timestamp, tz=datetime.UTC)

        if invocation.user_content:
            events.append(
                {
                    "author": "user",
                    "content": invocation.user_content.model_dump(
                        mode="json", exclude_none=True
                    ),
                    "event_time": ts,
                }
            )

        intermediate = invocation.intermediate_data
        if intermediate is not None:
            inv_events = getattr(intermediate, "invocation_events", None)
            tool_uses = getattr(intermediate, "tool_uses", None)
            if inv_events:
                for ie in inv_events:
                    events.append(
                        {
                            "author": ie.author,
                            "content": (
                                ie.content.model_dump(mode="json", exclude_none=True)
                                if ie.content
                                else None
                            ),
                            "event_time": ts,
                        }
                    )
            elif tool_uses:
                for tool_call in tool_uses:
                    events.append(
                        {
                            "author": "tool_call",
                            "content": tool_call.model_dump(mode="json", exclude_none=True),
                            "event_time": ts,
                        }
                    )

        if invocation.final_response:
            events.append(
                {
                    "author": "agent",
                    "content": invocation.final_response.model_dump(
                        mode="json", exclude_none=True
                    ),
                    "event_time": ts,
                }
            )

        turns.append(
            {
                "turn_index": idx,
                "turn_id": invocation.invocation_id or str(uuid.uuid4()),
                "events": events,
            }
        )
    return turns


def _final_response_from_invocations(invocations: list[Any]) -> types.ResponseCandidate | None:
    for invocation in reversed(invocations):
        final = getattr(invocation, "final_response", None)
        if not final:
            continue
        parts = getattr(final, "parts", None) or []
        texts = [getattr(p, "text", None) for p in parts if getattr(p, "text", None)]
        if texts:
            return types.ResponseCandidate(
                response=genai_types.Content(
                    role=getattr(final, "role", None) or "model",
                    parts=[genai_types.Part(text="".join(texts))],
                )
            )
    return None


def _patch_tool_declarations() -> None:
    def _safe_tool_declarations(agent: Any) -> list[dict[str, Any]]:
        declarations: list[dict[str, Any]] = []
        for tool in getattr(agent, "tools", []) or []:
            get_decl = getattr(tool, "_get_declaration", None)
            if callable(get_decl):
                decl = get_decl()
                if decl is not None:
                    declarations.append({"function_declarations": [decl]})
                continue
            try:
                decl = genai_types.FunctionDeclaration.from_callable_with_api_option(
                    callable=tool
                )
                declarations.append({"function_declarations": [decl]})
            except Exception:
                continue
        return declarations

    types.evals.AgentConfig._get_tool_declarations_from_agent = staticmethod(
        _safe_tool_declarations
    )


async def _simulate_cases(
    *,
    eval_cases_raw: list[Any],
    agent: Any,
    agent_info: Any,
    simulator_model: str,
    max_turns: int,
) -> tuple[list[types.EvalCase], int]:
    cases: list[types.EvalCase] = []
    failures = 0

    for case in eval_cases_raw:
        scenario = case.user_scenario
        if not scenario:
            continue

        conv = ConversationScenario(
            starting_prompt=scenario.starting_prompt,
            conversation_plan=scenario.conversation_plan,
        )
        sim_cfg = LlmBackedUserSimulatorConfig(
            model=simulator_model,
            model_configuration=genai_types.GenerateContentConfig(temperature=0.2),
            max_allowed_invocations=max_turns,
        )
        sim = LlmBackedUserSimulator(conversation_scenario=conv, config=sim_cfg)

        try:
            invocations = await EvaluationGenerator._generate_inferences_from_root_agent(
                root_agent=agent,
                user_simulator=sim,
                reset_func=getattr(agent, "reset_data", None),
                initial_session=ADKSessionInput(
                    app_name="app",
                    user_id="user_simulation_default_user",
                    state={},
                ),
            )
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(
                f"Warning: simulation failed for scenario: {type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            invocations = []

        turns = _invocations_to_turns(invocations)
        agent_data = types.evals.AgentData(
            agents=getattr(agent_info, "agents", None),
            turns=[types.evals.ConversationTurn(**t) for t in turns],
        )
        final_response = _final_response_from_invocations(invocations)
        cases.append(
            types.EvalCase(
                eval_case_id=getattr(case, "eval_case_id", None) or str(uuid.uuid4()),
                prompt=genai_types.Content(
                    role="user",
                    parts=[genai_types.Part(text=scenario.starting_prompt)],
                ),
                user_scenario=types.evals.UserScenario(
                    starting_prompt=scenario.starting_prompt,
                    conversation_plan=scenario.conversation_plan,
                ),
                agent_data=agent_data,
                responses=[final_response] if final_response is not None else None,
            )
        )

    return cases, failures


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Synthesize multi-turn ADK evaluation traces using a configurable user-simulator model."
    )
    parser.add_argument("-n", "--count", type=int, default=3, help="Number of scenarios (default: 3).")
    parser.add_argument("--max-turns", type=int, default=3, help="Max conversation turns (default: 3).")
    parser.add_argument(
        "--model",
        default="gemini-3.8-flash",
        help="Model for both scenario generation and ADK user simulator (default: gemini-3.8-flash).",
    )
    parser.add_argument(
        "--instruction",
        required=True,
        help="Natural-language instruction guiding scenario synthesis.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("artifacts/traces/synthesized-traces.json"),
        help="Output JSON dataset path.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_dotenv(Path("app/.env"))
    load_dotenv()

    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    location = os.environ.get("GOOGLE_CLOUD_LOCATION", "global")
    print(
        f"[synthesize] project={project} location={location} model={args.model} count={args.count}",
        flush=True,
    )

    loader = AgentLoader(agents_dir=str(Path(".").resolve()))
    loaded = loader.load_agent("app")
    agent = getattr(loaded, "root_agent", loaded)

    _patch_tool_declarations()
    agent_info = types.evals.AgentInfo.load_from_agent(agent=agent)

    client = agentplatform.Client(project=project, location=location)
    eval_dataset = client.evals.generate_conversation_scenarios(
        agent_info=agent_info,
        config={"count": args.count, "generation_instruction": args.instruction, "model_name": args.model},
        allow_cross_region_model=True,
    )
    raw_cases = list(eval_dataset.eval_cases or [])
    print(f"Generated {len(raw_cases)} scenario(s); running multi-turn simulation...", flush=True)

    eval_cases, failures = asyncio.run(
        _simulate_cases(
            eval_cases_raw=raw_cases,
            agent=agent,
            agent_info=agent_info,
            simulator_model=args.model,
            max_turns=args.max_turns,
        )
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    output_dataset = types.EvaluationDataset(eval_cases=eval_cases)
    args.output.write_text(
        output_dataset.model_dump_json(indent=2, exclude_none=True, by_alias=False),
        encoding="utf-8",
    )
    print(f"Saved {len(eval_cases)} trace(s) to {args.output} (failures={failures})", flush=True)
    return 1 if failures == len(eval_cases) and eval_cases else 0


if __name__ == "__main__":
    raise SystemExit(main())
