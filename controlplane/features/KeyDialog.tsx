import { FormEvent, useState, useRef, useEffect } from "react"
import { X } from "lucide-react"
import type { api, Catalog, Team } from "../api"
import { CopyValue } from "../components/CopyValue"
import { CreateKeyFields, RevokeKeyFields } from "./KeyFields"
import { useKeyForm } from "../hooks/useKeyForm"

type Props = {
  team?: Team
  client: ReturnType<typeof api>
  catalog: Catalog
  close: () => void
  refresh: () => void
}
export function KeyDialog({ team, client, catalog, close, refresh }: Props) {
  const form = useKeyForm()
  const { name, rpm, topic, topics, error, setError } = form
  const dialog = useRef<HTMLDialogElement>(null)
  const [secret, setSecret] = useState("")
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    dialog.current?.showModal()
  }, [])
  const title = secret
    ? "API key created"
    : team
      ? "Revoke API key"
      : "Create API key"
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (busy || secret) return
    setBusy(true)
    setError("")
    try {
      if (team) {
        await client.revoke(team.id, name)
        close()
      } else {
        const labels = topic.trim() ? [...topics, topic.trim()] : topics
        const result = await client.create(name.trim(), Number(rpm), labels, form.routingPolicy,
          form.inr === "" ? null : Number(form.inr),
          form.hourlyLimit === "" ? null : Number(form.hourlyLimit))
        setSecret(result.api_key)
      }
      refresh()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <dialog
      ref={dialog}
      className={team || secret ? "compact" : ""}
      aria-labelledby="title"
      onCancel={(e) => {
        e.preventDefault()
        if (!busy) close()
      }}
    >
      <div className="modal-head">
        <h2 className="spacer" id="title">
          {title}
        </h2>
        <button
          className="icon-button"
          aria-label="Close"
          disabled={busy}
          onClick={close}
        >
          <X size={18} />
        </button>
      </div>
      {secret ? (
        <>
          <div className="modal-body">
            <p>
              Save this key for <strong>{name.trim()}</strong> now. You won’t be
              able to see it again.
            </p>
            <div className="row">
              <code className="secret">{secret}</code>
              <CopyValue value={secret} />
            </div>
          </div>
          <div className="modal-foot">
            <button className="primary" onClick={close}>
              Done
            </button>
          </div>
        </>
      ) : (
        <form onSubmit={submit}>
          <div className="modal-body">
            {team ? (
              <RevokeKeyFields team={team} name={name} setName={form.setName} />
            ) : (
              <CreateKeyFields catalog={catalog} form={form} />
            )}
            {error && (
              <p role="alert" className="error">
                {error}
              </p>
            )}
          </div>
          <div className="modal-foot">
            <button type="button" disabled={busy} onClick={close}>
              Cancel
            </button>
            <button
              className="primary"
              disabled={
                busy || (team ? name !== team.name : !name.trim() || !rpm)
              }
            >
              {busy ? "Saving…" : title}
            </button>
          </div>
        </form>
      )}
    </dialog>
  )
}
