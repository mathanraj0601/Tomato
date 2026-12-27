import type { Catalog } from "../api"
export function Models({ catalog: c }: { catalog: Catalog }) {
  const price = (v: number | null) => (v == null ? "—" : v.toFixed(2))
  return (
    <section className="panel">
      <div className="pool-summary">
        <div>
          <span>Assigned to active teams</span>
          <strong>{c.assigned_rpm} RPM</strong>
        </div>
        <div>
          <span>
            Available to assign <span className="estimate-badge">Estimate</span>
          </span>
          <strong>
            {c.available_rpm === null
              ? "Unavailable"
              : c.available_rpm + " RPM"}
          </strong>
        </div>
      </div>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              {[
                "Model / Provider",
                "Tool calling",
                "Streaming",
                "Input / 1M",
                "Output / 1M",
                "Cached input / 1M",
                "Status",
              ].map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {c.models.map((m) => (
              <tr key={m.id}>
                <td>
                  <span className="model-name">{m.id}</span>
                  <span className="model-subtitle">{m.provider}</span>
                </td>
                <td>{m.supports_tool_calling ? "Yes" : "No"}</td>
                <td>{m.supports_streaming ? "Yes" : "No"}</td>
                <td>{price(m.input_price_per_million)}</td>
                <td>{price(m.output_price_per_million)}</td>
                <td>{price(m.cached_input_price_per_million)}</td>
                <td>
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
        One shared RPM limit per team. Estimates exclude revoked keys.
      </div>
    </section>
  )
}
