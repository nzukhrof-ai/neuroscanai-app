import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import Home from "./page";

afterEach(cleanup);

describe("home page placeholder", () => {
  it("shows the product name as a heading", () => {
    render(<Home />);
    expect(screen.getByRole("heading", { level: 1, name: "NeuroScanAI" })).toBeDefined();
  });
});
