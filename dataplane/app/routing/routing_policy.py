from app.routing.context_window import (
    TokenLimitError,
    TokenizerUnavailable,
    validate_context_window,
)
from app.routing.model_retry import ModelRetryPending, get_blocked_models
from app.routing.models import config
from app.routing.registry import MODEL_REGISTRY
from app.routing.request_context import RequestContext

POLICIES = {"cheapest", "speed", "quality", "auto"}


def get_cost_per_request(model_name: str, registry=MODEL_REGISTRY) -> float:
    return reference_cost(model_name, registry)


def get_last_latency_ms(model_name: str, registry=MODEL_REGISTRY) -> float:
    entry = registry[model_name]
    return entry.get("default_latency_ms", 1000)


def reference_cost(model_name: str, registry=MODEL_REGISTRY) -> float:
    """Compare the same workload: 1,000 uncached input and 1,000 output tokens."""
    entry = registry[model_name]
    base_cost = entry.get("cost_per_request", 0.0)
    input_price = entry["input_price_per_million"]
    output_price = entry["output_price_per_million"]
    return base_cost + (input_price + output_price) / 1000


def eligible_models(model_items, *, stream=False, tools=False):
    candidates = {}
    for name, entry in model_items:
        if entry["client"] is None:
            continue
        if stream and not entry["supports_streaming"]:
            continue
        if tools and not entry["supports_tool_calling"]:
            continue
        candidates[name] = entry

    return candidates


def _default_policy() -> str:
    policy = config.get("AUTO_ROUTING_POLICY") or "quality"
    return policy.strip().casefold()


def _resolve_policy(requested_llm_model: str, request_context: RequestContext) -> str:
    team_policy = request_context.routing_policy
    if request_context.is_fallback and team_policy:
        return team_policy

    policy = requested_llm_model.strip().casefold()
    if policy == "auto" or policy not in POLICIES:
        return team_policy or _default_policy()

    return policy


def rank_models(requested_llm_model, candidates, *, request_context: RequestContext | None = None):
    policy = requested_llm_model.strip().casefold()
    named_model = policy not in POLICIES
    if named_model and (request_context is None or not request_context.is_fallback or requested_llm_model in candidates):
        return [requested_llm_model]

    if not candidates:
        raise ValueError("No configured model supports this request.")

    if named_model or policy == "auto":
        policy = _default_policy()

    if policy == "cheapest":
        return sorted(candidates, key=lambda name: get_cost_per_request(name, candidates))

    if policy == "speed":
        return sorted(candidates, key=lambda name: get_last_latency_ms(name, candidates))

    if policy == "quality":
        def quality_score(name):
            score = candidates[name].get("quality_score")
            if score is None:
                return float("-inf")
            return score

        return sorted(candidates, key=quality_score, reverse=True)

    raise ValueError("AUTO_ROUTING_POLICY must be cheapest, speed, or quality.")


def resolve_model(
    requested_llm_model: str,
    model_items=None,
    *,
    stream=False,
    tools=False,
    request_context: RequestContext | None = None,
) -> str:
    if model_items is None:
        model_items = MODEL_REGISTRY.items()
    candidates = eligible_models(model_items, stream=stream, tools=tools)
    return rank_models(requested_llm_model, candidates, request_context=request_context)[0]


async def _filter_capabilities(
    request_context: RequestContext,
    body: dict,
    direct_model: str | None,
):

    # Skip models excluded earlier in this request.
    remaining_model_names = request_context.remaining(MODEL_REGISTRY)
    remaining_models = {}
    for model_name in remaining_model_names:
        remaining_models[model_name] = MODEL_REGISTRY[model_name]

    compatible_models = eligible_models(
        remaining_models.items(),
        stream=body.get("stream"),
        tools=body.get("tools"),
    )

    newly_excluded_names = remaining_models.keys() - compatible_models.keys()
    request_context.ineligible_models.update(newly_excluded_names)
    if direct_model is not None:
        if direct_model not in compatible_models:
            raise ValueError("The requested model does not support this request.")
        compatible_models = {direct_model: compatible_models[direct_model]}

    # Cooldowns expire independently of request-level capability exclusions.
    blocked = await get_blocked_models(
        client=request_context.redis_client,
        model_names=list(compatible_models),
    )
    for model_name in blocked:
        compatible_models.pop(model_name)

    if blocked and not compatible_models:
        raise ModelRetryPending(min(blocked.values()))
    return compatible_models


async def _candidate_order(
    request_context: RequestContext,
    body: dict,
    requested_llm_model: str,
):
    direct_model = None
    if requested_llm_model in MODEL_REGISTRY and not request_context.is_fallback:
        direct_model = requested_llm_model

    candidates = await _filter_capabilities(
        request_context=request_context,
        body=body,
        direct_model=direct_model,
    )
    if direct_model is not None:
        return [direct_model]

    policy = _resolve_policy(requested_llm_model, request_context)
    return rank_models(policy, candidates, request_context=request_context)


async def resolve_eligible_model(
    request_context: RequestContext,
    body: dict,
    *,
    requested_llm_model: str,
):
    """Skip prior exclusions and tokenize only until a candidate fits."""
    ordered = await _candidate_order(
        request_context=request_context,
        body=body,
        requested_llm_model=requested_llm_model,
    )

    last_error = None
    for name in ordered:
        try:
            request_context.input_tokens[name] = await validate_context_window(name, body)
        except (TokenLimitError, TokenizerUnavailable) as exc:
            request_context.exclude(name)
            last_error = exc
            continue
        return name

    if last_error is not None:
        raise last_error
    raise ValueError("No configured model supports this request.")


def cached_model_eligible(model: str, requested: str) -> bool:
    if model not in MODEL_REGISTRY:
        return False
    return requested not in MODEL_REGISTRY or requested == model
