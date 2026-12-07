import { expect, test } from "@playwright/test";
import { ADMIN } from "../playwright.config.js";
import { PASSWORD, ask, fillCredentials, signIn, signUp, uniqueEmail, uploadSampleDocument } from "./helpers.js";

test("sign up, stay signed in after a reload, sign out, sign in again", async ({ page, context }) => {
  const email = await signUp(page);

  // The session lives in an HttpOnly cookie that scripts cannot read, never in localStorage.
  const cookie = (await context.cookies()).find((c) => c.name === "docqa_session");
  expect(cookie?.httpOnly).toBe(true);
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }));
  expect(stored).not.toMatch(/eyJ/); // no JWT anywhere in storage

  await page.reload();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible(); // really signed out

  await signIn(page, email, PASSWORD);
});

test("a wrong password is refused with a message", async ({ page }) => {
  const email = await signUp(page);
  await page.getByRole("button", { name: "Sign out" }).click();
  await fillCredentials(page, email, "not-the-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText(/invalid|incorrect|wrong/i);
});

test("easy-to-guess passwords are refused when creating an account", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "No account? Create one" }).click();
  await fillCredentials(page, uniqueEmail("weak"), "password123");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("alert")).toContainText("too common");
  await expect(page.getByRole("alert")).not.toContainText("Value error"); // the raw validator prefix is hidden

  await fillCredentials(page, uniqueEmail("weak"), "12345678");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("alert")).toBeVisible();

  await fillCredentials(page, uniqueEmail("fine"), PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
});

test("upload a document, ask about it, and see where the answer came from", async ({ page }) => {
  await signUp(page);
  await uploadSampleDocument(page);

  await ask(page, "How many PTO days can I carry over?");
  const answer = page.locator(".msg.assistant").last();
  await expect(answer.locator(".sources")).toBeVisible(); // waits for the whole answer
  await expect(answer.getByRole("button", { name: /employee_handbook\.md/ }).first()).toBeVisible();

  // Opening a source shows the passage it came from.
  await answer
    .getByRole("button", { name: /employee_handbook\.md/ })
    .first()
    .click();
  await expect(answer.locator("blockquote")).toBeVisible();

  // So does the [n] marker inside the answer itself.
  await answer
    .getByRole("button", { name: /employee_handbook\.md/ })
    .first()
    .click(); // close it again
  await expect(answer.locator("blockquote")).toHaveCount(0);
  await answer.locator(".cite-marker").first().click();
  await expect(answer.locator("blockquote")).toBeVisible();

  // The conversation is kept.
  await expect(page.locator(".sidebar")).toContainText("Conversations");
});

test("an answer can be rated, and the rating is still there after a reload", async ({ page }) => {
  await signUp(page);
  await uploadSampleDocument(page);
  await ask(page, "How many PTO days can I carry over?");
  const answer = page.locator(".msg.assistant").last();
  await expect(answer.locator(".sources")).toBeVisible();

  const good = answer.getByRole("button", { name: "Good answer" });
  const bad = answer.getByRole("button", { name: "Bad answer" });
  await good.click();
  await expect(good).toHaveAttribute("aria-pressed", "true");
  await bad.click(); // changing your mind
  await expect(bad).toHaveAttribute("aria-pressed", "true");
  await expect(good).toHaveAttribute("aria-pressed", "false");
  await expect(answer).toContainText("Thanks for the feedback");

  await page.reload();
  await page.locator(".sidebar li button.link").first().click();
  const reloaded = page.locator(".msg.assistant").last();
  await expect(reloaded.getByRole("button", { name: "Bad answer" })).toHaveAttribute("aria-pressed", "true");

  await reloaded.getByRole("button", { name: "Bad answer" }).click(); // pressing it again takes it back
  await expect(reloaded.getByRole("button", { name: "Bad answer" })).toHaveAttribute("aria-pressed", "false");
});

