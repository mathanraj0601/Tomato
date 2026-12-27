import { useState } from "react"
import { api, Catalog, Team } from "../api"
type Session = {
  client: ReturnType<typeof api>
  teams: Team[]
  catalog: Catalog
}

async function load(client: Session["client"]) {
  const [teams, catalog] = await Promise.all([client.teams(), client.models()])
  return { client, teams, catalog }
}

export function useControlPlane() {
  const [session, setSession] = useState<Session>()
  const [pending, setPending] = useState(0)
  const [error, setError] = useState("")

  async function track<T>(run: () => Promise<T>) {
    setPending((n) => n + 1)
    try {
      return await run()
    } finally {
      setPending((n) => n - 1)
    }
  }

  async function login(username: string, password: string) {
    const client = api("Basic " + btoa(username + ":" + password), track)
    setSession(await load(client))
  }

  async function refresh() {
    if (!session) return false
    setError("")
    try {
      setSession(await load(session.client))
      return true
    } catch (e) {
      setError(
        "Could not refresh. Displayed data may be outdated. " +
          (e as Error).message,
      )
      return false
    }
  }
  function logout() {
    setSession(undefined)
    setError("")
  }
  return { session, busy: pending > 0, error, login, logout, refresh }
}
export type ControlPlane = ReturnType<typeof useControlPlane>
