import { useEffect, useState, type FormEvent } from "react"
import { Check, Copy, Send } from "lucide-react"
import type { api, Catalog } from "../api"
import { ChaosTest } from "./ChaosTest"

type SendEval = ReturnType<typeof api>["sendEval"]

type Result = {
  status: number
  ms: number
  message: string
  key?: string
}

function Endpoint({ team = false, onProviders, sendEval }: {
  sendEval: SendEval
  team?: boolean
  onProviders?: (providers: string[]) => void
}) {
  const path = team ? "/api/eval/team" : "/api/eval/providers"
  const method = team ? "POST" : "GET"
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<Result>()
  const [visible, setVisible] = useState(false)
  const [copyLabel, setCopyLabel] = useState("Copy key")

  useEffect(() => {
    if (team) return
    const controller = new AbortController()
    send(undefined, controller.signal)
    return () => controller.abort()
  }, [team])

  async function send(event?: FormEvent<HTMLFormElement>, signal?: AbortSignal) {
    event?.preventDefault()
    if (pending) return
    const fields = new FormData(event?.currentTarget)
    const body = team ? {
      rpm: Number(fields.get("rpm")),
      budget_inr: Number(fields.get("budget_inr")),
      hourly_token_limit: Number(fields.get("hourly_token_limit")),
      blocked_topics: String(fields.get("topics")).split(",").map(t => t.trim()).filter(Boolean),
    } : undefined
    setPending(true)
    setVisible(false)
    setCopyLabel("Copy key")
    setResult(undefined)
    const start = performance.now()
    const elapsed = () => Math.round(performance.now() - start)
    try {
      const response = await sendEval(path, {
        method,
        cache: "no-store",
        credentials: "omit",
        headers: team ? { "Content-Type": "application/json" } : undefined,
        body: JSON.stringify(body),
        signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(30000)]) : AbortSignal.timeout(30000),
      })
      const data = await response.json().catch(() => null)
      if (signal?.aborted) return
      onProviders?.(response.ok && Array.isArray(data?.providers) ? data.providers : [])
      const status = response.status
      const ms = elapsed()
      if (!response.ok) {
        const message = status === 404
          ? "Enable TOMATO_EVAL_ENABLED on the dataplane and redeploy or restart it."
          : JSON.stringify(data?.detail ?? response.statusText, null, 2)
        setResult({ status, ms, message })
      } else if (team && typeof data?.api_key === "string" && data.api_key) {
        setResult({ status, ms, key: data.api_key, message: "Team created. Save the key before leaving this tab." })
      } else if (!team && Array.isArray(data?.providers)) {
        setResult({ status, ms, message: JSON.stringify(data, null, 2) })
      } else {
        setResult({ status, ms, message: "Unexpected response. Check the local API and proxy." })
      }
    } catch {
      if (signal?.aborted) return
      onProviders?.([])
      setResult({ status: 0, ms: elapsed(), message: team
        ? "No response. Refresh API Keys before retrying to avoid creating a duplicate team."
        : "No response. Check that the dataplane is running." })
    } finally {
      if (!signal?.aborted) setPending(false)
    }
  }

  return (
    <form className="panel eval-panel" onSubmit={send}>
      <div className="row between wrap">
        <h3>{team ? "Create evaluation team" : "List providers"}</h3>
        <button className="primary" disabled={pending || !!result?.key}>
          <Send size={15} />{pending ? "Sending…" : "Send"}
        </button>
      </div>
      <div className="eval-path"><strong>{method}</strong> <code>{path}</code></div>
      {team ? (
        <>
          <p>Each successful request creates a real team and API key in the configured database.</p>
          <fieldset disabled={pending || !!result?.key}>
            <label>RPM<input name="rpm" type="number" min="1" max="2147483647" defaultValue="1" required /></label>
            <label>Hourly INR<input name="budget_inr" type="number" min="0" max="9999999999.99" step="0.01" defaultValue="10" required /></label>
            <label>Hourly tokens<input name="hourly_token_limit" type="number" min="0" max={Number.MAX_SAFE_INTEGER} defaultValue="5000" required /></label>
            <label>Blocked topics (optional)<input name="topics" placeholder="Separate topics with commas" /></label>
          </fieldset>
        </>
      ) : <p>Lists configured providers without sending an LLM request.</p>}
      <div className="eval-result" role="status">
        {result ? (
          <>
            <div className="row between">
              <strong>{result.status ? "HTTP " + result.status : "Network error"}</strong>
              <small>{result.ms} ms</small>
            </div>
            <pre>{result.message}</pre>
          </>
        ) : pending ? "Waiting for response…" : "Send a request to see the response."}
      </div>
      {result?.key && (
        <>
          <code className="secret">{visible ? result.key : "••••••••" + result.key.slice(-4)}</code>
          <div className="row wrap">
            <button type="button" onClick={() => setVisible(!visible)}>{visible ? "Hide" : "Show"}</button>
            <button type="button" onClick={async () => {
              try {
                await navigator.clipboard.writeText(result.key!)
                setCopyLabel("Copied")
              } catch {
                setVisible(true)
                setCopyLabel("Copy manually")
              }
            }}>
              {copyLabel === "Copied" ? <Check size={15} /> : <Copy size={15} />}{copyLabel}
            </button>
            <button type="button" onClick={() => setResult(undefined)}>Clear response</button>
          </div>
        </>
      )}
    </form>
  )
}

export function EvalTesting({ catalog, sendEval }: { catalog: Catalog; sendEval: SendEval }) {
  const [providers, setProviders] = useState<string[]>([])
  return (
    <>
      <div className="page-head">
        <h1>Eval Endpoint</h1>
        <p className="muted">Admin access only. Tests use the connected dataplane.</p>
      </div>
      <div className="eval-grid">
        <Endpoint sendEval={sendEval} onProviders={setProviders} />
        <Endpoint team sendEval={sendEval} />
        <ChaosTest sendEval={sendEval} models={catalog.models} providers={providers} />
      </div>
    </>
  )
}
