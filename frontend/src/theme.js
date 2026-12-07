/**
 * Light or dark: follows the system until the user picks one with the button, then remembers the choice.
 * The result is written to <html data-theme="…">, which the stylesheet reads.
 */
import { useSyncExternalStore } from "react";

const KEY = "theme";
const listeners = new Set();

const darkQuery = () => globalThis.window?.matchMedia?.("(prefers-color-scheme: dark)");
const systemTheme = () => (darkQuery()?.matches ? "dark" : "light");

function savedTheme() {
  try {
    const value = localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null; // storage can be blocked; the button still works until the page is reloaded
  }
}

let chosen = savedTheme();

export const currentTheme = () => chosen ?? systemTheme();

function apply() {
  document.documentElement.dataset.theme = currentTheme();
  listeners.forEach((listener) => listener());
}

export function initTheme() {
  apply();
  darkQuery()?.addEventListener("change", apply);
}

export function toggleTheme() {
  const next = currentTheme() === "dark" ? "light" : "dark";
  chosen = next === systemTheme() ? null : next; // back in step with the system: follow it again
  try {
    if (chosen) localStorage.setItem(KEY, chosen);
    else localStorage.removeItem(KEY);
  } catch {
    /* not remembered */
  }
  apply();
}

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const useTheme = () => useSyncExternalStore(subscribe, currentTheme, () => "light");
