import { expect, test, type Page } from "@playwright/test";

/**
 * Needs an API with STT_PROVIDER=fake and TTS_PROVIDER=fake, seeded with the demo
 * corpus. Chromium's fake microphone plays beeps, and the fake speech-to-text
 * hears "What does Article 21 protect?" whatever is said.
 */

const talk = (page: Page) => page.getByRole("button", { name: /Ask by voice/ });
const finish = (page: Page) => page.getByRole("button", { name: "Finish speaking" });

async function open(page: Page) {
  await page.goto("/app/chat");
  await expect(talk(page)).toBeVisible();
  // Otherwise the fake microphone's beeps would interrupt the answer.
  await page.getByLabel("Interrupt by speaking").uncheck();
}

for (const [device, viewport] of [
  ["desktop", { width: 1280, height: 800 }],
  ["mobile", { width: 390, height: 844 }],
] as const) {
  test(`ask, interrupt and follow up by voice on ${device}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await open(page);

    // Tap to start, tap to finish.
    await talk(page).click();
    await expect(page.getByRole("status")).toHaveText("Listening…");
    await page.waitForTimeout(700);
    await finish(page).click();
    await expect(page.locator("article").getByText("What does Article 21 protect?")).toBeVisible();
    await expect(page.getByRole("status")).toHaveText("Speaking");
    const said = page.locator("[data-spoken]").first();
    await expect(said).toContainText("According to Article 21,");
    await expect(said).not.toContainText("[");
    await expect(said.locator("[aria-current=true]")).toBeVisible();
    await expect(page.locator("[data-lit]").first()).toBeAttached();

    // Hold to interrupt and ask again.
    await talk(page).hover();
    await page.mouse.down();
    await expect(page.getByRole("status")).toHaveText("Listening…");
    await expect(page.getByText("Interrupted.")).toBeVisible();
    await page.waitForTimeout(600);
    await page.mouse.up();
    await expect(page.locator("article").getByText("What does Article 21 protect?")).toHaveCount(2);
    await expect(page.getByText(/spoke after/)).toHaveCount(2);

    // Correct what was heard and ask again. The answer is spoken too.
    await page.getByRole("button", { name: "Edit", exact: true }).last().click();
    await page.getByLabel("Correct the transcript").fill("What does Article 14 say?");
    await page.getByRole("button", { name: "Ask again" }).click();
    await expect(page.locator("[data-spoken]").last()).toContainText("According to Article 14,");
    await expect(page.locator("[data-lit]")).toHaveCount(0, { timeout: 20_000 }); // finished

    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(width).toBeLessThanOrEqual(viewport.width);
  });
}

test("a blocked microphone explains itself and typing still works", async ({ browser }) => {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () =>
      Promise.reject(new DOMException("denied", "NotAllowedError"));
  });
  await page.goto("/app/chat");
  await talk(page).click();
  await expect(page.getByText(/Microphone access is blocked/)).toBeVisible();
  await page.getByPlaceholder(/^Ask /).fill("What does Article 21 protect?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText(/supported by its sources/).first()).toBeVisible();
  await context.close();
});

test("a browser without audio recording keeps typing and says why", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "mediaDevices", { value: undefined });
  });
  await page.goto("/app/chat");
  await expect(page.getByText(/can't record audio/)).toBeVisible();
  await expect(talk(page)).toHaveCount(0);
  await expect(page.getByPlaceholder(/^Ask /)).toBeEnabled();
});
