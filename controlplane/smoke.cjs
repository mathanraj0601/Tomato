const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright-core")
const assert = require("node:assert/strict")
async function run() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
  })
  try {
    const page = await browser.newPage()
    page.setDefaultTimeout(5000)
    const teams = []
    let gate,
      failNext = false
    await page.route("http://localhost/**", async (route) => {
      const request = route.request()
      const path = new URL(request.url()).pathname
      if (!path.startsWith("/v1/"))
        return route.fulfill({
          path: "dist" + (path === "/" ? "/index.html" : path),
        })
      if (path === "/v1/models" || request.method() === "POST") await gate
      if (failNext && path === "/v1/models") {
        failNext = false
        return route.fulfill({ status: 503, json: { detail: "Test failure" } })
      }
      if (path === "/v1/dashboard") {
        assert.match(request.headers().authorization, /^Basic /)
        return route.fulfill({ json: {
          as_of: "2026-12-27T12:00:00Z",
          distance_threshold: 0.07,
          last_31_days: { requests: 300, hits: 120 },
          last_1_hour: { requests: 0, hits: 0 },
          last_4_hours: { requests: 40, hits: 12 },
          last_24_hours: { requests: 120, hits: 30 },
        } })
      }
      const assigned = teams
        .filter((t) => t.status === "active")
        .reduce((n, t) => n + t.rpm, 0)
      if (path === "/v1/models")
        return route.fulfill({
          json: {
            models: [{ id: "Test", enabled: true }],
            assigned_rpm: assigned,
            available_rpm: Math.max(0, 10 - assigned),
          },
        })
      if (request.method() === "GET") return route.fulfill({ json: teams })
      if (path.endsWith("/revoke")) {
        teams[0].status = "revoked"
        return route.fulfill({ json: teams[0] })
      }
      teams.push({
        ...request.postDataJSON(),
        id: "59267750-11d4-4fb7-b49d-ab3459e63272",
        status: "active",
        masked_key: "****",
        hourly_budget: {budget_inr:100.25, consumed_inr:1, reserved_inr:0, available_inr:99.25, token_limit: 1000, consumed_tokens: 300, reserved_tokens: 100, available_tokens: 600},
      })
      return route.fulfill({ json: { api_key: "one-time-secret" } })
    })
    const checkLayout = async () => {
      const overflow = await page.locator("header, nav, main, .panel, .scroll, .modal-body, .modal-foot, .login, .toolbar").evaluateAll(
        nodes => nodes.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.className || el.tagName)
      )
      assert.deepEqual(overflow, [])
    }
    await page.goto("http://localhost/")
    await page.setViewportSize({ width: Number(process.env.SMOKE_WIDTH || 320), height: 740 })
    await checkLayout()
    const click = (name) =>
      page.getByRole("button", { name, exact: true }).click()
    async function withLoader(action) {
      let release
      gate = new Promise((resolve) => {
        release = resolve
      })
      const loader = page.getByRole("dialog", { name: "Loading" })
      await action()
      await loader.waitFor()
      await page.keyboard.press("Escape")
      assert.ok(await loader.isVisible())
      assert.ok(
        await loader.evaluate((el) => el.contains(document.activeElement)),
      )
      release()
      await loader.waitFor({ state: "hidden" })
    }
    await page.fill("#pass", "fixture")
    await withLoader(() => click("Sign in"))
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"])
    const gateway = page.getByRole("region", { name: "API base URL" })
    await click("Copy URL")
    await gateway.getByText("Copied", { exact: true }).waitFor()
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()),
      "https://tomato-beta-nine.vercel.app/v1")
    failNext = true
    await withLoader(() => click("Refresh"))
    await page.getByRole("alert").waitFor()
    await withLoader(() => click("Create API key"))
    await checkLayout()
    await page.fill("#team", "QA")
    await page.fill("#rpm", "12")
    const inr = page.locator("#inr")
    for (const field of [inr, page.locator("#hourly-limit")]) {
      assert.ok(await field.evaluate(input => input.validity.valueMissing))
      await field.fill("0")
      assert.ok(await field.evaluate(input => input.checkValidity()))
    }
    for (const value of ["-1", "1.555"]) {
      await inr.fill(value)
      assert.equal(await inr.evaluate(input => input.checkValidity()), false)
    }
    await inr.fill("100.25")
    await page.selectOption("#routing-policy", "speed")
    await page.fill("#hourly-limit", "1000")
    await page.fill("#topic", "Sports")
    await click("Add")
    await withLoader(() => page.locator("dialog .primary").click())
    await page.getByText("one-time-secret").waitFor()
    await checkLayout()
    await click("Done")
    assert.equal(teams[0].hourly_budget_inr, 100.25)
    assert.equal(teams[0].routing_policy, "speed")
    assert.deepEqual(teams[0].blocked_topics, ["Sports"])
    assert.equal(teams[0].hourly_token_limit, 1000)
    await page.getByText("600 left").waitFor()
    await page.getByText(/99.25 left/).waitFor()
    assert.equal(await page.getByRole("button", {name: /edit.*budget/i}).count(), 0)
    teams[0].hourly_budget.available_tokens = 0
    teams[0].hourly_budget.consumed_tokens = 900
    await click("Refresh")
    await page.getByText("Exhausted").waitFor()
    teams[0].hourly_budget.token_limit = null
    teams[0].hourly_budget.available_tokens = null
    await click("Refresh")
    await page.getByText("Not set", {exact:true}).waitFor()
    const active = page.locator('tr[data-status="active"]')
    assert.equal(await active.locator("td").first().evaluate(cell => getComputedStyle(cell).opacity), "1")
    await checkLayout()
    await click("Revoke")
    await checkLayout()
    await page.fill("#confirm", "QA")
    await withLoader(() => click("Revoke API key"))
    await page.locator(".status.off").waitFor()
    const revoked = page.locator('tr[data-status="revoked"]')
    assert.equal(await revoked.locator("button").count(), 0)
    assert.ok(await revoked.locator("td").first().evaluate(cell => Number(getComputedStyle(cell).opacity) < 1))
    assert.equal(await revoked.locator(".team-status").evaluate(cell => getComputedStyle(cell).opacity), "1")
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await gateway.evaluate(card => card.scrollWidth <= card.clientWidth))
    teams.push({
      ...teams[0],
      id: "194b9fdb-e48d-4328-a1b0-c709cba165b4",
      name: "eval-194b9fdbe48d4328a1b0c709cba165b4",
      status: "active",
      masked_key: "sk-tomato-****test",
      blocked_topics: ["politics", "crime", "additional topic"],
    })
    await click("Refresh")
    await active.waitFor()
    const checkCards = async () => {
      const fits = await page.locator(".scroll tbody tr").evaluateAll(rows =>
        rows.length > 0 && rows.every(row => row.scrollHeight <= row.clientHeight + 1)
      )
      assert.ok(fits, "Card content exceeds row height at " + page.viewportSize().width)
    }
    for (const width of [320, 390, 530, 768, 1024, 1100]) {
      await page.setViewportSize({ width, height: 844 })
      await checkLayout()
      await checkCards()
    }
    teams.pop()
    await click("Refresh")
    await active.waitFor({ state: "detached" })
    await page.setViewportSize({ width: 390, height: 844 })
    await click("Models")
    assert.ok(await gateway.isHidden())
    await page.getByText("10 RPM", { exact: true }).waitFor()
    await checkLayout()
    await checkCards()
    await click("Dashboard")
    await page.getByText("25.0%", { exact: true }).waitFor()
    assert.equal(await page.locator(".hit-ring").count(), 1)
    for (const [label, rate] of [
      ["Last 1 hour", "No requests"], ["Last 4 hours", "30.0%"],
      ["Last 31 days", "40.0%"], ["Last 24 hours", "25.0%"],
    ]) {
      await click(label)
      await page.getByText(rate, { exact: true }).waitFor()
    }
    await page.getByText("0.07", { exact: true }).waitFor()
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 844 })
      await checkLayout()
    }
    await click("Sign out")
    await page.locator("#pass").waitFor()
    console.log("Browser smoke test passed")
  } finally {
    await browser.close()
  }
}
run().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
