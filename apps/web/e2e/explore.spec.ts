import { test, expect } from "@playwright/test";
test("reduced motion keeps real retrieval and chunk inspection available", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.locator("canvas")).toHaveCount(0);
  await page.goto("/app/explore");
  const cloud = page.getByLabel("Static PCA projection");
  await expect(cloud).toBeVisible();
  await page.getByLabel("Question to place").fill("freedom of speech");
  await page.getByRole("button", { name: "Place it" }).click();
  await expect(cloud.locator("line").first()).toBeAttached();
  await page.locator("aside ol button").first().click();
  await expect(page.getByRole("region", { name: "Passage", exact: true })).toBeVisible();
});
