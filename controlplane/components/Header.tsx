export type Page = "keys" | "models" | "dashboard" | "eval"

export function Header({
  signedIn,
  page,
  setPage,
  logout,
}: {
  signedIn: boolean
  page: Page
  setPage: (value: Page) => void
  logout: () => void
}) {
  return (
    <header className="header">
      <div className="bar">
        <div className="brand">
          <svg viewBox="0 0 36 36" aria-hidden="true">
            <rect width="36" height="36" rx="10" fill="#c82e35" />
            <path
              d="M18 13c-8-6-14 1-11 10 2 7 8 8 11 6 3 2 9 1 11-6 3-9-3-16-11-10Z"
              fill="white"
            />
            <path d="m18 14-6-6 5 1 2-4 1 5 5-2-4 6Z" fill="#ffe2e2" />
          </svg>
          Tomato
        </div>
        <span className="workspace">Control plane</span>
        <div className="spacer" />
        {signedIn && (
          <>
            <span className="avatar">AD</span>
            <span className="admin-label">Admin</span>
            <button
              className="ghost"
              onClick={() => {
                logout()
                setPage("keys")
              }}
            >
              Sign out
            </button>
          </>
        )}
      </div>
      {signedIn && (
        <nav className="nav">
          <button
            className={page === "keys" ? "active" : ""}
            onClick={() => setPage("keys")}
          >
            API Keys
          </button>
          <button
            className={page === "models" ? "active" : ""}
            onClick={() => setPage("models")}
          >
            Models
          </button>
          <button
            className={page === "dashboard" ? "active" : ""}
            onClick={() => setPage("dashboard")}
          >
            Dashboard
          </button>
          <button
            className={page === "eval" ? "active" : ""}
            onClick={() => setPage("eval")}
          >
            Eval Endpoint
          </button>
        </nav>
      )}
    </header>
  )
}
