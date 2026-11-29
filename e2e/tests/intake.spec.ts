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

  test("a divider groups a title with its description, and merge/split fix a wrong guess", async ({
    page,
  }) => {
    await signUp(page, uniqueEmail("intake-groups"));
    const stamp = Date.now();
    await createOrg(page, `Ropewalk ${stamp}`);

    await page.goto("/intake");
    await page
      .getByLabel("Your list")
      .fill(
        [
          `Rig the new halyards ${stamp}`,
          "The old ones chafed through at the masthead. Use the 10mm.",
          "Check the sheaves while up there.",
          "---",
          `Paint the tender ${stamp}`,
          "---",
          `Sand the hatch ${stamp}`,
        ].join("\n"),
      );
    await page.getByRole("button", { name: "Sort into tasks" }).click();

    // Three tasks, not seven lines: the sentences are the first one's description.
    const keep = page.getByRole("checkbox", { name: /^Keep / });
    await expect(keep).toHaveCount(3, { timeout: 150_000 });
    await expect(page.getByText("The old ones chafed through at the masthead.")).toBeVisible();

    // Wrong guess the other way: the third is really part of the second.
    await page.getByRole("button", { name: `Merge “Sand the hatch ${stamp}” into the task above` }).click();
    await expect(keep).toHaveCount(2);

    // And the first one's two lines were meant as separate tasks after all.
    await page
      .getByRole("button", { name: `Split “Rig the new halyards ${stamp}” into separate tasks` })
      .click();
    await expect(keep).toHaveCount(4);
    await expect(page.getByRole("textbox", { name: "Title" }).nth(1)).toHaveValue(
      "The old ones chafed through at the masthead. Use the 10mm.",
    );
  });

  test("rules are saved for next time, and switching every organisation off says how to fix it", async ({
    page,
  }) => {
    await signUp(page, uniqueEmail("intake-rules"));
    const org = `Sailloft ${Date.now()}`;
    await createOrg(page, org);

    await page.goto("/intake");
    await page.getByRole("button", { name: "Rules" }).click();
    const dialog = page.locator('[data-slot="dialog-content"]');
    await dialog.getByLabel("Your rules, in your own words").fill("Sails go to the loft.");
    await dialog.getByRole("checkbox", { name: `Sort into ${org}` }).click();
    await dialog.getByRole("button", { name: "Save rules" }).click();
    await expect(page.getByRole("heading", { name: "Rules saved", exact: true })).toBeVisible();

    await page.reload();
    await page.getByRole("button", { name: "Rules" }).click();
    await expect(dialog.getByLabel("Your rules, in your own words")).toHaveValue(
      "Sails go to the loft.",
    );
    await expect(dialog.getByRole("checkbox", { name: `Sort into ${org}` })).not.toBeChecked();
    await dialog.getByRole("button", { name: "Cancel" }).click();

    await page.getByLabel("Your list").fill("Patch the genoa");
    await page.getByRole("button", { name: "Sort into tasks" }).click();
    await expect(page.getByText(/switched off for intake/)).toBeVisible();
  });
});
