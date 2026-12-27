import { useState, FormEvent } from "react"
import { Eye, EyeOff } from "lucide-react"

export function LoginForm({
  signIn,
  busy,
}: {
  signIn: (name: string, password: string) => Promise<void>
  busy: boolean
}) {
  const [visible, reveal] = useState(false)
  const [error, setError] = useState("")

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setError("")
    try {
      await signIn(
        String(fields.get("username")),
        String(fields.get("password")),
      )
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <section className="login">
      <h2>Sign in to Tomato</h2>
      <p className="muted">Administrator access</p>
      <form onSubmit={login}>
        <div className="field">
          <label htmlFor="user">Username</label>
          <input
            id="user"
            name="username"
            autoComplete="username"
            defaultValue="admin"
            required
          />
        </div>
        <div className="field">
          <label htmlFor="pass">Password</label>
          <div className="password-control">
            <input
              id="pass"
              name="password"
              type={visible ? "text" : "password"}
              autoComplete="current-password"
              required
            />
            <button
              type="button"
              className="icon-button"
              aria-label={visible ? "Hide password" : "Show password"}
              onClick={() => reveal(!visible)}
            >
              {visible ? <EyeOff size={18} /> : <Eye size={18} />}
            </button>
          </div>
        </div>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </section>
  )
}
