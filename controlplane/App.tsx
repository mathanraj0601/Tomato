import { useState } from "react"
import { useControlPlane } from "./hooks/useControlPlane"
import { Header } from "./components/Header"
import { LoadingOverlay } from "./components/LoadingOverlay"
import { LoginForm } from "./features/LoginForm"
import { Dashboard } from "./features/Dashboard"

export function App() {
  const { session, busy, error, login, logout, refresh } = useControlPlane()
  const [models, showModels] = useState(false)
  return (
    <>
      <Header
        signedIn={!!session}
        models={models}
        showModels={showModels}
        logout={logout}
      />
      <main aria-busy={busy}>
        {session ? (
          <Dashboard
            {...session}
            models={models}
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
