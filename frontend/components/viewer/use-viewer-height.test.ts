import { describe, expect, it } from "vitest";

import { viewerHeight } from "./use-viewer-height";

describe("the viewer's height", () => {
  it("is what the window has left under the title", () => {
    expect(viewerHeight(768, 186, 72)).toBe(570);
    expect(viewerHeight(1080, 186, 72)).toBe(882);
  });

  it("is the window under the top bar when notices push the viewer down", () => {
    expect(viewerHeight(768, 420, 72)).toBe(672);
  });

  it("does not grow without end", () => {
    expect(viewerHeight(2160, 186, 72)).toBe(1200);
  });
});
