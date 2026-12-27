import { defineConfig } from "vite"
import { rewrites } from "./vercel.json"

const local = { "/v1": "http://127.0.0.1:8000" }
const deployed = Object.fromEntries(
  rewrites.map(({ source, destination }) => [
    "^" + source.replace(":id", "[^/]+") + "(?:\\?|$)",
    { target: new URL(destination).origin, changeOrigin: true },
  ]),
)

export default defineConfig(({ mode }) => ({
  server: { proxy: local },
  preview: { proxy: mode === "deployed" ? deployed : local },
}))
