import { useState } from "react"
import { useControlPlane } from "./hooks/useControlPlane"
import { Header, type Page } from "./components/Header"
import { EvalTesting } from "./features/EvalTesting"
import { LoadingOverlay } from "./components/LoadingOverlay"
import { LoginForm } from "./features/LoginForm"
import { CacheDashboard } from "./features/CacheDashboard"
import { Dashboard } from "./features/Dashboard"

export function App() {
  const { session, busy, error, login, logout, refresh } = useControlPlane()
  const [page, setPage] = useState<Page>("keys")
  return (
    <>
      <Header
        signedIn={!!session}
        page={page}
        setPage={setPage}
        logout={logout}
      />
      <main aria-busy={busy}>
        {session && page === "dashboard" ? (
          <CacheDashboard load={session.client.dashboard} />
        ) : session && page === "eval" ? (
          <EvalTesting catalog={session.catalog} sendEval={session.client.sendEval} />
        ) : session ? (
          <Dashboard
            {...session}
            models={page === "models"}
            refresh={refresh}
            error={error}
          />
        ) : (
          <LoginForm signIn={login} busy={busy} />
        )}
      </main>
      {busy && <LoadingOverlay />}
    </>
  )
}
