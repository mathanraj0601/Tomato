import { useEffect, useState } from "react"
import { Clock3, RefreshCw, SlidersHorizontal } from "lucide-react"
import type { CacheStats } from "../api"

const ranges = [
  ["last_1_hour", "Last 1 hour"],
  ["last_4_hours", "Last 4 hours"],
  ["last_24_hours", "Last 24 hours"],
  ["last_31_days", "Last 31 days"],
] as const

function CacheChart({ stats }: { stats: CacheStats }) {
  const [range, selectRange] = useState<(typeof ranges)[number][0]>("last_24_hours")
  const { requests, hits } = stats[range]
  const percent = requests ? (100 * hits) / requests : 0
  return (
    <section className="panel cache-window">
      <h2>Cache performance</h2>
      <div className="cache-layout">
        <div className="cache-ranges" role="group" aria-label="Time range">
          <span><Clock3 size={16} />Time range</span>
          {ranges.map(([key, label]) => (
            <button key={key} type="button" aria-pressed={range === key} onClick={() => selectRange(key)}>
              {label}
            </button>
          ))}
        </div>
        <div className="cache-summary" aria-live="polite">
          <div className="hit-ring">
            <svg viewBox="0 0 120 120" aria-hidden="true">
              <circle cx="60" cy="60" r="54" />
              <circle cx="60" cy="60" r="54" pathLength="100" strokeDasharray={percent + " 100"} />
            </svg>
            <strong>{requests ? percent.toFixed(1) + "%" : "No requests"}</strong>
            {requests > 0 && <span>Hit rate</span>}
          </div>
          <dl>
            <div><dt>Requests</dt><dd>{requests.toLocaleString()}</dd></div>
            <div><dt>Cache hits</dt><dd>{hits.toLocaleString()}</dd></div>
          </dl>
        </div>
      </div>
    </section>
  )
}

export function CacheDashboard({ load }: { load: () => Promise<CacheStats> }) {
  const [stats, setStats] = useState<CacheStats>()
  const [revision, refresh] = useState(0)
  const [pending, setPending] = useState(true)
  const [error, setError] = useState("")

  useEffect(() => {
    let active = true
    setPending(true)
    setError("")
    load().then(data => {
      if (active) setStats(data)
    }).catch(() => {
      if (active) setError("Could not load cache statistics. Try refreshing.")
    }).finally(() => {
      if (active) setPending(false)
    })
    return () => { active = false }
  }, [load, revision])

  return (
    <>
      <div className="row between wrap page-head">
        <div>
          <h1>Dashboard</h1>
          <p className="muted">Semantic cache activity across all teams.</p>
        </div>
        <button disabled={pending} onClick={() => refresh(n => n + 1)}>
          <RefreshCw size={16} />{pending ? "Loading…" : "Refresh"}
        </button>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      {stats && (
        <div className="cache-grid">
          <section className="panel cache-threshold row wrap">
            <SlidersHorizontal size={20} />
            <div>
              <h3>Semantic distance threshold</h3>
              <p className="muted">Lower values require a closer match.</p>
            </div>
            <strong>{stats.distance_threshold ?? "Invalid configuration"}</strong>
          </section>
          <CacheChart stats={stats} />
          <div className="cache-note muted row between wrap">
            <span>Hit rate includes all requests, even those that bypassed the cache.</span>
            <span>Updated {new Date(stats.as_of).toLocaleString()}</span>
          </div>
        </div>
      )}
    </>
  )
}
