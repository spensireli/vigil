// Reproduce screenshots against the isolated demo from docs/incident-workflow-demo.md.
// In a throwaway directory: npm install --no-save playwright; npx playwright install chromium; node capture-incident-workflow.cjs.
// Optional: DEMO_URL, PLAYWRIGHT_MODULE, CHROMIUM_EXECUTABLE, SCREENSHOT_DIR.
const assert = require('node:assert/strict')
const { mkdir } = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')

async function main() {
  const baseURL = process.env.DEMO_URL || 'http://127.0.0.1:6993'
  const output = process.env.SCREENSHOT_DIR || __dirname
  await mkdir(output, { recursive: true })
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE || undefined })
  try {
    const page = await browser.newPage({ baseURL, viewport: { width: 1480, height: 1040 }, timezoneId: 'UTC' })
    const panel = page.getByRole('region', { name: 'Incident workflow', exact: true })
    const shot = (locator, name) => locator.screenshot({ path: path.join(output, name), animations: 'disabled' })

    const happy = '/cases?case=demo-ir-workstation-happy'
    await page.goto(happy)
    await panel.or(page.getByRole('button', { name: 'Save and finish later' })).first().waitFor()
    if (new URL(page.url()).pathname === '/setup') {
      await page.getByRole('button', { name: 'Save and finish later' }).click()
      await page.waitForURL(url => url.pathname !== '/setup')
      await page.goto(happy)
    }
    await panel.getByText('Recovery verified', { exact: true }).waitFor()
    const skipTour = page.getByRole('button', { name: 'Skip tour' })
    if (await skipTour.isVisible()) {
      await skipTour.click()
      await skipTour.waitFor({ state: 'hidden' })
    }
    assert.match(await panel.innerText(), /Undo due · release not verified/)
    assert.match(await panel.innerText(), /Owned follow-up.*\n.*demo-ir-next/s)
    await shot(panel, '01-happy-path.png')
    await panel.getByRole('link', { name: 'Shift brief and decision' }).click()
    await panel.getByText('Closure decision and reviewed containment', { exact: true }).click()
    const decision = panel.locator('details').filter({ has: page.locator('summary').getByText('Closure decision and reviewed containment', { exact: true }) }).last()
    assert.match(await decision.innerText(), /Closing queues undo \(not proof of release\)/)
    await shot(decision, '02-close-review.png')

    await page.goto('/cases?case=demo-ir-workstation-degraded')
    await panel.getByText('Requested, not confirmed', { exact: true }).waitFor()
    assert.match(await panel.innerText(), /Recovery not verified/)
    assert.match(await panel.innerText(), /backup page delivered/)
    assert.match(await panel.innerText(), /closure blocked/)
    await shot(panel, '03-degraded-path.png')
    await panel.getByRole('link', { name: 'All closure blockers and evidence needed' }).click()
    const blockers = panel.locator('details').filter({ has: page.getByText('What blocks normal closure / next actions', { exact: true }) }).first()
    assert.match(await blockers.innerText(), /fresh isolating-state readback/)
    assert.match(await blockers.innerText(), /Restore heartbeat and attach proof of continuous coverage/)
    await shot(blockers, '04-closure-blockers.png')
    await panel.getByRole('link', { name: 'Checks and evidence' }).click()
    const recovery = panel.locator('details').filter({ has: page.locator('summary').getByText('Recovery checks and evidence', { exact: true }) }).last()
    const proof = recovery.getByRole('link', { name: /Evidence #/ }).last()
    const content = await proof.getAttribute('href')
    await proof.click()
    await page.locator(`${content}[open]`).getByText(/No heartbeat from minute 27 to 40/).waitFor()
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
