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
        id: "test",
        status: "active",
        masked_key: "****",
        hourly_budget: {budget_inr:100.25, consumed_inr:1, reserved_inr:0, available_inr:99.25, token_limit: 1000, consumed_tokens: 300, reserved_tokens: 100, available_tokens: 600},
      })
      return route.fulfill({ json: { api_key: "one-time-secret" } })
    })
    await page.goto("http://localhost/")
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
    await click("Revoke")
    await page.fill("#confirm", "QA")
    await withLoader(() => click("Revoke API key"))
    await page.locator(".status.off").waitFor()
    const revoked = page.locator('tr[data-status="revoked"]')
    assert.equal(await revoked.locator("button").count(), 0)
    assert.ok(await revoked.locator("td").first().evaluate(cell => Number(getComputedStyle(cell).opacity) < 1))
    assert.equal(await revoked.locator(".team-status").evaluate(cell => getComputedStyle(cell).opacity), "1")
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await gateway.evaluate(card => card.scrollWidth <= card.clientWidth))
    await click("Models")
    assert.ok(await gateway.isHidden())
    await page.getByText("10 RPM", { exact: true }).waitFor()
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
