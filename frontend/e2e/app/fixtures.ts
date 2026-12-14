import { expect, test as base, type Page } from "@playwright/test";

import { FakeApi } from "../support/fake-api";

// Every test gets a fresh fake API on its browser context (all tabs share it), and fails if a
// page logs an error: CSP refusals and React errors show up there. While signed out the browser
// also logs the API's expected 401 answers; tests that expect those say so.

export interface Fixtures {
  api: FakeApi;
  /** Console errors of every page in the test, checked when it ends. */
  consoleErrors: string[];
  /** Call when a 401 is part of what the test does (signed out, a wrong password). */
  allow401: () => void;
}

export function watch(page: Page, errors: string[], allow401: () => boolean) {
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    if (allow401() && /status of 401/.test(message.text())) return;
    errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));
}

export const test = base.extend<Fixtures & { expected401: { value: boolean } }>({
  expected401: async ({}, provide) => {
    await provide({ value: false });
  },
  allow401: async ({ expected401 }, provide) => {
    await provide(() => {
      expected401.value = true;
    });
  },
  api: async ({ context }, provide) => {
    const api = new FakeApi();
    await api.install(context);
    await provide(api);
  },
  consoleErrors: async ({ context, expected401 }, provide) => {
    const errors: string[] = [];
    for (const page of context.pages()) watch(page, errors, () => expected401.value);
    context.on("page", (page) => watch(page, errors, () => expected401.value));
    await provide(errors);
    expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
  },
  // Watch every test's pages, also in tests that do not ask for the list.
  page: async ({ page, consoleErrors }, provide) => {
    void consoleErrors;
    await provide(page);
  },
});

export { expect };
