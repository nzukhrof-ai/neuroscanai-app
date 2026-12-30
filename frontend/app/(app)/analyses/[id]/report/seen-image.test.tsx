import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "@/lib/api/client";

import { SeenImage } from "./seen-image";

const ID = "00000000-0000-4000-8000-000000000001";
const NOTE = "Before the checks, the image was turned upright by 20 degrees.";

function clientWith(download: () => Promise<ArrayBuffer>) {
  const asked = vi.fn(download);
  return { client: { download: asked } as unknown as ApiClient, asked };
}

describe("the image as the models saw it", () => {
  beforeEach(() => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:made-up", revokeObjectURL: vi.fn() }));
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows the stored picture and what was changed", async () => {
    const { client, asked } = clientWith(() => Promise.resolve(new ArrayBuffer(4)));
    render(<SeenImage client={client} id={ID} note={NOTE} />);
    expect((await screen.findByRole("img")).getAttribute("src")).toBe("blob:made-up");
    expect(screen.getByRole("heading").textContent).toBe("Image as the models saw it");
    expect(screen.getByText(NOTE)).toBeTruthy();
    expect(asked).toHaveBeenCalledWith(`/scans/${ID}/canonical`, expect.anything());
  });

  it("says so when it could not be loaded", async () => {
    const { client } = clientWith(() => Promise.reject(new Error("made-up")));
    render(<SeenImage client={client} id={ID} note={NOTE} />);
    expect(await screen.findByText(/The image could not be shown\./)).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
  });
});
