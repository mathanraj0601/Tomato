export type Team = {
  id: string
  name: string
  rpm: number
  hourly_budget_inr: number | null
  routing_policy: string
  hourly_token_limit: number | null
  hourly_budget?: {
    window_start: string
    resets_at: string
    budget_inr: number | null
    consumed_inr: number
    reserved_inr: number
    available_inr: number | null
    token_limit: number | null
    consumed_tokens: number
    reserved_tokens: number
    available_tokens: number | null
  }
  status: "active" | "revoked"
  blocked_topics: string[]
  masked_key: string
}

type Model = {
  id: string
  provider: string
  enabled: boolean
  supports_tool_calling: boolean
  supports_streaming: boolean
  input_price_per_million: number | null
  output_price_per_million: number | null
  cached_input_price_per_million: number | null
}

export type Catalog = {
  models: Model[]
  assigned_rpm: number
  available_rpm: number | null
  total_rpm: number | null
}

export type CacheWindow = { requests: number; hits: number }
export type CacheStats = {
  as_of: string
  distance_threshold: number | null
  last_31_days: CacheWindow
  last_1_hour: CacheWindow
  last_4_hours: CacheWindow
  last_24_hours: CacheWindow
}

type TrackRequest = <T>(run: () => Promise<T>) => Promise<T>

export function api(authorization: string, track: TrackRequest) {
  function request<T>(path: string, body?: object): Promise<T> {
    return track(() => send<T>(path, body))
  }

  async function send<T>(path: string, body?: object): Promise<T> {
    const response = await fetch("/v1/" + path, {
      method: body ? "POST" : "GET",
      headers: {
        Authorization: authorization,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(30000),
    })
    const result = await response.json().catch(() => null)
    if (!response.ok || !result) {
      const detail = result?.detail
      throw new Error(
        typeof detail === "string"
          ? detail
          : (detail?.[0]?.msg ?? "Admin API unavailable"),
      )
    }
    return result
  }
  return {
    sendEval: (path: "/api/eval/providers" | "/api/eval/team" | "/v1/chat/completions", init: RequestInit) => {
      const headers = new Headers(init.headers)
      headers.set("Authorization", authorization)
      return fetch(path, { ...init, headers, redirect: "error" })
    },
    dashboard: () => send<CacheStats>("dashboard"),
    teams: () => request<Team[]>("teams"),
    models: () => request<Catalog>("models"),
    create: (name: string, rpm: number, blocked_topics: string[], routing_policy: string, hourly_budget_inr: number, hourly_token_limit: number) =>
      request<{ api_key: string }>("teams", {
        name,
        rpm,
        hourly_token_limit,
        blocked_topics,
        routing_policy: routing_policy || undefined,
        hourly_budget_inr,
      }),
    revoke: (id: string, confirm_name: string) =>
      request<Team>("teams/" + id + "/revoke", { confirm_name }),
  }
}
