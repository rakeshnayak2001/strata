import { expect, test } from "@playwright/test";

test("the landing page drills to a recorded answer, declines one, and hands a question over", async ({
  page,
}) => {
  await page.goto("/");
  const result = page.getByRole("region", { name: "Where the answer is" });
  await expect(result).toContainText("Article 20");
  await page.getByRole("button", { name: "Official language?" }).click();
  await expect(result).toContainText("Article 343");
  await page.getByRole("button", { name: "GST on gold?" }).click();
  await expect(result).toContainText("Not in these documents");

  await page.getByLabel("Ask the Constitution of India").fill("What does Article 21 protect?");
  await page.getByRole("button", { name: /^Ask/ }).click();
  await expect(page).toHaveURL(/\/app\/chat/);
  await expect(page.getByRole("heading", { name: "What does Article 21 protect?" })).toBeVisible();
  await expect(page.getByText(/supported by its sources/)).toBeVisible();
  // The cited words are marked in the passage, and the layer they lie in is flagged.
  await expect(page.locator("mark").first()).toBeVisible();
  await expect(page.getByLabel("Documents in this collection, by size").first()).toContainText(
    "Article 21",
  );
});
