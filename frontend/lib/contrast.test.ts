import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// WCAG AA in both modes (DESIGN.md): 4.5:1 for text, 3:1 for the edges of fields, focus rings and
// marks that carry a meaning. Computed from the tokens themselves, so a new value is checked at once.

const css = readFileSync(join(process.cwd(), "app", "globals.css"), "utf8");

function tokens(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  const block = css.slice(start, css.indexOf("}", start));
  return Object.fromEntries([...block.matchAll(/--([a-z-]+):\s*(#[0-9a-f]{6});/g)].map(([, name, value]) => [name, value]));
}
const light = tokens(":root");
const dark = { ...light, ...tokens('[data-theme="dark"]') };
// The always dark viewer on a light page has the dark colours with a blue accent.
const viewerOnLight = { ...dark, ...tokens('[data-theme="light"] [data-theme="dark"]') };
const MODES = { light, dark, "viewer on a light page": viewerOnLight };

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const part = parseInt(hex.slice(at, at + 2), 16) / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
function contrast(one: string, two: string): number {
  const [high, low] = [luminance(one), luminance(two)].sort((x, y) => y - x);
  return (high! + 0.05) / (low! + 0.05);
}

const GROUNDS = ["page", "surface", "surface-muted", "surface-hover"];
const TEXT: [string, string[]][] = [
  ["text", GROUNDS],
  ["text-muted", GROUNDS],
  ["text-subtle", GROUNDS],
  ["accent-text", [...GROUNDS, "info-bg"]],
  ["on-accent", ["accent", "accent-hover"]],
  ...["verified", "uncertain", "error", "unverifiable", "info"].map(
    (status): [string, string[]] => [status, [...GROUNDS, `${status}-bg`]],
  ),
  ["text", ["verified-bg", "uncertain-bg", "error-bg", "unverifiable-bg", "info-bg"]],
  ["text-muted", ["info-bg"]],
  ["nav-text", ["nav", "nav-hover"]],
  ["text", ["nav-hover"]], // a menu item under the pointer
  ["nav-on-active", ["nav-active"]],
  ["surface", ["info"]], // the number of the current step
  ["pituitary", ["pituitary-bg"]],
  // The dashboard (D231)
  ["count-text", ["count-from", "count-to"]],
  ["bar-text", ["bar"]],
  ["bar-link", ["bar-button"]],
  ["stage-text", ["stage-from", "stage", "stage-to", "stage-control", "stage-control-hover", "panel-from", "panel-to"]],
  ["stage-muted", ["stage-from", "stage", "stage-to"]],
  ["stage-uncertain", ["stage-from", "stage", "stage-to"]],
  // New analysis and the pages after it (D233)
  ["verified", ["step-done"]],
  ["text-muted", ["step-idle", "selected"]],
  ["text", ["control", "control-hover", "selected"]],
  ["send-text", ["send", "send-control", "send-control-hover"]],
  ["send-muted", ["send"]],
  ["send-on-accent", ["send-accent", "send-accent-hover"]],
  // The result, the report and the trail (D234)
  ["text-muted", ["segment"]],
  ["text", ["segment"]],
  ["segment-on-text", ["segment-on"]],
  ["number-active", ["surface"]],
  ["number-uncertain", ["surface"]],
];
const MARKS: [string, string[]][] = [
  ["border-strong", ["surface", "page"]],
  ["focus", GROUNDS],
  ["focus", ["nav", "nav-hover"]],
  ["nav-active", ["nav"]],
  ["accent", ["surface"]],
  ["accent", ["page", "surface-muted", "selected"]], // the current step, spinners, the chosen option
  ["border-strong", ["surface-muted"]],
  ["segment-on", ["segment"]], // the chosen tab
  ["send-fill", ["send-track", "send"]],
  ["send-focus", ["send"]],
  ["bar-focus", ["bar", "bar-button"]],
  ["on-badge", ["badge-blue", "badge-green", "badge-purple", "badge-brown"]],
  ["stage-focus", ["stage-from", "stage", "stage-to", "panel-from", "panel-to"]],
  ["stage-edge", ["stage-from", "stage", "stage-to"]], // the picture buttons
  ["stage-selected", ["stage-from", "stage", "stage-to"]],
];

describe.each(Object.entries(MODES))("contrast in %s mode", (_, colours) => {
  const pairs = (list: [string, string[]][]) => list.flatMap(([front, backs]) => backs.map((back) => [front, back] as const));
  const below = (list: [string, string[]][], least: number) =>
    pairs(list)
      .map(([front, back]) => ({ pair: `${front} on ${back}`, ratio: contrast(colours[front]!, colours[back]!) }))
      .filter(({ ratio }) => !(ratio >= least)); // also catches a token that is missing (NaN)

  it("text has 4.5:1", () => expect(below(TEXT, 4.5)).toEqual([]));
  it("field edges, focus rings and marks have 3:1", () => expect(below(MARKS, 3)).toEqual([]));
});

it("measures as WCAG does", () => {
  expect(contrast("#000000", "#ffffff")).toBeCloseTo(21);
  expect(contrast("#767676", "#ffffff")).toBeCloseTo(4.54, 2);
});
