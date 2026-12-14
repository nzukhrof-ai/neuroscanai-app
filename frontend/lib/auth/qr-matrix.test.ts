import { cleanup, render, screen } from "@testing-library/react";
import { createElement } from "react";
import jsQR from "jsqr";
import { afterEach, describe, expect, it } from "vitest";

import { QrCode } from "@/components/security/qr-code";

import { groupSecret, qrMatrix, qrPath } from "./qr-matrix";

afterEach(cleanup);

// Synthetic secrets of the real shape (32 base32 characters), built so no key-shaped string sits
// in the source (gitleaks).
const SECRET = "SYNTHETIC".padEnd(32, "A");
const otpauth = (email: string, secret = SECRET) =>
  `otpauth://totp/NeuroScanAI:${encodeURIComponent(email)}?secret=${secret}&issuer=NeuroScanAI`;

/** Draw the matrix as a phone camera would see it: 4 px per module, white quiet zone. */
function decode(matrix: boolean[][], quiet = 4, scale = 4): string | null {
  const modules = matrix.length + quiet * 2;
  const size = modules * scale;
  const pixels = new Uint8ClampedArray(size * size * 4).fill(255);
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const row = Math.floor(y / scale) - quiet;
      const col = Math.floor(x / scale) - quiet;
      if (matrix[row]?.[col]) {
        const at = (y * size + x) * 4;
        pixels[at] = 0;
        pixels[at + 1] = 0;
        pixels[at + 2] = 0;
      }
    }
  }
  return jsQR(pixels, size, size)?.data ?? null;
}

/** Turn the drawn SVG path back into a matrix, to check the path, not only the matrix. */
function matrixFromPath(path: string, modules: number, quiet: number): boolean[][] {
  const matrix = Array.from({ length: modules }, () => Array<boolean>(modules).fill(false));
  for (const [, x, y, width] of path.matchAll(/M(\d+) (\d+)h(\d+)v1h-\d+z/g)) {
    for (let dx = 0; dx < Number(width); dx += 1) {
      matrix[Number(y) - quiet]![Number(x) - quiet + dx] = true;
    }
  }
  return matrix;
}

describe("QR code for the authenticator app", () => {
  it.each([
    "clinician@example.com",
    "a.very.long.address.for.a.researcher.at.a.teaching.hospital@example.org",
  ])("a scanner reads back exactly the otpauth link (%s)", (email) => {
    const link = otpauth(email);
    expect(decode(qrMatrix(link))).toBe(link);
  });

  it("the SVG path draws exactly the dark modules", () => {
    const link = otpauth("clinician@example.com");
    const matrix = qrMatrix(link);
    const redrawn = matrixFromPath(qrPath(matrix, 4), matrix.length, 4);
    expect(redrawn).toEqual(matrix);
    expect(decode(redrawn)).toBe(link);
  });

  it("is drawn in the page as an SVG image with a label, dark on white", () => {
    render(createElement(QrCode, { value: otpauth("clinician@example.com"), label: "QR code" }));
    const svg = screen.getByRole("img", { name: "QR code" });
    expect(svg.tagName.toLowerCase()).toBe("svg");
    expect(svg.querySelector("rect")?.getAttribute("fill")).toBe("#ffffff");
    expect(svg.querySelector("path")?.getAttribute("fill")).toBe("#000000");
    // Nothing is loaded from anywhere: no <image>, no URL.
    expect(svg.querySelector("image")).toBeNull();
    expect(svg.outerHTML).not.toMatch(/href=|url\(/);
  });

  it("refuses text the encoder would garble (it keeps 8 bits per character)", () => {
    expect(() => qrMatrix("otpauth://totp/NeuroScanAI:müller@example.com")).toThrow(/ASCII/);
  });

  it("groups the key in fours for typing by hand", () => {
    expect(groupSecret("ABCDEFGHIJKLMNOP")).toBe("ABCD EFGH IJKL MNOP");
    expect(groupSecret("ABCDEF")).toBe("ABCD EF");
  });
});
