from app.routing.circuit_breaker import CircuitOpen
from app.routing.context_window import (
    TokenLimitError,
    TokenizerUnavailable,
    validate_context_window,
)
from app.routing.models import config
from app.routing.registry import MODEL_REGISTRY
from app.routing.request_context import RequestContext

POLICIES = {"cheapest", "speed", "quality", "auto"}


def get_cost_per_request(model_name: str, registry=MODEL_REGISTRY) -> float:
    metrics = registry[model_name].get("metrics")
    if metrics and metrics.average_cost_per_request_usd is not None:
        return metrics.average_cost_per_request_usd
    return reference_cost(model_name, registry)


def get_last_latency_ms(model_name: str, registry=MODEL_REGISTRY) -> float:
    entry = registry[model_name]
    metrics = entry.get("metrics")
    if metrics:
        return metrics.average_attempt_latency_ms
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


def _resolve_policy(requested: str, team_policy: str | None, fallback: bool) -> str:
    if fallback and team_policy:
        return team_policy

    policy = requested.strip().casefold()
    if policy == "auto" or policy not in POLICIES:
        return team_policy or _default_policy()

    return policy


def rank_models(requested, candidates, *, fallback=False):
    policy = requested.strip().casefold()
    named_model = policy not in POLICIES
    if named_model and (not fallback or requested in candidates):
        return [requested]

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
    requested: str,
    model_items=None,
    *,
    stream=False,
    tools=False,
    fallback: bool = False,
) -> str:
    if model_items is None:
        model_items = MODEL_REGISTRY.items()
    candidates = eligible_models(model_items, stream=stream, tools=tools)
    return rank_models(requested, candidates, fallback=fallback)[0]


def _filter_capabilities(context: RequestContext, body: dict):

    # remove already excluded model during fallback and tokenzier issue
    remaining_model_names = context.remaining(MODEL_REGISTRY)
    remaining_models = {}
    for model_name in remaining_model_names:
        remaining_models[model_name] = MODEL_REGISTRY[model_name]

    compatible_models = eligible_models(
        remaining_models.items(),
        stream=body.get("stream"),
        tools=body.get("tools"),
    )

    newly_excluded_names = remaining_models.keys() - compatible_models.keys()
    context.ineligible_models.update(newly_excluded_names)
    return compatible_models


async def _filter_blocked_models(breaker, candidates):
    if not breaker or not candidates:
        return candidates

    names = list(candidates)
    blocked = await breaker.blocked(names)
    if blocked and len(blocked) == len(names):
        raise CircuitOpen(min(blocked.values()))

    return {name: entry for name, entry in candidates.items() if name not in blocked}


async def _candidate_order(
    context: RequestContext,
    body: dict,
    fallback: bool,
    skip: str | None,
):
    requested = body["model"]
    candidates = _filter_capabilities(context, body)
    candidates.pop(skip, None)

    direct = requested in MODEL_REGISTRY and not fallback
    if direct:
        if requested not in candidates:
            raise ValueError("The requested model does not support this request.")
        candidates = {requested: candidates[requested]}

    candidates = await _filter_blocked_models(context.breaker, candidates)
    if direct:
        return [requested]

    policy = _resolve_policy(requested, context.routing_policy, fallback)
    if context.metrics and policy in {"speed", "cheapest"}:
        snapshot = await context.metrics.load(candidates)
        # Keep request-specific metrics out of the shared registry.
        for name, entry in candidates.items():
            candidates[name] = {**entry, "metrics": snapshot[name]}

    return rank_models(policy, candidates, fallback=fallback)


async def resolve_eligible_model(context: RequestContext, body, *, fallback=False, skip=None):
    """Skip prior exclusions and tokenize only until a candidate fits."""
    ordered = await _candidate_order(
        context=context,
        body=body,
        fallback=fallback,
        skip=skip,
    )

    # primary call
    if not fallback and context.cache and ordered:
        preferred_model = ordered[0]
        if await context.cache.get(preferred_model):
            return preferred_model

    last_error = None
    for name in ordered:
        try:
            context.input_tokens[name] = await validate_context_window(name, body)
        except (TokenLimitError, TokenizerUnavailable) as exc:
            context.exclude(name)
            last_error = exc
            continue
        return name

    if last_error is not None:
        raise last_error
    raise ValueError("No configured model supports this request.")
