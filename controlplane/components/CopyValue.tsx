import { useState } from "react"
import { Copy } from "lucide-react"
export function CopyValue({ value }: { value: string }) {
  const [message, setMessage] = useState("")
  return (
    <button
      type="button"
      className="icon-button"
      aria-label="Copy"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value)
          setMessage("Copied")
        } catch {
          setMessage("Copy manually")
        }
        setTimeout(() => setMessage(""), 2000)
      }}
    >
      {message || <Copy size={15} />}
    </button>
  )
}
