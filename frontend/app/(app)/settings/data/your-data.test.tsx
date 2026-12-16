import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import * as files from "@/lib/download";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi, type Handler } from "@/lib/testing/fake-client";

import { YourData } from "./your-data";

function open(answer: Handler) {
  const save = vi.spyOn(files, "saveFile").mockImplementation(() => undefined);
  const { client, sent } = fakeApi({ "GET /auth/me/export": answer });
  render(
    <SessionProvider client={client}>
      <YourData />
    </SessionProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Download my data" }));
  return { save, sent };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("download my data", () => {
  it("says that it is busy, then saves the zip under a name with the date only", async () => {
    const zip = new Blob(["PK"]);
    const { save, sent } = open(() => zip);
    expect(screen.getByRole("status").textContent).toContain("Keep this page open.");
    expect(screen.getByRole("button", { name: "Download my data" }).hasAttribute("disabled")).toBe(true);
    const name = expect.stringMatching(/^neuroscanai-data-\d{4}-\d\d-\d\d\.zip$/);
    await waitFor(() => expect(save).toHaveBeenCalledWith(name, zip, "application/zip"));
    expect(sent("GET /auth/me/export")).toHaveLength(1);
  });

  it("says why when it fails, saves nothing, and can be tried again", async () => {
    const { save } = open(() => {
      throw new ApiError(429, "Too many requests.", { retryAfter: 600 });
    });
    expect(await screen.findByText("Too many requests. Try again in 10 minutes.")).toBeDefined();
    expect(save).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Download my data" }).hasAttribute("disabled")).toBe(false);
  });
});
