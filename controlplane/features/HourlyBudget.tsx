import type { Team } from "../api"

const number = new Intl.NumberFormat("en-US")
const format = (limit: number | null) =>
  limit === null ? "Unlimited" : number.format(limit)

export function HourlyBudget({ team }: { team: Team }) {
  const b = team.hourly_budget
  if (!b) return <small>Usage unavailable</small>
  const limit = b.token_limit
  const exhausted = b.available_tokens === 0
  const used = limit ? Math.min(100, b.consumed_tokens / limit * 100) : 0
  const held = limit ? Math.min(100 - used, b.reserved_tokens / limit * 100) : 0
  return (
    <div className="hourly-budget">
      <div className="row between">
        <strong className={exhausted ? "budget-alert" : ""}>
          {limit === null ? "Unlimited" : limit === 0 ? "Paused" :
            exhausted ? "Exhausted" : number.format(b.available_tokens!) + " left"}
        </strong>
      </div>
      {limit !== null && limit > 0 &&
        <div className="token-track" aria-hidden="true">
          <span style={{width: used + "%"}} />
          <span style={{width: held + "%"}} />
        </div>}
      <small>{number.format(b.consumed_tokens)} used · {number.format(b.reserved_tokens)} reserved</small>
      {limit !== null && <small>Limit {format(limit)} tokens</small>}
      {team.hourly_token_limit !== limit &&
        <small className="budget-next">Next hour · {format(team.hourly_token_limit)}</small>}
    </div>
  )
}
