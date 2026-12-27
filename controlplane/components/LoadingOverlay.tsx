import { useLayoutEffect, useRef } from "react"
import { LoaderCircle } from "lucide-react"
import "./LoadingOverlay.css"

export function LoadingOverlay() {
  const ref = useRef<HTMLDialogElement>(null)
  // A native modal keeps the entire page inert, including any open key dialog.
  useLayoutEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={ref}
      className="loading-overlay"
      aria-label="Loading"
      onCancel={(e) => e.preventDefault()}
    >
      <div role="status">
        <LoaderCircle aria-hidden="true" size={24} />
        Loading…
      </div>
    </dialog>
  )
}
