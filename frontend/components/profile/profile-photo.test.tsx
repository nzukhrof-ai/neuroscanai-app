import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { DoctorCard } from "@/components/dashboard/doctor-card";
import type { User } from "@/lib/api/auth";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { PhotoEditor } from "./photo-editor";

// The profile photo (D248). Made-up bytes only.

const USER: User = {
  id: "u1",
  email: "clinician@example.com",
  full_name: "Dr. Example",
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
  photo_changed_at: null, suggest_two_factor: false,
};
const FIRST = "2026-12-29T10:00:00Z";
const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, ...new Array<number>(60).fill(0)]);

let made: string[] = [];
let released: string[] = [];
beforeEach(() => {
  made = [];
  released = [];
  vi.spyOn(URL, "createObjectURL").mockImplementation(() => {
    made.push(`blob:photo-${made.length + 1}`);
    return made.at(-1)!;
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation((url) => void released.push(url));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function Shown({ card }: { card: boolean }) {
  const { user } = useSession();
  if (!user) return null;
  return card ? <DoctorCard user={user} summary={null} /> : <PhotoEditor user={user} />;
}

async function open({ card = false, photo = null as string | null, handlers = {} as Record<string, Handler> } = {}) {
  let user = { ...USER, photo_changed_at: photo };
  const change = (at: string | null) => () => (user = { ...user, photo_changed_at: at });
  const api = fakeApi({
    "GET /auth/me": () => user,
    "GET /auth/me/photo": () => JPEG.buffer,
    "PUT /auth/me/photo": change(FIRST),
    "DELETE /auth/me/photo": change(null),
    ...handlers,
  });
  const view = render(
    <SessionProvider client={api.client}>
      <Shown card={card} />
    </SessionProvider>,
  );
  await screen.findByRole("button", { name: photo ? /^Change/ : /^Add/ });
  return { api, view };
}
const choose = (file: File) => fireEvent.change(screen.getByLabelText("Profile photo file"), { target: { files: [file] } });
const picture = (view: { container: HTMLElement }) => view.container.querySelector("[data-photo]")!;

it("adds a photo, shows it, and removes it again", async () => {
  const { api, view } = await open();
  expect(picture(view).getAttribute("data-photo")).toBe("none");
  expect(api.sent("GET /auth/me/photo")).toHaveLength(0); // there is none to ask for
  expect(screen.queryByRole("button", { name: "Remove photo" })).toBeNull();

  const file = new File([JPEG], "me.jpg", { type: "image/jpeg" });
  choose(file);
  expect(await screen.findByText("Photo saved.")).toBeDefined();
  expect(api.sent("PUT /auth/me/photo")[0]!.body).toBe(file);
  await waitFor(() => expect(picture(view).querySelector("img")?.getAttribute("src")).toBe("blob:photo-1"));

  fireEvent.click(screen.getByRole("button", { name: "Remove photo" }));
  expect(await screen.findByText("Photo removed.")).toBeDefined();
  await waitFor(() => expect(picture(view).getAttribute("data-photo")).toBe("none"));
  expect(released).toEqual(["blob:photo-1"]);
});

it("refuses another file type and a file that is too large before anything is sent", async () => {
  const { api } = await open();
  choose(new File(["GIF89a and more"], "me.jpg", { type: "image/jpeg" })); // the name does not count
  expect(await screen.findByText("Use a PNG or JPEG picture.")).toBeDefined();
  choose(new File([JPEG, new Uint8Array(5 * 1024 * 1024)], "me.jpg"));
  expect(await screen.findByText("The picture is larger than 5 MB. Use a smaller one.")).toBeDefined();
  expect(api.sent("PUT /auth/me/photo")).toHaveLength(0);
});

it("says why a photo was not saved, and keeps the old one", async () => {
  const { view } = await open({
    photo: FIRST,
    handlers: { "PUT /auth/me/photo": refuse(422, "The picture could not be read. Try another one.") },
  });
  await waitFor(() => expect(picture(view).getAttribute("data-photo")).toBe("own"));
  choose(new File([JPEG], "me.jpg"));
  expect(await screen.findByText("The photo was not saved. The picture could not be read. Try another one.")).toBeDefined();
  expect(picture(view).getAttribute("data-photo")).toBe("own");
});

it("shows the grey figure when the photo cannot be opened, and still offers to remove it", async () => {
  const { api, view } = await open({ photo: FIRST, handlers: { "GET /auth/me/photo": refuse(500, "damaged") } });
  await waitFor(() => expect(api.sent("GET /auth/me/photo")).toHaveLength(1));
  expect(picture(view).getAttribute("data-photo")).toBe("none");
  expect(screen.getByRole("button", { name: "Remove photo" })).toBeDefined();
});

it("the picture on the dashboard opens the same choice", async () => {
  await open({ card: true });
  fireEvent.click(screen.getByRole("button", { name: "Add a profile photo" }));
  expect(await screen.findByRole("dialog", { name: "Profile photo" })).toBeDefined();
  choose(new File([JPEG], "me.jpg"));
  expect(await screen.findByText("Photo saved.")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  expect(await screen.findByRole("button", { name: "Change your profile photo" })).toBeDefined();
});
