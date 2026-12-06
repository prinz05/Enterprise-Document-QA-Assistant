import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect } from "@playwright/test";

const here = path.dirname(fileURLToPath(import.meta.url));

export const SAMPLE_DOC = path.resolve(here, "../../sample_docs/employee_handbook.md");
export const PASSWORD = "correct-horse-battery";

export function uniqueEmail(prefix = "user") {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}@example.com`;
}

export async function fillCredentials(page, email, password) {
  await page.locator('form.auth-card input[type="email"]').fill(email);
  await page.locator("form.auth-card .password-field input").fill(password);
}

export async function signUp(page, email = uniqueEmail(), password = PASSWORD) {
  await page.goto("/");
  await page.getByRole("button", { name: "No account? Create one" }).click();
  await fillCredentials(page, email, password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  return email;
}

export async function signIn(page, email, password) {
  await page.goto("/");
  await fillCredentials(page, email, password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

/** Upload the sample handbook and wait until it has been indexed. */
export async function uploadSampleDocument(page) {
  await page.locator('input[type="file"]').setInputFiles(SAMPLE_DOC);
  await expect(page.locator(".doc-item", { hasText: "employee_handbook.md" })).toContainText("chunks");
}

export async function ask(page, question) {
  await page.getByLabel("Your question").fill(question);
  await page.getByRole("button", { name: "Send" }).click();
}
