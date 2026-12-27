import type { Catalog, Team } from "../api"
import type { KeyForm } from "../hooks/useKeyForm"
import { X } from "lucide-react"
import { CopyValue } from "../components/CopyValue"

export function RevokeKeyFields({
  team,
  name,
  setName,
}: { team: Team } & Pick<KeyForm, "name" | "setName">) {
  return (
    <>
      <div>
        <strong>{team.name}</strong>
        <CopyValue value={team.name} />
        <small>{team.id}</small>
      </div>
      <p>
        New requests with this key will be rejected immediately. This releases{" "}
        {team.rpm} RPM.
      </p>
      <div className="field">
        <label htmlFor="confirm">Type the team name to confirm</label>
        <input
          id="confirm"
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <small>The name must match exactly, including capitalization.</small>
      </div>
    </>
  )
}

export function CreateKeyFields({
  catalog,
  form,
}: {
  catalog: Catalog
  form: KeyForm
}) {
  const { name, setName, rpm, setRpm } = form
  const available = catalog.available_rpm
  const enabled = catalog.models.filter((m) => m.enabled)
  return (
    <>
      <div className="field">
        <label htmlFor="team">Team name *</label>
        <input
          id="team"
          placeholder="e.g. Customer Support"
          maxLength={255}
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </div>
      <div className="field">
        <strong>Available models</strong>
        <div className="tags">
          {enabled.length
            ? enabled.map((m) => (
                <span className="tag" key={m.id}>
                  {m.id}
                </span>
              ))
            : "No models configured"}
        </div>
      </div>
      <div className="field">
        <label htmlFor="rpm">Team RPM limit *</label>
        <div className="rpm-control">
          <input
            id="rpm"
            required
            type="number"
            min="1"
            step="1"
            max="2147483647"
            value={rpm}
            onChange={(e) => setRpm(e.target.value)}
          />
          <span>requests / minute</span>
        </div>
        <small>
          {available === null
            ? "Available RPM estimate unavailable."
            : available +
              " RPM available. " +
              (Number(rpm) > available
                ? "This exceeds the estimate. You can still create the key."
                : Math.max(0, available - Number(rpm)) +
                  " RPM remaining after assignment.")}
        </small>
      </div>
      <div className="field">
        <label htmlFor="routing-policy">Routing policy</label>
        <select id="routing-policy" value={form.routingPolicy}
          onChange={(e) => form.setRoutingPolicy(e.target.value)}>
          <option value="">Gateway default</option>
          <option value="quality">Highest quality</option>
          <option value="speed">Lowest latency</option>
          <option value="cheapest">Lowest cost</option>
        </select>
        <small>Used for auto, unknown models and fallback.</small>
      </div>
      <div className="field">
        <label htmlFor="inr">Hourly budget (INR)</label>
        <input id="inr" type="number" min="0" step="0.01" max="9999999999.99"
          placeholder="Unlimited" value={form.inr} onChange={(e) => form.setInr(e.target.value)} />
        <small>Enter 0 to block paid calls. Leave blank for unlimited spending.</small>
      </div>
      <div className="field">
        <label htmlFor="hourly-limit">Hourly token limit</label>
        <input id="hourly-limit" type="number" min="0" step="1"
          max={Number.MAX_SAFE_INTEGER} placeholder="Unlimited"
          value={form.hourlyLimit} onChange={(e) => form.setHourlyLimit(e.target.value)} />
        <small>Resets each UTC hour. Enter 0 to block model calls.</small>
      </div>
      <TopicEditor form={form} />
    </>
  )
}

function TopicEditor({ form }: { form: KeyForm }) {
  const { topic, setTopic, topics, setTopics, setError, addTopic } = form
  return (
    <div className="field topics-field">
      <label htmlFor="topic">Blocked topics</label>
      <div className="topic-entry">
        <input
          id="topic"
          placeholder="Add a topic"
          value={topic}
          maxLength={100}
          disabled={topics.length >= 50}
          onChange={(e) => {
            setTopic(e.target.value)
            setError("")
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault()
              addTopic()
            }
          }}
        />
        <button type="button" onClick={addTopic} disabled={!topic.trim()}>
          Add
        </button>
      </div>
      <div id="topics" className="tags">
        {topics.map((t) => (
          <span className="tag" key={t}>
            <span className="tag-label">{t}</span>
            <button
              type="button"
              aria-label={"Remove " + t}
              onClick={() => setTopics(topics.filter((x) => x !== t))}
            >
              <X size={14} />
            </button>
          </span>
        ))}
      </div>
      <small>Topics are saved only. Semantic blocking is not active yet.</small>
    </div>
  )
}
