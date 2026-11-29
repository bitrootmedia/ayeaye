import { expect, test } from "@playwright/test";

import { createOrg, createTask, signUp, uniqueEmail } from "./helpers";

/**
 * Intake: paste a list, review the proposal, save.
 *
 * `scripts/e2e-intake.sh` proves the rules over HTTP — what's offered, what
 * each row may do, the mention count. What only a browser shows is the
 * point of the screen: every row arrives already kept, so saving a sorted
 * list is one click, and a line you've already got says so where you'll see
 * it, defaulting to a comment instead of a second copy.
 *
 * Works with or without a language model configured — it asserts nothing
 * about *where* a line was placed, only about what the screen does with it.
 */
test.describe("Intake", () => {
  test.setTimeout(180_000);

  test("every row starts kept, an existing task becomes a comment, one click saves", async ({
    page,
  }) => {
    await signUp(page, uniqueEmail("intake"));
    const stamp = Date.now();
    const orgId = await createOrg(page, `Chandlery ${stamp}`);
    await createTask(page, orgId, `Replace the bilge pump float switch ${stamp}`);

    await page.goto("/intake");
    await page
      .getByLabel("Your list")
      .fill(
        `Replace the bilge pump float switch ${stamp}\nOrder new mooring lines ${stamp}\n  - 12mm, two of them`,
      );
    await page.getByRole("button", { name: "Sort into tasks" }).click();

    // Both rows, both kept, without a single click on either.
    const keep = page.getByRole("checkbox", { name: /^Keep / });
    await expect(keep).toHaveCount(2, { timeout: 150_000 });
    for (const box of await keep.all()) await expect(box).toBeChecked();

    // The line that already exists is offered as a comment on it.
    await expect(page.getByText("Already a task:")).toHaveCount(1);
    await expect(
      page.getByRole("button", { name: "Comment to remind me" }),
    ).toHaveAttribute("aria-pressed", "true");

    // The new one has its detail line carried over.
    await page.getByRole("button", { name: "Details" }).click();
    await expect(page.getByLabel("Description")).toHaveValue("12mm, two of them");

    await page.getByRole("button", { name: /^Save 2/ }).click();
    await expect(page.getByText("Created")).toBeVisible();
    await expect(page.getByText("Commented on")).toBeVisible();
    await expect(
      page.getByRole("link", { name: `Order new mooring lines ${stamp}`, exact: true }),
    ).toBeVisible();

    await page.screenshot({ path: "artifacts/shots/intake-done.png", fullPage: true });
  });
});
