import { cleanup, render } from "@testing-library/react";
import { getNonce, setNonce } from "get-nonce";
import { afterEach, describe, expect, it } from "vitest";

import { pageNonce, StyleNonce } from "./style-nonce";

afterEach(() => {
  cleanup();
  document.querySelectorAll("script[nonce]").forEach((script) => script.remove());
  setNonce(undefined as unknown as string);
});

describe("style nonce", () => {
  it("hands the page's script nonce to the scroll-lock styles", () => {
    const script = document.createElement("script");
    script.setAttribute("nonce", "abc123");
    document.head.append(script);

    expect(pageNonce()).toBe("abc123");
    render(<StyleNonce />);
    expect(getNonce()).toBe("abc123");
  });

  it("does nothing on a page without a nonce", () => {
    render(<StyleNonce />);
    expect(getNonce()).toBeUndefined();
  });
});
