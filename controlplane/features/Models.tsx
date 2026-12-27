import type { Catalog } from "../api"
const columns = [
  "Model / Provider",
  "Tool calling",
  "Streaming",
  "Input / 1M",
  "Output / 1M",
  "Cached input / 1M",
  "Status",
]

export function Models({ catalog: c }: { catalog: Catalog }) {
  const price = (v: number | null) => (v == null ? "—" : v.toFixed(2))
  return (
    <section className="panel">
      <div className="pool-summary">
        <div>
          <span>Assigned to active teams</span>
          <strong>{c.assigned_rpm} RPM</strong>
        </div>
        {c.available_rpm !== null && (
          <div>
            <span>
              Available to assign <span className="estimate-badge">Estimate</span>
            </span>
            <strong>{c.available_rpm} RPM</strong>
          </div>
        )}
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
            {c.models.map((m) => (
              <tr key={m.id}>
                <td data-label={columns[0]}>
                  <span className="model-name">{m.id}</span>
                  <span className="model-subtitle">{m.provider}</span>
                </td>
                <td data-label={columns[1]}>{m.supports_tool_calling ? "Yes" : "No"}</td>
                <td data-label={columns[2]}>{m.supports_streaming ? "Yes" : "No"}</td>
                <td data-label={columns[3]}>{price(m.input_price_per_million)}</td>
                <td data-label={columns[4]}>{price(m.output_price_per_million)}</td>
                <td data-label={columns[5]}>{price(m.cached_input_price_per_million)}</td>
                <td data-label={columns[6]}>
                  <span className={"status " + (m.enabled ? "" : "off")}>
                    {m.enabled ? "Configured" : "Unavailable"}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="footer muted">
        One shared RPM limit per team. Revoked keys are excluded.
      </div>
    </section>
  )
}
