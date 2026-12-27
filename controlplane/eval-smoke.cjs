// Run against the local Vite dev server. All API calls are intercepted.
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright-core")
const assert = require("node:assert/strict")

async function run() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM })
  try {
    const page = await browser.newPage()
    page.setDefaultTimeout(5000)
    const calls = []
    await page.route("**/v1/**", route => {
      const request = route.request()
      const path = new URL(request.url()).pathname
      if (path === "/v1/teams") return route.fulfill({ json: [] })
      if (path === "/v1/models") return route.fulfill({ json: {
        models: [
          { id: "first", provider: "xAI", enabled: true },
          { id: "second", provider: "openai", enabled: true },
        ],
      } })
      if (path !== "/v1/chat/completions") return route.abort()
      const body = request.postDataJSON()
      calls.push({ body, headers: request.headers() })
      return route.fulfill({
        status: body.fallback ? 200 : 502,
        headers: { "X-Request-ID": "demo-id" },
        json: body.fallback ? { model: "second" } : { error: "Simulated provider failure." },
      })
    })
    await page.route("**/api/eval/**", route =>
      route.fulfill({ json: { providers: ["openai", "xAI"] } }))
    await page.goto("http://127.0.0.1:5173")
    const click = name => page.getByRole("button", { name, exact: true }).click()
    await page.fill("#pass", "fixture")
    await click("Sign in")
    await click("Eval Endpoint")
    const card = page.locator(".chaos-test")
    await card.getByLabel("Team API key").fill("test-key")
    const send = card.getByRole("button", { name: "Send" })
    await send.click()
    await card.getByText("HTTP 200").waitFor()
    assert.match(calls[0].headers.authorization, /^Basic /)
    assert.equal(calls[0].headers["x-tomato-team-key"], "test-key")
    assert.equal(calls[0].headers["x-tomato-chaos"], "fail-provider=xAI")
    assert.equal(calls[0].body.model, "first")
    assert.equal(calls[0].body.fallback, true)
    await card.getByText(/Responding model .*second/).waitFor()
    await card.getByText(/Request ID .*demo-id/).waitFor()
    await card.getByLabel("Requested model").selectOption("second")
    await card.getByLabel("Allow fallback").uncheck()
    await send.click()
    await card.getByText("HTTP 502").waitFor()
    assert.equal(calls[1].headers["x-tomato-chaos"], "fail-provider=openai")
    assert.equal(calls[1].body.fallback, false)
    assert.equal(calls.length, 2)
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await card.evaluate(el => el.scrollWidth <= el.clientWidth))
    console.log("Local chaos UI checks passed")
  } finally {
    await browser.close()
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
