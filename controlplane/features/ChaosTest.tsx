import { useState, type FormEvent } from "react"
import { Send } from "lucide-react"
import type { api, Catalog } from "../api"

type Props = { sendEval: ReturnType<typeof api>["sendEval"]; models: Catalog["models"]; providers: string[] }
type ResponseInfo = {
  status: number
  ms: number
  requestId: string | null
  model?: string
  json: string
}

const path = "/v1/chat/completions"

export function ChaosTest({ sendEval, models, providers }: Props) {
  const enabled = models.filter(model => model.enabled)
  const [model, setModel] = useState(enabled[0]?.id ?? "auto")
  const [override, setOverride] = useState("")
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<ResponseInfo>()
  const primary = enabled.find(entry => entry.id === model)?.provider
  const provider = [override, primary].find(value => value && providers.includes(value)) ?? providers[0]
  const [error, setError] = useState("")

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending || !provider) return
    const fields = new FormData(event.currentTarget)
    const key = String(fields.get("key")).trim()
    const prompt = String(fields.get("prompt")).trim()
    setResult(undefined)
    if (!key || !prompt) {
      setError("Enter a team API key and a prompt.")
      return
    }
    setError("")
    setPending(true)
    const start = performance.now()
    try {
      const response = await sendEval(path, {
        method: "POST",
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(90000),
        headers: {
          "Content-Type": "application/json",
          "X-Tomato-Team-Key": key,
          "X-Tomato-Chaos": "fail-provider=" + provider,
        },
        body: JSON.stringify({
          model,
          messages: [{ role: "user", content: prompt }],
          fallback: fields.has("fallback"),
        }),
      })
      const data = await response.json().catch(() => null)
      setResult({
        status: response.status,
        ms: Math.round(performance.now() - start),
        requestId: response.headers.get("X-Request-ID"),
        model: typeof data?.model === "string" ? data.model : undefined,
        json: data === null ? "No JSON response." : JSON.stringify(data, null, 2),
      })
    } catch {
      setError("No response. Check the dataplane and refresh the provider list.")
    } finally {
      setPending(false)
    }
  }

  return (
    <form className="panel eval-panel chaos-test" onSubmit={send} autoComplete="off">
      <div className="row between wrap">
        <h3>Chaos testing</h3>
        <button className="primary" disabled={pending || !provider || !enabled.length}>
          <Send size={15} />{pending ? "Sending…" : "Send"}
        </button>
      </div>
      <div className="eval-path"><strong>POST</strong> <code>{path}</code></div>
      <p>Simulate a provider failure for this request. A successful fallback uses your team’s budget.</p>
      <fieldset disabled={pending}>
        <label>Team API key
          <input type="password" name="key" autoComplete="off" placeholder="sk-tomato-…" required />
        </label>
        <label>Requested model
          <select value={model} onChange={event => {
            setModel(event.target.value)
            setOverride("")
          }}>
            {enabled.map(item => <option key={item.id}>{item.id}</option>)}
            <option value="auto">auto</option>
          </select>
        </label>
        <label>Fail provider
          <select disabled={!provider} value={provider ?? ""} onChange={event => setOverride(event.target.value)}>
            {!provider && <option value="">No providers</option>}
            {providers.map(name => <option key={name}>{name}</option>)}
          </select>
        </label>
        <label>Prompt
          <input name="prompt" defaultValue="Explain Python in one sentence." required />
        </label>
        <label className="fallback-switch"><input name="fallback" type="checkbox" defaultChecked /> Allow fallback</label>
      </fieldset>
      {provider ? <code>X-Tomato-Chaos: fail-provider={provider}</code>
        : <p>Use List providers to load the available providers.</p>}
      {primary && primary !== provider && provider &&
        <p>The selected model uses {primary}. It can succeed without triggering the simulated failure.</p>}
      {error && <p role="alert" className="error">{error}</p>}
      <div className="eval-result" role="status">
        {result ? <>
          <div className="row wrap">
            <strong>HTTP {result.status}</strong>
            <span>{result.ms} ms</span>
            {result.model && <strong>Responding model · {result.model}</strong>}
          </div>
          {result.requestId && <div>Request ID · {result.requestId}</div>}
          <pre>{result.json}</pre>
        </> : pending ? "Waiting for response…" : "Send a request to see the response."}
      </div>
    </form>
  )
}
