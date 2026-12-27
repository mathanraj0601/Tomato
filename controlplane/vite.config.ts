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
  server: { proxy: { ...local, "/api/eval/": local["/v1"] } },
  preview: { proxy: mode === "deployed" ? deployed : local },
}))