test("a streaming answer does not pull the reader back down after they scroll up", async ({ page }) => {
  // A hand-driven answer stream, so the test decides when each piece arrives.
  await page.addInitScript(() => {
    const realFetch = window.fetch.bind(window);
    window.fetch = (url, options) => {
      if (!String(url).includes("/api/chat/stream")) return realFetch(url, options);
      const body = new ReadableStream({
        start(controller) {
          window.pushToken = (text) =>
            controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ type: "token", text })}\n\n`));
        },
      });
      return Promise.resolve(new Response(body, { headers: { "Content-Type": "text/event-stream" } }));
    };
  });
  await signUp(page);
  await ask(page, "Tell me everything");

  const box = page.locator(".messages");
  const fromBottom = () => box.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);
  const push = (count) => page.evaluate((n) => window.pushToken("A long line.\n\n".repeat(n)), count);

  await push(60);
  await expect.poll(fromBottom).toBeLessThan(5); // follows while the reader is at the bottom

  await box.evaluate((el) => el.scrollTo(0, 0));
  await page.waitForTimeout(100); // let the scroll event arrive
  await push(20);
  await expect(page.locator(".msg.assistant p")).toHaveCount(80);
  expect(await box.evaluate((el) => el.scrollTop)).toBe(0); // left where the reader put it
});

test("a failed question can be retried, and the answer can be copied", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await signUp(page);
  await uploadSampleDocument(page);

  // The first attempt fails; the retry reaches the real backend.
  await page.route("**/api/chat/stream", (route) => route.abort(), { times: 1 });
  await ask(page, "How many PTO days can I carry over?");
  await page.getByRole("button", { name: "Retry" }).click();

  const answer = page.locator(".msg.assistant").last();
  await expect(answer.locator(".sources")).toBeVisible();
  await expect(page.locator(".msg.user")).toHaveCount(1); // the question is not repeated
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);

  await answer.getByRole("button", { name: "Copy" }).click();
  await expect(answer.getByRole("button", { name: "Copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("[1]");
});

const LIGHT = "rgb(246, 247, 249)";
const DARK = "rgb(18, 21, 28)";
const background = (page) => () => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);

test("dark mode follows the system setting", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await expect.poll(background(page)).toBe(LIGHT);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect.poll(background(page)).toBe(DARK);
});

test("the sun and moon button switches the theme and the choice is remembered", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect.poll(background(page)).toBe(DARK);

  await page.reload();
  await expect.poll(background(page)).toBe(DARK); // kept although the system is light

  await signUp(page); // the chat has the button too
  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect.poll(background(page)).toBe(LIGHT);

  // Back in step with the system, so it follows the system again.
  await page.emulateMedia({ colorScheme: "dark" });
  await expect.poll(background(page)).toBe(DARK);
});

test("the sign-in background is left out when reduced motion is requested", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".auth-backdrop canvas")).toHaveCount(1);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(page.locator(".auth-backdrop")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
});

test("one person's private documents are invisible to another", async ({ page, browser }) => {
  await signUp(page);
  await uploadSampleDocument(page); // private by default

  const other = await browser.newContext();
  const otherPage = await other.newPage();
  await signUp(otherPage);
  await expect(otherPage.locator(".sidebar")).toContainText("No documents yet");
  await expect(otherPage.locator(".sidebar")).not.toContainText("employee_handbook.md");
  await other.close();
});

test("an administrator invites someone by email, who then joins from the link", async ({ page, browser }) => {
  await signIn(page, ADMIN.email, ADMIN.password);
  await page.getByRole("button", { name: "Admin panel" }).click();

  const invitee = uniqueEmail("invited");
  await page.getByLabel("Email address to invite").fill(invitee);
  await page.getByRole("button", { name: "Invite", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "We emailed an invitation" })).toContainText(invitee);

  const link = await page.locator(".invite-link").inputValue();
  expect(link).toContain("?invite=");

  const guest = await browser.newContext();
  const guestPage = await guest.newPage();
  await guestPage.goto(link);
  await expect(guestPage.getByText("You've been invited")).toBeVisible();
  await expect(guestPage.locator('form.auth-card input[type="email"]')).toHaveValue(invitee);
  await guestPage.locator("form.auth-card .password-field input").fill(PASSWORD);
  await guestPage.getByRole("button", { name: "Create account" }).click();
  await expect(guestPage.getByRole("button", { name: "Sign out" })).toBeVisible();
  await guest.close();

  // The invitation shows in the admin's audit log and the new person in the user list.
  await page.reload();
  await page.getByRole("button", { name: "Admin panel" }).click();
  await expect(page.getByRole("row", { name: new RegExp(`^${invitee}`) })).toBeVisible(); // in the user list
  await expect(page.getByRole("row", { name: new RegExp(`invited and emailed.*${invitee}`) })).toBeVisible();
});

test("people who are not administrators never see the admin panel", async ({ page }) => {
  await signUp(page);
  await expect(page.getByRole("button", { name: "Admin panel" })).toHaveCount(0);
});
