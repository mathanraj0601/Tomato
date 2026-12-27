import { useState } from "react"
import { Plus, RefreshCw } from "lucide-react"
import type { ControlPlane } from "../hooks/useControlPlane"
import type { Team } from "../api"
import { TeamList } from "./TeamList"
import { Models } from "./Models"
import { KeyDialog } from "./KeyDialog"
import { GatewayCard } from "./GatewayCard"

type Props = NonNullable<ControlPlane["session"]> &
  Pick<ControlPlane, "refresh" | "error"> & { models: boolean }
export function Dashboard({
  client,
  teams,
  catalog,
  models,
  refresh,
  error,
}: Props) {
  const [modal, open] = useState<"create" | Team>()
  async function startCreate() {
    if (await refresh()) open("create")
  }
  return (
    <>
      <div className="row between wrap page-head">
        <div>
          <h1>{models ? "Models" : "API Keys"}</h1>
          <p className="muted">
            {models
              ? "Registered deployments, capabilities and token pricing."
              : "Manage team access, request limits and hourly token budgets."}
          </p>
        </div>
        <div className="row">
          <button aria-label="Refresh" onClick={() => refresh()}>
            <RefreshCw size={16} />
          </button>
          {!models && (
            <button className="primary" onClick={startCreate}>
              <Plus size={17} />
              Create API key
            </button>
          )}
        </div>
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <div hidden={models}>
        <GatewayCard />
        <TeamList teams={teams} onRevoke={open} />
      </div>
      {models && <Models catalog={catalog} />}
      {modal && (
        <KeyDialog
          team={modal === "create" ? undefined : modal}
          client={client}
          catalog={catalog}
          close={() => open(undefined)}
          refresh={() => refresh()}
        />
      )}
    </>
  )
}
