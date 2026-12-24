import { test, expect } from "@playwright/test";

test("upload, ask, inspect a trace, connect and revoke", async ({ page }) => {
  const name = "Browser test " + Date.now();
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await page.goto("/app");
  await button("New collection").click();
  await page.getByPlaceholder(/Collection name/).fill(name);
  await button("Create").click();
  await page.locator("input[type=file]").setInputFiles({
    name: "policy.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(
      "# Returns policy\n\nCustomers may return any book within thirty days of purchase.",
    ),
  });
  await expect(button("Delete")).toBeVisible();
  await page.goto("/app/chat");
  const ask = page.getByPlaceholder("Ask " + name + "…");
  await ask.fill("When may customers return a book?");
  await button("Ask").click();
  await expect(page.getByText(/supported by its sources/).first()).toBeVisible();
  await page.goto("/app/traces");
  await expect(page.getByText("node:critic", { exact: true })).toBeVisible();
  await page.goto("/app/evals");
  await expect(page.getByRole("heading", { name: /retrieval quality/i }).first()).toBeVisible();
  await page.goto("/app/connect");
  await page.getByLabel("Key name").fill(name);
  const revoke = page
    .getByRole("listitem")
    .filter({ hasText: name })
    .getByRole("button", { name: "Revoke" });
  await button("Create key").click();
  await expect(revoke).toBeVisible();
  await button("Cursor").click();
  await expect(page.locator("pre").first()).toContainText("Authorization");
  await revoke.click();
  await expect(page.locator("pre").first()).toContainText("sk_strata_…");
  await page.goto("/app");
  page.on("dialog", (d) => (d.message().includes(name) ? d.accept() : d.dismiss()));
  await button("Delete collection").click();
  await expect(page.getByText(name, { exact: true })).toHaveCount(0);
});

test("no page scrolls sideways on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const path of [
    "",
    "/app",
    "/app/chat",
    "/app/explore",
    "/app/evals",
    "/app/traces",
    "/app/connect",
  ]) {
    await page.goto(path || "/");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow, path || "/").toBeLessThanOrEqual(0);
  }
});
