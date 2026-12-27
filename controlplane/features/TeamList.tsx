import { useState } from "react"
import { Search, Ban, ChevronDown } from "lucide-react"
import type { Team } from "../api"
import { HourlyBudget } from "./HourlyBudget"
import { CopyValue } from "../components/CopyValue"

const columns = [
  "Team / ID",
  "API key",
  "RPM",
  "Policy",
  "Hourly INR",
  "Hourly tokens",
  "Blocked topics",
  "Status",
  "Action",
]

export function TeamList({
  teams,
  onRevoke,
}: {
  teams: Team[]
  onRevoke: (team: Team) => void
}) {
  const [query, search] = useState("")
  const [filter, select] = useState("all")
  const rows = teams.filter(
    (t) =>
      (filter === "all" || filter === t.status) &&
      (t.name + " " + t.id).toLowerCase().includes(query.trim().toLowerCase()),
  )
  return (
    <section className="panel">
      <div className="toolbar">
        <label className="search">
          <Search />
          <input
            aria-label="Search teams"
            placeholder="Search team or ID"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </label>
        <div className="status-filter">
          <select
            aria-label="Status"
            value={filter}
            onChange={(e) => select(e.target.value)}
          >
            <option value="all">All statuses</option>
            <option value="active">Active</option>
            <option value="revoked">Revoked</option>
          </select>
          <ChevronDown size={16} aria-hidden="true" />
        </div>
        <div className="spacer" />
        <span className="muted">
          {teams.filter((t) => t.status === "active").length} active keys
        </span>
      </div>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              {columns.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => (
              <tr key={t.id} data-status={t.status}>
                <td data-label={columns[0]}>
                  <strong>{t.name}</strong>
                  <div className="row">
                    <small>{t.id}</small>
                    {t.status === "active" && <CopyValue value={t.id} />}
                  </div>
                </td>
                <td data-label={columns[1]}>
                  <code>{t.masked_key}</code>
                </td>
                <td data-label={columns[2]} className="team-rpm">
                  {t.rpm}
                  <small>
                    {t.status === "active" ? "Shared limit" : "Previous limit"}
                  </small>
                </td>
                <td data-label={columns[3]}>{t.routing_policy}</td>
                <td data-label={columns[4]}><InrBudget team={t} /></td>
                <td data-label={columns[5]}>
                  <HourlyBudget team={t} />
                </td>
                <td data-label={columns[6]}>
                  <div className="tags">
                    {t.blocked_topics.length
                      ? t.blocked_topics.map((x) => (
                          <span className="tag" key={x}>
                            {x}
                          </span>
                        ))
                      : "None"}
                  </div>
                </td>
                <td data-label={columns[7]} className="team-status">
                  <span
                    className={"status " + (t.status === "active" ? "" : "off")}
                  >
                    {t.status === "active" ? "Active" : "Revoked"}
                  </span>
                </td>
                <td data-label={columns[8]}>
                  {t.status === "active" ? (
                    <button className="danger" onClick={() => onRevoke(t)}>
                      <Ban size={15} />
                      Revoke
                    </button>
                  ) : (
                    "—"
                  )}
                </td>
              </tr>
            ))}
            {!rows.length && (
              <tr>
                <td colSpan={9}>
                  {teams.length
                    ? "No matching teams."
                    : "Create your first API key to get started."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="footer muted">
        <span>
          {rows.length} of {teams.length} keys
        </span>
        Both budgets reset on the hour (UTC). Refresh for current usage.
      </div>
    </section>
  )
}

const money = new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", maximumFractionDigits: 10,
})

function InrBudget({ team }: { team: Team }) {
  const b = team.hourly_budget
  if (!b) return <small>Usage unavailable</small>
  const limit = (n: number | null) => n == null ? "Not set" : money.format(n)
  return <div className="hourly-budget">
    <strong className={b.available_inr === 0 ? "budget-alert" : ""}>
      {b.available_inr == null ? "Not set" : money.format(b.available_inr) + " left"}
    </strong>
    <small>{money.format(b.consumed_inr)} spent / {limit(b.budget_inr)}</small>
    <small>{money.format(b.reserved_inr)} reserved</small>
    {b.budget_inr !== team.hourly_budget_inr &&
      <small className="budget-next">Next hour {limit(team.hourly_budget_inr)}</small>}
  </div>
}
