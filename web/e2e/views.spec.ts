import { AxeBuilder } from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

// Each view against the demo cluster (recorded jobs, one per state), in light and dark, with
// axe's WCAG 2.2 AA checks, colour contrast included. Build first: `npm run test:e2e` does.
// Browsers are installed separately: `npx playwright install chromium`.

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']

async function noViolations(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(WCAG).analyze()
  expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(', ')}`)).toEqual([])
}

const problems: string[] = []
test.beforeEach(({ page }) => {
  problems.length = 0
  page.on('console', (m) => {
    if (m.type() === 'error') problems.push(m.text())
  })
  page.on('pageerror', (e) => problems.push(e.message))
})
test.afterEach(() => {
  // a Content-Security-Policy violation shows here, among others
  expect(problems).toEqual([])
})

for (const scheme of ['light', 'dark'] as const) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme })

    test('your work', async ({ page }) => {
      await page.goto('/')
      await expect(page.getByRole('heading', { level: 1, name: 'Your work' })).toBeVisible()
      const attention = page.getByRole('region', { name: 'Needs your attention' })
      await expect(attention.getByRole('list', { name: 'Jobs that need you' }).getByRole('listitem').first()).toContainText(
        'esm2-finetune',
      )
      await expect(attention.getByRole('list', { name: 'Waiting for your approval' })).toContainText('esm2-full')
      await expect(page.getByRole('row', { name: /esm2-finetune/ })).toContainText('3 of 10 epochs')
      await expect(page.getByText('Updating live')).toBeVisible()
      await noViolations(page)
    })

    test('job detail', async ({ page }) => {
      await page.goto('/jobs/demo/1001')
      await expect(page.getByRole('heading', { level: 1, name: 'esm2-finetune' })).toBeVisible()
      await expect(page.getByRole('region', { name: 'Is it working?' })).toContainText('Too big a GPU')
      await expect(page.getByRole('slider', { name: 'GPU busy' })).toBeVisible()
      await noViolations(page)
    })

    test('start from a template, with its cost', async ({ page }) => {
      await page.goto('/templates')
      await expect(page.getByRole('heading', { level: 1, name: 'Start from a template' })).toBeVisible()
      await page.getByRole('button', { name: 'Use pytorch-hf' }).click()
      await page.getByLabel('GPUs').fill('2')
      await page.getByRole('button', { name: 'Check it and show the cost' }).click()
      const cost = page.getByRole('region', { name: 'What it would cost' })
      await expect(cost).toContainText('It would wait for your approval')
      await expect(cost.getByRole('button', { name: 'Ask for approval to submit' })).toBeDisabled()
      await noViolations(page)
    })

    test('a failed job with its log', async ({ page }) => {
      await page.goto('/jobs/demo/1004')
      await expect(page.getByText(/Known error, line \d+: A Python package is missing/)).toBeVisible()
      await noViolations(page)
    })

    test('agent and cluster activity', async ({ page }) => {
      await page.goto('/activity')
      await expect(page.getByRole('heading', { level: 1, name: 'Agent and cluster activity' })).toBeVisible()
      const feed = page.getByRole('region', { name: 'What happened' })
      await expect(feed).toContainText('Ran hpcnav submit: submitted')
      await expect(feed).toContainText('Checkpoint saved')
      await expect(page.getByRole('button', { name: /^Approve/ })).toBeVisible()
      await expect(page.getByRole('button', { name: 'Stop everything my agent started…' })).toBeVisible()
      await noViolations(page)
    })

    test('alerts', async ({ page }) => {
      await page.goto('/alerts')
      await expect(page.getByRole('heading', { level: 1, name: 'Alerts' })).toBeVisible()
      await expect(page.getByRole('region', { name: 'Open' })).toContainText('stuck-start')
      await expect(page.getByRole('link', { name: /^Alerts \d+ open$/ })).toBeVisible()
      await noViolations(page)
    })

    test('data', async ({ page }) => {
      await page.goto('/data')
      await expect(page.getByRole('heading', { level: 1, name: 'Data' })).toBeVisible()
      await expect(page.getByRole('region', { name: 'Transfers' })).toContainText('All 6 files match by checksums')
      await noViolations(page)
    })

    test('cluster status', async ({ page }) => {
      await page.goto('/status')
      await expect(page.getByRole('region', { name: 'Demo cluster' })).toContainText('Your jobs waited')
      await noViolations(page)
    })

    test('settings', async ({ page }) => {
      await page.goto('/settings')
      await expect(page.getByRole('checkbox', { name: /Show verdicts/ })).toBeVisible()
      await noViolations(page)
    })
  })
}

test('works from the keyboard: skip link, pages, terms', async ({ page }) => {
  await page.goto('/')
  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Skip to the content' })).toBeFocused()
  await page.keyboard.press('Enter')
  await page.getByRole('link', { name: 'Cluster status' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { level: 1, name: 'Cluster status' })).toBeVisible()
  await page.goto('/jobs/demo/1001')
  const term = page.getByRole('region', { name: 'Is it working?' }).getByRole('button', { name: 'fraction' })
  await term.focus()
  await expect(page.getByRole('tooltip').filter({ hasText: 'A share of one GPU' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('tooltip').filter({ hasText: 'A share of one GPU' })).toBeHidden()
})

test('fits a phone without sideways scrolling', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  for (const path of ['/', '/jobs/demo/1001', '/templates', '/alerts', '/activity', '/data', '/status', '/settings']) {
    await page.goto(path)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    const [scroll, inner] = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth])
    expect(scroll, path).toBeLessThanOrEqual(inner)
  }
})

test('the GPU-hours export downloads a CSV', async ({ page }) => {
  await page.goto('/')
  const download = page.waitForEvent('download')
  await page.getByRole('link', { name: /Download GPU-hours/ }).click()
  expect((await download).suggestedFilename()).toMatch(/\.csv$/)
})
