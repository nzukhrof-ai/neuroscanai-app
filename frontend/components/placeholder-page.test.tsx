import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { PlaceholderPage } from "./placeholder-page";

afterEach(cleanup);

describe("placeholder page", () => {
  it("has a title, one line of text and one action (DESIGN.md empty state)", () => {
    const { container } = render(<PlaceholderPage title="History" text="Arrives in M7." />);
    expect(screen.getByRole("heading", { level: 1, name: "History" })).toBeDefined();
    expect(container.querySelectorAll("p")).toHaveLength(1);
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]!.getAttribute("href")).toBe("/");
  });
});
