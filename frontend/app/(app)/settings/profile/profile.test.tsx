import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import type { User } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, type Handler } from "@/lib/testing/fake-client";

import { Profile } from "./profile";

afterEach(cleanup);

const USER: User = {
  id: "u1",
  email: "clinician@example.com",
  full_name: null,
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
  photo_changed_at: null, suggest_two_factor: false,
};

function WhenSignedIn() {
  return useSession().user ? <Profile /> : null;
}

async function open(save: Handler) {
  let user = USER;
  const api = fakeApi({
    "GET /auth/me": () => user,
    "PUT /auth/me/name": (body) => {
      user = { ...user, ...(save(body) as Partial<User>) };
      return user;
    },
  });
  render(
    <SessionProvider client={api.client}>
      <WhenSignedIn />
    </SessionProvider>,
  );
  return { api, box: await screen.findByLabelText<HTMLInputElement>("Full name") };
}
const submit = () => fireEvent.click(screen.getByRole("button", { name: "Save name" }));

it("saves the name as the server tidied it, and removes it with an empty box", async () => {
  const { api, box } = await open((body) => {
    const { full_name } = body as { full_name: string };
    return { full_name: full_name.trim() || null };
  });
  fireEvent.change(box, { target: { value: " Dr. Example " } });
  submit();
  expect(await screen.findByText("Name saved.")).toBeDefined();
  expect(box.value).toBe("Dr. Example");
  expect(api.sent("PUT /auth/me/name")[0]!.body).toEqual({ full_name: " Dr. Example " });
  expect(api.sent("GET /auth/me")).toHaveLength(2);

  fireEvent.change(box, { target: { value: "" } });
  submit();
  expect(await screen.findByText(/^Name removed\./)).toBeDefined();
});

it("shows what is wrong with a name at the field, and any other problem above the button", async () => {
  let problem = new ApiError(422, "Too long.", { fieldErrors: { full_name: "Too long." } });
  const { box } = await open(() => {
    throw problem;
  });
  submit();
  expect(await screen.findByText("Too long.")).toBeDefined();
  expect(box.getAttribute("aria-invalid")).toBe("true");
  problem = new ApiError(0, "Cannot reach the server.");
  submit();
  expect(await screen.findByText("The name was not saved. Cannot reach the server.")).toBeDefined();
  expect(box.getAttribute("aria-invalid")).toBeNull();
});
