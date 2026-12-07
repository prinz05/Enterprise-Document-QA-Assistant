// Regenerates the pictures in docs/. Not part of the normal run:  SCREENSHOTS=1 npm run e2e -- screenshots
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { ADMIN } from "../playwright.config.js";
import { ask, signIn, signUp, uploadSampleDocument } from "./helpers.js";

const docs = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../docs");

test.skip(!process.env.SCREENSHOTS, "set SCREENSHOTS=1 to regenerate docs/screenshot.png and docs/admin.png");

test("chat and admin screenshots", async ({ page, browser }) => {
  // A colleague with a shared document, so the admin panel has something to show.
  const colleague = await browser.newContext();
  const colleaguePage = await colleague.newPage();
  await signUp(colleaguePage, "priya.nair@example.com");
  await uploadSampleDocument(colleaguePage);
  await colleague.close();

  await signUp(page, "alex.morgan@example.com");
  await uploadSampleDocument(page);
  await ask(page, "How many PTO days can I carry over?");
  await expect(page.locator(".msg.assistant").last().locator(".sources")).toBeVisible();
  await page
    .locator(".msg.assistant")
    .last()
    .getByRole("button", { name: /employee_handbook\.md/ })
    .first()
    .click();
  await page.locator(".msg.assistant").last().getByRole("button", { name: "Good answer" }).click();
  await expect(page.getByText("Thanks for the feedback")).toBeVisible();
  await page.screenshot({ path: path.join(docs, "screenshot.png") });
  await page.getByRole("button", { name: "Sign out" }).click();

  await signIn(page, ADMIN.email, ADMIN.password);
  await page.getByRole("button", { name: "Admin panel" }).click();
  await page.getByLabel("Email address to invite").fill("sam.rivera@example.com");
  await page.getByRole("button", { name: "Invite", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "We emailed an invitation" })).toBeVisible();
  await page.screenshot({ path: path.join(docs, "admin.png"), fullPage: true });
});
