"""Registry row schema: the contract every denominator cell validates against.

A cell is one customer-noticeable behavior a single e2e test can assert pass/fail
on. Coverage is reported as endpoint x parameter x provider cells, then rolled
up into dashboard modules. The union is discriminated on `module`, so an LLM row
cannot carry a guardrail field and vice versa.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Tier(str, Enum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"


class FailBeforeFix(str, Enum):
    proven = "proven"
    unproven = "unproven"


LlmEndpoint = Literal[
    "chat_completions",
    "messages",
    "responses",
    "embeddings",
    "batches",
    "files",
    "rerank",
    "images_generations",
    "audio_speech",
    "audio_transcriptions",
    "moderations",
    "realtime",
]

LlmRoute = Literal[
    "anthropic",
    "azure_foundry",
    "azure_openai",
    "bedrock_converse",
    "cohere",
    "openai",
    "together_ai",
    "vertex",
]

LlmCapability = Literal[
    "basic",
    "prompt_cache_5m",
    "service_tier",
    "structured_output",
    "thinking",
    "tool_use",
    "vision",
]


class _Base(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    tier: Tier
    assertions: tuple[str, ...]
    source: str
    rationale: str = ""
    fail_before_fix: FailBeforeFix = FailBeforeFix.unproven
    supported: bool = True


class LlmCell(_Base):
    module: Literal["llm"]
    subject_endpoint: LlmEndpoint
    route: LlmRoute
    capability: LlmCapability
    streaming: Literal["stream", "nonstream", "na"]


class MgmtCell(_Base):
    module: Literal["mgmt"]
    surface: Literal["api", "ui"]


class McpCell(_Base):
    module: Literal["mcp"]
    operation: str
    auth_family: Literal["none", "api_key", "bearer", "oauth"]


class RateLimitCell(_Base):
    module: Literal["rate_limits"]
    endpoint: str
    parameter: Literal[
        "key_rpm_limit",
        "key_tpm_limit",
        "team_rpm_limit",
        "team_tpm_limit",
        "model_rpm_limit",
        "model_tpm_limit",
        "tag_rpm_limit",
        "tag_tpm_limit",
        "reset_window",
    ]
    provider: str = "proxy"


class ReliabilityCell(_Base):
    module: Literal["reliability"]
    behavior: str
    variant: str
    exercised_on: tuple[str, ...]


class LoggingCell(_Base):
    module: Literal["logging"]
    event: str
    exercised_on: tuple[str, ...]


class GuardrailCell(_Base):
    module: Literal["guardrail"]
    hook_point: str
    exercised_on: tuple[str, ...]


class OtherCell(_Base):
    module: Literal["other"]
    area: str


Cell = Annotated[
    LlmCell
    | MgmtCell
    | McpCell
    | RateLimitCell
    | ReliabilityCell
    | LoggingCell
    | GuardrailCell
    | OtherCell,
    Field(discriminator="module"),
]

CELL_ADAPTER: TypeAdapter[Cell] = TypeAdapter(Cell)

CORE_LLM_ENDPOINTS: frozenset[str] = frozenset(
    {
        "chat_completions",
        "messages",
        "responses",
    }
)

PREFIX_ROLLUP: dict[str, str] = {
    "mcp": "MCPs",
    "mgmt": "Management/UI",
    "rate_limits": "Rate Limits",
    "reliability": "Reliability & Performance",
    "logging": "Logging & Guardrails",
    "guardrail": "Logging & Guardrails",
    "other": "Other",
}

MODULE_ORDER: tuple[str, ...] = (
    "Core LLMs",
    "Non-Core LLMs",
    "MCPs",
    "Management/UI",
    "Rate Limits",
    "Reliability & Performance",
    "Logging & Guardrails",
    "Other",
)

LOKI_MODULE_LABELS: dict[str, str] = {
    "Core LLMs": "core_llms",
    "Non-Core LLMs": "non_core_llms",
    "MCPs": "mcp",
    "Management/UI": "management_ui",
    "Rate Limits": "rate_limits",
    "Reliability & Performance": "reliability_performance",
    "Logging & Guardrails": "logging_guardrails",
    "Other": "other",
}


def dashboard_module(cell: Cell) -> str:
    """Return the Grafana/reporting module for a registry cell."""
    if isinstance(cell, LlmCell):
        if cell.subject_endpoint in CORE_LLM_ENDPOINTS:
            return "Core LLMs"
        return "Non-Core LLMs"
    return PREFIX_ROLLUP[cell.module]


def loki_module_label(module: str) -> str:
    """Return the log-safe Loki label for a dashboard module."""
    return LOKI_MODULE_LABELS[module]


def coverage_endpoint(cell: Cell) -> str:
    """Return the endpoint/surface dimension used for coverage breakdowns."""
    if isinstance(cell, LlmCell):
        return cell.subject_endpoint
    if isinstance(cell, MgmtCell):
        return ".".join(cell.id.split(".")[1:-1])
    if isinstance(cell, McpCell):
        return cell.operation
    if isinstance(cell, RateLimitCell):
        return cell.endpoint
    if isinstance(cell, ReliabilityCell | LoggingCell | GuardrailCell):
        return ",".join(cell.exercised_on)
    return cell.area


def coverage_parameter(cell: Cell) -> str:
    """Return the parameter/behavior dimension used for coverage breakdowns."""
    if isinstance(cell, LlmCell):
        if cell.streaming == "na":
            return cell.capability
        return f"{cell.capability}.{cell.streaming}"
    if isinstance(cell, MgmtCell):
        return cell.assertions[0]
    if isinstance(cell, McpCell):
        return cell.auth_family
    if isinstance(cell, RateLimitCell):
        return cell.parameter
    if isinstance(cell, ReliabilityCell):
        return f"{cell.behavior}.{cell.variant}"
    if isinstance(cell, LoggingCell):
        return cell.event
    if isinstance(cell, GuardrailCell):
        return cell.hook_point
    return cell.assertions[0]


def coverage_provider(cell: Cell) -> str:
    """Return the provider/integration dimension used for coverage breakdowns."""
    if isinstance(cell, LlmCell):
        return cell.route
    if isinstance(cell, MgmtCell):
        return cell.surface
    if isinstance(cell, RateLimitCell):
        return cell.provider
    if isinstance(cell, LoggingCell | GuardrailCell):
        return cell.id.split(".")[1]
    return "proxy"
