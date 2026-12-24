import path from "node:path";

import { expect, test } from "@playwright/test";

// A synthetic voice asking a question, then a pause, on repeat.
const clip = path.join(__dirname, "fixtures", "question.wav");
test.use({
  launchOptions: {
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      `--use-file-for-fake-audio-capture=${clip}`,
      "--autoplay-policy=no-user-gesture-required",
    ],
  },
});

test("talking over the answer interrupts it, and the new question ends by itself", async ({
  page,
}) => {
  await page.goto("/app/chat");
  await page.getByRole("button", { name: /Ask by voice/ }).click();
  await expect(page.getByRole("status")).toHaveText("Listening…");
  await page.waitForTimeout(900);
  await page.getByRole("button", { name: "Finish speaking" }).click();

  // Nobody presses anything from here on.
  const questions = page.locator("article");
  await expect(page.getByText("Interrupted.").first()).toBeVisible({ timeout: 15_000 });
  await expect(questions).toHaveCount(2);
  await expect(questions.last()).toContainText(/supported by its sources/, { timeout: 15_000 });
});
