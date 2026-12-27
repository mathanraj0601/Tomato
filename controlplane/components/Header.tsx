export function Header({
  signedIn,
  models,
  showModels,
  logout,
}: {
  signedIn: boolean
  models: boolean
  showModels: (value: boolean) => void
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
                showModels(false)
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
            className={!models ? "active" : ""}
            onClick={() => showModels(false)}
          >
            API Keys
          </button>
          <button
            className={models ? "active" : ""}
            onClick={() => showModels(true)}
          >
            Models
          </button>
        </nav>
      )}
    </header>
  )
}
