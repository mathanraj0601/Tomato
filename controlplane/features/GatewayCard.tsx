import { useEffect, useRef, useState } from "react"
import { Check, Copy, Globe2 } from "lucide-react"
import { rewrites } from "../vercel.json"

const baseUrl = new URL("/v1", rewrites[0].destination).href

export function GatewayCard() {
  const [feedback, setFeedback] = useState("")
  const url = useRef<HTMLElement>(null)

  useEffect(() => {
    if (!feedback) return
    const timer = window.setTimeout(() => setFeedback(""), 3000)
    return () => window.clearTimeout(timer)
  }, [feedback])

  async function copyUrl() {
    try {
      await navigator.clipboard.writeText(baseUrl)
      setFeedback("Copied")
    } catch {
      if (url.current) window.getSelection()?.selectAllChildren(url.current)
      setFeedback("Copy manually")
    }
  }

  return (
    <section className="gateway" aria-label="API base URL">
      <div className="gateway-info">
        <div className="gateway-label">
          <Globe2 size={17} aria-hidden="true" />
          API base URL
          <span>Production</span>
        </div>
        <code ref={url}>{baseUrl}</code>
        <p>Use this URL with your team’s API key in any OpenAI-compatible client.</p>
      </div>
      <button type="button" onClick={copyUrl}>
        {feedback === "Copied" ? <Check size={16} /> : <Copy size={16} />}
        <span aria-live="polite">{feedback || "Copy URL"}</span>
      </button>
    </section>
  )
}
