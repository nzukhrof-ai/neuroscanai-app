import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import * as files from "@/lib/download";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { YourData } from "./your-data";

const USER = {
  id: "u1",
  email: "clinician@example.com",
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
};
const EXPORT = "POST /auth/me/export";
const DELETE = "POST /auth/me/delete";

function Page() {
  const { status, reason } = useSession();
  if (status === "signed_in") return <YourData />;
  return <p>{`${status} ${reason ?? ""}`}</p>;
}

async function open(button: string, handlers: Record<string, Handler>, user: Partial<typeof USER> = {}) {
  const save = vi.spyOn(files, "saveFile").mockImplementation(() => undefined);
  const { client, sent } = fakeApi({ "GET /auth/me": () => ({ ...USER, ...user }), ...handlers });
  render(
    <SessionProvider client={client}>
      <Page />
    </SessionProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: button }));
  const dialog = within(screen.getByRole("dialog"));
  const type = (label: string, value: string) =>
    fireEvent.change(dialog.getByLabelText(label), { target: { value } });
  const confirm = (name: string) => fireEvent.click(dialog.getByRole("button", { name }));
  return { save, sent, dialog, type, confirm };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("download my data", () => {
  it("asks for the password, then saves the zip under a name with the date only", async () => {
    const zip = new Blob(["PK"]);
    const { save, sent, dialog, type, confirm } = await open("Download my data", { [EXPORT]: () => zip });
    confirm("Download");
    expect(dialog.getByText("Enter your password.")).toBeDefined();
    expect(dialog.queryByLabelText("Code")).toBeNull();
    expect(sent(EXPORT)).toHaveLength(0);

    type("Current password", "a long password");
    confirm("Download");
    expect(dialog.getByRole("status").textContent).toContain("Keep this page open.");
    const name = expect.stringMatching(/^neuroscanai-data-\d{4}-\d\d-\d\d\.zip$/);
    await waitFor(() => expect(save).toHaveBeenCalledWith(name, zip, "application/zip"));
    expect(sent(EXPORT).map((call) => call.body)).toEqual([{ password: "a long password", code: undefined }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText("The file was handed to your browser to save.")).toBeDefined();
  });

  it("asks for a code too when two-factor is on", async () => {
    const { sent, dialog, type, confirm } = await open(
      "Download my data",
      { [EXPORT]: () => new Blob(["PK"]) },
      { two_factor_enabled: true },
    );
    type("Current password", "a long password");
    confirm("Download");
    expect(dialog.getByText("Enter a code from the app, or a recovery code.")).toBeDefined();
    type("Code", " 123456 ");
    confirm("Download");
    await waitFor(() => expect(sent(EXPORT)).toHaveLength(1));
    expect(sent(EXPORT)[0]!.body).toEqual({ password: "a long password", code: "123456" });
  });

  it("says why when it fails, saves nothing, and can be tried again", async () => {
    const { save, dialog, type, confirm } = await open("Download my data", {
      [EXPORT]: () => {
        throw new ApiError(429, "Too many requests.", { retryAfter: 600 });
      },
    });
    type("Current password", "a long password");
    confirm("Download");
    expect(await dialog.findByText("Too many requests. Try again in 10 minutes.")).toBeDefined();
    expect(save).not.toHaveBeenCalled();
    expect(dialog.getByRole("button", { name: "Download" }).hasAttribute("disabled")).toBe(false);
  });
});

describe("delete my account", () => {
  it("needs the password and the box, then signs out and says why", async () => {
    const { sent, dialog, type, confirm } = await open("Delete my account", {
      [DELETE]: () => ({ status: 204, data: undefined }),
    });
    type("Current password", "a long password");
    confirm("Delete my account");
    expect(dialog.getByText("Tick the box to continue.")).toBeDefined();
    expect(sent(DELETE)).toHaveLength(0);

    fireEvent.click(dialog.getByRole("checkbox", { name: "I understand that this cannot be undone." }));
    confirm("Delete my account");
    expect(await screen.findByText("signed_out account_deleted")).toBeDefined();
    expect(sent(DELETE)[0]!.body).toEqual({ password: "a long password", code: undefined, confirm: true });
  });

  it("keeps the account and the dialog when the password is wrong", async () => {
    const { dialog, type, confirm } = await open("Delete my account", {
      [DELETE]: refuse(401, "Password is incorrect."),
    });
    type("Current password", "wrong");
    fireEvent.click(dialog.getByRole("checkbox"));
    confirm("Delete my account");
    expect(await dialog.findByText("Password is incorrect.")).toBeDefined();
  });

  it("without a password: no password field; an old sign-in offers to sign in again", async () => {
    const { dialog, confirm } = await open(
      "Delete my account",
      { [DELETE]: refuse(403, "For your security, sign in again before you do this.") },
      { has_password: false },
    );
    expect(dialog.queryByLabelText("Current password")).toBeNull();
    fireEvent.click(dialog.getByRole("checkbox"));
    confirm("Delete my account");
    expect(await dialog.findByRole("button", { name: "Sign in again" })).toBeDefined();
  });

  it("offers an admin no button, only what to do first", async () => {
    await open("Download my data", {}, { role: "admin", two_factor_enabled: true });
    expect(screen.queryByRole("button", { name: "Delete my account", hidden: true })).toBeNull();
    expect(screen.getByText(/Ask the system owner to change its role first/)).toBeDefined();
  });
});
