import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { niftiGz } from "@/e2e/support/synthetic-images";
import type { FactsCard, Scan } from "@/lib/api/scans";
import { isReportWanted, wantReport } from "@/lib/results/auto-report";
import { classificationLine, elapsedText, NOTE_2D, noteFor2d, percent } from "@/lib/results/texts";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { AnalysisResult } from "./analysis-result";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push }),
}));
vi.mock("next/link", () => ({
  default: ({
    href,
    children,
  }: {
    href: string;
    children: React.ReactNode;
  }) => <a href={href}>{children}</a>,
}));

const ID = "00000000-0000-4000-8000-0000000000aa";
const CALL = `GET /scans/${ID}`;
const DISCLAIMER =
  "Decision support only. Not a diagnosis. Review by a qualified specialist is required.";

const FACTS: FactsCard = {
  input_type: "2d_image",
  is_brain_mri: true,
  tumor_present: true,
  tumor_type: { label: "glioma", confidence: 0.93, uncertain: false },
  hemisphere: "cannot_verify",
  regions: [],
  volume_ml: null,
  mask_file: `masks/${ID}.nii.gz`,
};

function scan(changes: Partial<Scan> = {}): Scan {
  return {
    id: ID,
    status: "done",
    upload_format: "dicom",
    input_type: "2d_image",
    study: null,
    burned_in_text_warning: null,
    orientation_warning: null,
    error: null,
    uncertain: null,
    disclaimer: DISCLAIMER,
    facts: FACTS,
    analyzer: { name: "mock-1", mock: true },
    report: null,
    created_at: "2026-12-15T10:00:00Z",
    finished_at: "2026-12-15T10:00:05Z",
    ...changes,
  };
}
const waiting = (status: "queued" | "processing") =>
  scan({
    status,
    input_type: null,
    facts: null,
    analyzer: null,
    finished_at: null,
  });

const file = (bytes: Buffer) => new Uint8Array(bytes).buffer;
const image = file(
  niftiGz(new Float32Array([0, 10, 20, 30, 40, 50]), [3, 2, 1]),
);
const mask = file(niftiGz(new Uint8Array([0, 1, 0, 0, 0, 0]), [3, 2, 1]));
const FILES: Record<string, Handler> = {
  [`${CALL}/image`]: () => image,
  [`${CALL}/mask`]: () => mask,
};

function open(handlers: Record<string, Handler>, id = ID) {
  const api = fakeApi(handlers);
  const view = render(
    <SessionProvider client={api.client}>
      <AnalysisResult id={id} />
    </SessionProvider>,
  );
  return { ...api, view };
}

beforeEach(() => {
  // jsdom has no canvas; the drawing is tested in lib/viewer and in the browser suite.
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the report button", () => {
  const write = `POST /scans/${ID}/report`;

  it("asks for a report once and goes to its page", async () => {
    push.mockClear();
    const accept: Handler = () => ({ status: 202, data: { status: "queued" } });
    const { sent } = open({ [CALL]: () => scan(), ...FILES, [write]: accept });
    fireEvent.click(
      await screen.findByRole("button", { name: "Write report" }),
    );
    await vi.waitFor(() =>
      expect(push).toHaveBeenCalledWith(`/analyses/${ID}/report`),
    );
    expect(sent(write)).toHaveLength(1);
  });

  it("stays on the page and says why when it is refused", async () => {
    push.mockClear();
    open({
      [CALL]: () => scan(),
      ...FILES,
      [write]: refuse(503, "Try again shortly."),
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Write report" }),
    );
    expect(
      await screen.findByText("The report was not started. Try again shortly."),
    ).toBeDefined();
    expect(push).not.toHaveBeenCalled();
  });

  it("leads to the report when there is one, also while it is being written", async () => {
    open({ [CALL]: () => scan({ report: "processing" }), ...FILES });
    const link = await screen.findByRole("link", { name: "Open report" });
    expect(link.getAttribute("href")).toBe(`/analyses/${ID}/report`);
    expect(screen.queryByRole("button", { name: "Write report" })).toBeNull();
  });
});

describe("a scan that comes from New analysis (D229)", () => {
  const WRITE = `POST /scans/${ID}/report`;
  const REPORT = `GET /scans/${ID}/report?tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone)}`;
  const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const steps = () => within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem").map((item) => item.textContent);
  const result = () => screen.queryByRole("region", { name: "Result" });
  const accept: Handler = () => ({ status: 202, data: { status: "queued" } });
  /** Only what the page needs from a report that is not finished. */
  const report = (changes: object) => ({ scan_id: ID, status: "queued", step: null, error: null, ...changes });

  beforeEach(() => {
    vi.useFakeTimers({ now: Date.parse("2026-12-15T10:00:07Z") });
    sessionStorage.clear();
    wantReport(ID);
  });

  it("shows its steps, asks for the report once, follows it, and then opens the result", async () => {
    let current = waiting("processing");
    let written: object = report({});
    const { sent } = open({ [CALL]: () => current, ...FILES, [WRITE]: accept, [REPORT]: () => written });
    await tick(0);
    expect(steps().map((step) => /MRI check|Outline|Tumor type|Report|Claim check/.exec(step!)?.[0])).toEqual([
      "MRI check", "Outline", "Tumor type", "Report", "Claim check",
    ]);
    expect(sent(WRITE)).toHaveLength(0); // not before the analysis is finished

    current = scan({ report: null });
    await tick(2000);
    expect(sent(WRITE)).toHaveLength(1);
    expect(result()).toBeNull();
    written = report({ status: "processing", step: "checking" });
    await tick(2000);
    expect(screen.getByText("Analysis finished. Writing the report")).toBeDefined();
    expect(screen.getAllByRole("status").map((line) => line.textContent)).toContain("Now: Claim check");

    written = report({ status: "done" });
    current = scan({ report: "done" });
    await tick(4000);
    expect(result()).not.toBeNull();
    expect(screen.getByRole("link", { name: "Open report" })).toBeDefined();
    expect(sent(WRITE)).toHaveLength(1);
    expect(isReportWanted(ID)).toBe(false);
  });

  it("View result now goes on; the report is still being written", async () => {
    let current = scan();
    open({ [CALL]: () => current, ...FILES, [WRITE]: accept, [REPORT]: () => report({}) });
    await tick(0);
    await tick(0);
    current = scan({ report: "queued" });
    fireEvent.click(screen.getByRole("button", { name: "View result now" }));
    await tick(0);
    expect(result()).not.toBeNull();
    expect(screen.getByRole("link", { name: "Open report" })).toBeDefined();
  });

  it.each([
    ["is refused", refuse(503, "Try again shortly."), () => scan(), "The report was not written. Try again shortly."],
    ["fails", accept, () => scan({ report: "failed" }), "The report was not written. The report took too long."],
  ])("when the report %s, the result opens, says why and offers Write report", async (_, answer, later, message) => {
    let current = scan();
    const { sent } = open({
      [CALL]: () => current,
      ...FILES,
      [WRITE]: (body) => {
        current = later();
        return answer(body);
      },
      [REPORT]: () => report({ status: "failed", error: "The report took too long." }),
    });
    await tick(0);
    await tick(2000);
    expect(result()).not.toBeNull();
    expect(screen.getByText(message)).toBeDefined();
    expect(screen.getByRole("button", { name: "Write report" })).toBeDefined();
    await tick(60_000);
    expect(sent(WRITE)).toHaveLength(1); // never again by itself
  });

  it("after a reload it follows the report that was asked for, without asking again", async () => {
    const { sent } = open({ [CALL]: () => scan({ report: "processing" }), ...FILES, [REPORT]: () => report({ status: "processing", step: "writing" }) });
    await tick(0);
    await tick(0);
    expect(screen.getByText("Analysis finished. Writing the report")).toBeDefined();
    expect(sent(WRITE)).toHaveLength(0);
  });

  it("a scan that is not accepted gets no report; one opened from History never does by itself", async () => {
    const refused = open({ [CALL]: () => scan({ status: "rejected", error: "Not a brain MRI.", facts: null, analyzer: null }) });
    await tick(0);
    expect(screen.getByRole("heading", { name: "Scan not accepted" })).toBeDefined();
    expect(refused.sent(WRITE)).toHaveLength(0);
    expect(isReportWanted(ID)).toBe(false);
    cleanup();
    const seen = open({ [CALL]: () => scan(), ...FILES });
    await tick(0);
    expect(result()).not.toBeNull();
    expect(seen.sent(WRITE)).toHaveLength(0);
  });
});

describe("the line in place of side, region and volume (D245)", () => {
  const facts = scan().facts as FactsCard;
  const type = (label: string) => ({ ...facts, tumor_type: { label, confidence: null, uncertain: true } }) as FactsCard;

  it.each([
    ["a type", facts, false, NOTE_2D],
    ["the checks disagree", facts, true, "This is a single 2D image. Side, region and volume need a 3D study."],
    ["no type", type("cannot_determine"), false, "This is a single 2D image. Side, region and volume need a 3D study."],
    ["no tumor", { ...facts, tumor_present: false } as FactsCard, false, null],
    ["a 3D scan", { ...facts, input_type: "3d_volume" } as FactsCard, false, null],
  ])("%s", (_, card, disagree, line) => expect(noteFor2d(card, disagree)).toBe(line));
});

describe("a finished 2D scan", () => {
  it("shows the facts, with the disclaimer inside the result itself", async () => {
    open({ [CALL]: () => scan(), ...FILES });
    const result = await screen.findByRole("region", { name: "Result" });
    expect(within(result).getByText("Glioma")).toBeDefined();
    expect(
      within(result)
        .getByRole("meter", { name: "Model confidence" })
        .getAttribute("aria-valuenow"),
    ).toBe("93");
    expect(within(result).getByText("93%")).toBeDefined();
    expect(within(result).getByText(DISCLAIMER)).toBeDefined();
    // Instead of empty rows for side, regions and volume: one line (D245).
    expect(within(result).queryByRole("term")).toBeNull();
    expect(within(result).queryByText(/^Cannot/)).toBeNull();
    expect(within(result).getByText(NOTE_2D)).toBeDefined();
    expect(within(result).queryByText("Uncertain")).toBeNull();
    expect(screen.getByText("This result was made by a test model. It has no medical meaning.")).toBeDefined();
    expect(screen.queryByText("Text in the image")).toBeNull();
  });

  it("shows the viewer with the outline, which can be turned off, and marks no sides", async () => {
    open({ [CALL]: () => scan(), ...FILES });
    expect(
      await screen.findByRole("img", {
        name: "The uploaded scan with the tumor outline",
      }),
    ).toBeDefined();
    expect(screen.getByTestId("mask-layer").style.opacity).toBe("0.8");
    fireEvent.change(screen.getByRole("slider", { name: "Outline opacity" }), {
      target: { value: "20" },
    });
    expect(screen.getByTestId("mask-layer").style.opacity).toBe("0.2");
    fireEvent.click(
      screen.getByRole("checkbox", { name: "Show tumor outline" }),
    );
    expect(screen.queryByTestId("mask-layer")).toBeNull();
    expect(
      screen.getByRole("img", { name: "The uploaded scan" }),
    ).toBeDefined();
    expect(screen.queryByText(/^(L|R)$/)).toBeNull();
    expect(screen.getByText(/Left and right are not marked/)).toBeDefined();
  });

  it("an uncertain result has the banner and says so beside the type", async () => {
    const notice = "Uncertain — specialist review recommended";
    const facts = {
      ...FACTS,
      tumor_type: { label: "glioma", confidence: 0.699, uncertain: true },
    } as FactsCard;
    open({ [CALL]: () => scan({ facts, uncertain: notice }), ...FILES });
    expect((await screen.findByRole("alert")).textContent).toContain(notice);
    const result = screen.getByRole("region", { name: "Result" });
    expect(within(result).getByText("Uncertain")).toBeDefined();
    expect(within(result).getByText("69%")).toBeDefined(); // never rounded up to the threshold
  });

  it("no tumor: says so, asks for no mask and shows no outline controls", async () => {
    const facts: FactsCard = {
      ...FACTS,
      tumor_present: false,
      tumor_type: { label: "no_tumor", confidence: 0.88, uncertain: false },
      hemisphere: null,
      mask_file: null,
    };
    const { sent } = open({
      [CALL]: () => scan({ facts }),
      [`${CALL}/image`]: FILES[`${CALL}/image`]!,
    });
    expect(await screen.findByText("No tumor found")).toBeDefined();
    expect(screen.getByText(/It can miss one/)).toBeDefined();
    expect(screen.queryByText("Hemisphere")).toBeNull();
    await screen.findByRole("img", { name: "The uploaded scan" });
    expect(sent(`${CALL}/mask`)).toHaveLength(0);
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("passes on the burned-in text warning; a real model gets no test notice", async () => {
    const warning = "Check the image before sharing it.";
    open({
      [CALL]: () =>
        scan({
          burned_in_text_warning: warning,
          analyzer: { name: "real", mock: false },
        }),
      ...FILES,
    });
    expect(await screen.findByText(warning)).toBeDefined();
    expect(screen.queryByText("Test model")).toBeNull();
  });

  it("a 2D result from before outlines: said plainly, and no model names on the page", async () => {
    const files = [
      {
        model: "gate2-resnet18",
        version: "1",
        file: "gate2_resnet18.zip",
        sha256: "a".repeat(64),
      },
      {
        model: "gate2-resnet18",
        version: "1",
        file: "gate_results.json",
        sha256: "b".repeat(64),
      },
      ...[0, 1, 2, 3, 4].map((k) => ({
        model: "cls4-convnext-tiny",
        version: "1",
        file: `fold${k}/model.pt`,
        sha256: String(k).repeat(64),
      })),
      {
        model: "cls4-convnext-tiny",
        version: "1",
        file: "results.json",
        sha256: "c".repeat(64),
      },
    ];
    const analyzer = {
      name: "gate2-cls4-v1",
      mock: false,
      files,
      gate: { probability: 0.9991, threshold: 0.9976 },
      classes: [
        { label: "glioma" as const, probability: 0.93 },
        { label: "no_tumor" as const, probability: 0.05 },
      ],
      calibrated: true,
    };
    const { sent } = open({
      [CALL]: () => scan({ analyzer, facts: { ...FACTS, mask_file: null } }),
      ...FILES,
    });
    expect((await screen.findByTestId("no-outline")).textContent).toBe(
      "No outline: this result was made before 2D images were outlined. A new upload of the image is outlined.",
    );
    expect(
      await screen.findByRole("img", { name: "The uploaded scan" }),
    ).toBeDefined();
    expect(
      screen.queryByRole("checkbox", { name: "Show tumor outline" }),
    ).toBeNull();
    expect(sent(`${CALL}/mask`)).toHaveLength(0); // no outline is asked for, none is drawn
    expect(screen.getByTestId("classification").textContent).toBe(
      "Most likely glioma (93%); no tumor also possible (5%).",
    );
    expect(document.body.textContent).not.toMatch(/gate2|convnext|checksum|calibrat/i);
    expect(screen.queryByText("Test model")).toBeNull();
  });

  it("the trained 2D models: outline, its area, the type with its runner-up, no scores or names", async () => {
    const analyzer = {
      name: "gate2-cls4-seg2d-crop-v1",
      mock: false,
      files: [],
      gate: { probability: 0.9991, threshold: 0.9976 },
      classes: [
        { label: "glioma" as const, probability: 0.9 },
        { label: "meningioma" as const, probability: 0.08 },
        { label: "pituitary" as const, probability: 0.02 },
      ],
      calibrated: true,
      outline_area_percent: 2.46,
    };
    const banner = "Test version \u2014 report checking is simulated";
    open({ [CALL]: () => scan({ analyzer, test_banner: banner }), ...FILES });
    expect(await screen.findByRole("img", { name: /with the tumor outline/ })).toBeDefined();
    expect(screen.getByRole("checkbox", { name: "Show tumor outline" })).toBeDefined();
    expect(screen.getByText("Outlined area")).toBeDefined();
    expect(screen.getByText("2.5% of the image")).toBeDefined();
    expect(screen.getByTestId("classification").textContent).toBe(
      "Most likely glioma (90%); meningioma also possible (8%).",
    );
    expect(screen.getByTestId("test-banner").textContent).toBe(banner);
    expect(screen.queryByTestId("no-outline")).toBeNull();
    expect(screen.queryByText("Test model")).toBeNull();
    expect(document.body.textContent).not.toMatch(/gate2|cls4|seg2d|0\.99|score/i);
  });

  it("a suspected tumor without an outline: no type, no confidence, and why", async () => {
    const reason = "A tumor is suspected but could not be outlined, so its type cannot be determined.";
    const { sent } = open({
      [CALL]: () =>
        scan({
          analyzer: { name: "gate2-cls4-seg2d-crop-v1", mock: false, classes: [] },
          uncertain: "Uncertain \u2014 specialist review recommended",
          uncertain_reason: reason,
          facts: {
            ...FACTS,
            mask_file: null,
            tumor_type: { label: "cannot_determine", confidence: null, uncertain: true },
          },
        }),
      ...FILES,
    });
    expect((await screen.findByTestId("tumor-type")).textContent).toBe("Tumor suspected, type not determined");
    expect(screen.getByText(reason)).toBeDefined();
    expect(screen.queryByRole("meter")).toBeNull();
    expect(document.body.textContent).not.toMatch(/NaN|null|0%/);
    expect(screen.getByTestId("no-outline").textContent).toBe(
      "No outline: the suspected tumor could not be outlined in this image.",
    );
    expect(screen.getByText(DISCLAIMER)).toBeDefined();
    expect(sent(`${CALL}/mask`)).toHaveLength(0);
  });

  it("nothing on that page reads as 0% or null once the image is there either", async () => {
    // The zoom used to be written "100%", which appeared only when the image had loaded.
    open({
      [CALL]: () =>
        scan({
          facts: {
            ...FACTS,
            mask_file: null,
            tumor_type: { label: "cannot_determine", confidence: null, uncertain: true },
          },
        }),
      ...FILES,
    });
    expect(await screen.findByRole("img", { name: /The uploaded scan/ })).toBeDefined();
    expect(screen.getByTestId("zoom").textContent).toBe("1\u00d7");
    expect(document.body.textContent).not.toMatch(/NaN|null|undefined|%/);
  });

  it("checks that disagree: the headline, the type small, no percentage, the outline stays (D191)", async () => {
    const headline = "Checks disagree: possible abnormal area. Specialist review required.";
    open({
      [CALL]: () =>
        scan({
          analyzer: {
            name: "gate2-cls4-seg2d-crop-v1",
            mock: false,
            classes: [
              { label: "pituitary", probability: 0.986 },
              { label: "glioma", probability: 0.012 },
              { label: "meningioma", probability: 0.002 },
            ],
            outline_area_percent: 1.256,
          },
          uncertain: "Uncertain \u2014 specialist review recommended",
          uncertain_reason: "The two checks disagree.",
          checks_disagree: { headline, resembles: "Outline resembles: pituitary" },
          facts: { ...FACTS, tumor_type: { label: "pituitary", confidence: 0.986, uncertain: true } },
        }),
      ...FILES,
    });
    expect(await screen.findByRole("img", { name: /with the tumor outline/ })).toBeDefined();
    expect(screen.getByTestId("tumor-type").textContent).toBe(headline);
    expect(screen.getByTestId("resembles").textContent).toBe("Outline resembles: pituitary");
    expect(screen.getByRole("checkbox", { name: "Show tumor outline" })).toBeDefined();
    expect(screen.queryByRole("meter")).toBeNull();
    expect(screen.queryByTestId("classification")).toBeNull();
    expect(document.body.textContent).not.toMatch(/98|Pituitary tumor|confidence/i);
  });

  it("the real 3D models: both volumes, why no location, and no technical notes on the page", async () => {
    const files = [
      {
        model: "nnunet3d-dataset501",
        version: "1",
        file: "fold_0/checkpoint_final.pth",
        sha256: "a".repeat(64),
      },
    ];
    const analyzer = {
      name: "nnunet3d-cls3d-v1",
      mock: false,
      files,
      gate: null,
      segmentation: {
        setting: "B",
        description: "2 folds, left-right mirroring",
        device: "cpu",
        note: "The graphics card ran out of memory, so this scan was segmented once more on the processor.",
      },
      volumes: { tumor_core_ml: 44.32, whole_tumor_ml: 57.55 },
      location_note:
        "Side and regions cannot be verified for this scan: it is not on the brain atlas grid.",
      classes: [
        { label: "glioma" as const, probability: 0.6299 },
        { label: "meningioma" as const, probability: 0.3 },
        { label: "pituitary" as const, probability: 0.0701 },
      ],
      calibrated: true,
    };
    const facts: FactsCard = {
      ...FACTS,
      input_type: "3d_volume",
      volume_ml: 44.3,
      regions: [],
    };
    open({
      [CALL]: () =>
        scan({
          analyzer,
          facts,
          input_type: "3d_volume",
          uncertain: "Uncertain — specialist review recommended",
        }),
      ...FILES,
    });
    expect(await screen.findByText("Tumor core volume")).toBeDefined();
    expect(screen.getByText("44.3 ml")).toBeDefined();
    expect(screen.getByText("Whole tumor volume")).toBeDefined();
    expect(screen.getByText("57.5 ml")).toBeDefined();
    expect(screen.queryByText("Volume")).toBeNull();
    expect(screen.getByText(/not on the brain atlas grid/)).toBeDefined();
    expect(screen.getByTestId("classification").textContent).toBe(
      "Most likely glioma (62%); meningioma also possible (30%). Uncertain — specialist review recommended.",
    );
    // Stored with the result, the audit log and the export; never on the clinical page (owner's rule).
    expect(document.body.textContent).not.toMatch(/nnunet|setting B|folds|graphics card|processor|calibrat/i);
  });

  it("a mock result with an outline has no such line", async () => {
    open({ [CALL]: () => scan(), ...FILES });
    expect(
      await screen.findByRole("img", { name: /with the tumor outline/ }),
    ).toBeDefined();
    expect(screen.queryByTestId("no-outline")).toBeNull();
    expect(screen.queryByTestId("classification")).toBeNull();
  });

  it("a missing outline is said out loud, not hidden", async () => {
    open({
      [CALL]: () => scan(),
      ...FILES,
      [`${CALL}/mask`]: refuse(500, "The stored file could not be read."),
    });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(
      "The tumor outline is missing from this image",
    );
    expect(
      screen.getByRole("img", { name: "The uploaded scan" }),
    ).toBeDefined();
  });

  it("an image that cannot be loaded can be tried again; the result stays", async () => {
    let fails = true;
    const answer: Handler = (body) =>
      fails ? refuse(500, "The stored file could not be read.")(body) : image;
    open({ [CALL]: () => scan(), ...FILES, [`${CALL}/image`]: answer });
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The stored file could not be read.",
    );
    expect(screen.getByText("Glioma")).toBeDefined();
    fails = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("img", { name: /The uploaded scan/ }),
    ).toBeDefined();
  });
});

describe("a finished 3D scan", () => {
  // 4 x 3 x 6 voxels; the tumor covers axial slices 2 to 4 (largest on 3), x 0 to 1, y 1 to 2.
  const dims = [4, 3, 6] as const;
  const voxel = ([x, y, z]: readonly [number, number, number]) =>
    x + dims[0] * (y + dims[1] * z);
  const tumor = new Uint8Array(72);
  for (const at of [
    [0, 1, 1],
    [0, 1, 2],
    [1, 1, 2],
    [0, 2, 2],
    [0, 1, 3],
  ] as const)
    tumor[voxel(at)] = 1;
  const facts: FactsCard = {
    ...FACTS,
    input_type: "3d_volume",
    hemisphere: "left",
    regions: ["frontal lobe", "insula"],
    volume_ml: 24.1,
  };
  const scan3d = (changes: Partial<FactsCard> = {}) =>
    scan({
      input_type: "3d_volume",
      upload_format: "dicom_zip",
      facts: { ...facts, ...changes } as FactsCard,
    });
  const files: Record<string, Handler> = {
    [`${CALL}/image`]: () =>
      file(
        niftiGz(
          Float32Array.from(tumor, (_, i) => i),
          dims,
        ),
      ),
    [`${CALL}/mask`]: () => file(niftiGz(tumor, dims)),
  };
  const slice = () => screen.getByTestId("slice").textContent;
  const letters = () =>
    ["left", "right", "top", "bottom"].map(
      (e) => screen.getByTestId(`letter-${e}`).textContent,
    );

  it("shows its location and volume, and opens where the tumor is largest", async () => {
    open({ [CALL]: () => scan3d(), ...files });
    expect(
      await screen.findByRole("img", {
        name: "Axial slice 3 of 6, with the tumor outline",
      }),
    ).toBeDefined();
    expect(screen.getByText("Left")).toBeDefined();
    expect(screen.getByText("Frontal lobe, insula")).toBeDefined();
    expect(screen.getByText("24.1 ml")).toBeDefined();
    expect(screen.getByText("Tumor on slices 2 to 4")).toBeDefined();
    expect(letters()).toEqual(["R", "L", "A", "P"]);
  });

  it("goes through the slices with slider, keys and wheel, never past the ends, and jumps back", async () => {
    open({ [CALL]: () => scan3d(), ...files });
    const viewport = await screen.findByTestId("viewport");
    fireEvent.change(screen.getByRole("slider", { name: "Slice" }), {
      target: { value: "6" },
    });
    expect(slice()).toBe("6 of 6");
    expect(
      screen.getByRole("img", { name: "Axial slice 6 of 6" }),
    ).toBeDefined(); // no tumor on this one
    const press = (key: string, more = {}) =>
      fireEvent.keyDown(viewport, { key, ...more });
    press("ArrowUp");
    expect(slice()).toBe("6 of 6");
    press("ArrowDown");
    expect(slice()).toBe("5 of 6");
    press("ArrowDown", { shiftKey: true }); // moves the image
    expect(slice()).toBe("5 of 6");
    press("Home");
    expect(slice()).toBe("1 of 6");
    press("PageUp");
    expect(slice()).toBe("6 of 6");
    fireEvent.wheel(viewport, { deltaY: 100 });
    expect(slice()).toBe("5 of 6");
    fireEvent.wheel(viewport, { deltaY: -30 }); // a touchpad: small steps add up
    expect(slice()).toBe("5 of 6");
    fireEvent.wheel(viewport, { deltaY: -30 });
    expect(slice()).toBe("6 of 6");
    fireEvent.wheel(viewport, { deltaY: -100, ctrlKey: true }); // zooms
    expect(slice()).toBe("6 of 6");
    expect(screen.getByTestId("zoom").textContent).not.toBe("1\u00d7");
    fireEvent.click(screen.getByRole("button", { name: "Jump to tumor" }));
    expect(slice()).toBe("3 of 6");
  });

  it("each plane has its letters and keeps its slice; window and level stay", async () => {
    open({ [CALL]: () => scan3d(), ...files });
    await screen.findByTestId("viewport");
    fireEvent.change(screen.getByRole("slider", { name: "Level" }), {
      target: { value: "20" },
    });
    fireEvent.keyDown(screen.getByTestId("viewport"), { key: "End" });
    fireEvent.click(screen.getByRole("button", { name: "Coronal" }));
    expect(slice()).toBe("2 of 3");
    expect(letters()).toEqual(["R", "L", "S", "I"]);
    fireEvent.click(screen.getByRole("button", { name: "Sagittal" }));
    expect(slice()).toBe("1 of 4");
    expect(letters()).toEqual(["A", "P", "S", "I"]);
    expect(
      screen.getByRole<HTMLInputElement>("slider", { name: "Level" }).value,
    ).toBe("20");
    fireEvent.click(screen.getByRole("button", { name: "Axial" }));
    expect(slice()).toBe("6 of 6");
  });

  it("a file without a recorded orientation: no side, no regions, no letters, and the reason", async () => {
    const warning =
      "This file does not record its orientation, so location cannot be verified.";
    const unknown = {
      ...scan3d({ hemisphere: "cannot_verify", regions: [] }),
      orientation_warning: warning,
    };
    open({ [CALL]: () => unknown, ...files });
    expect(
      await screen.findByRole("img", {
        name: "Axial slice 3 of 6, with the tumor outline",
      }),
    ).toBeDefined();
    const result = screen.getByRole("region", { name: "Result" });
    expect(within(result).getAllByText("Cannot verify")).toHaveLength(2); // hemisphere and regions
    expect(within(result).getByText("24.1 ml")).toBeDefined();
    expect(within(result).getByText(warning)).toBeDefined();
    for (const plane of ["Axial", "Coronal", "Sagittal"]) {
      fireEvent.click(screen.getByRole("button", { name: plane }));
      expect(screen.queryByTestId(/^letter-/)).toBeNull();
    }
    expect(screen.queryByText(/patient's left/)).toBeNull();
    expect(screen.getByText(/Directions are not marked/)).toBeDefined();
  });

  it("no tumor: opens in the middle, says so, and has nothing to jump to", async () => {
    const none = scan3d({
      tumor_present: false,
      tumor_type: { label: "no_tumor", confidence: 0.88, uncertain: false },
      hemisphere: null,
      regions: [],
      volume_ml: null,
      mask_file: null,
    });
    const { sent } = open({
      [CALL]: () => none,
      [`${CALL}/image`]: files[`${CALL}/image`]!,
    });
    expect(
      await screen.findByRole("img", { name: "Axial slice 4 of 6" }),
    ).toBeDefined();
    expect(
      screen.getByText("No tumor found, so there is no outline."),
    ).toBeDefined();
    expect(screen.queryByRole("button", { name: "Jump to tumor" })).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(sent(`${CALL}/mask`)).toHaveLength(0);
  });

  it.each([
    [
      "an empty outline",
      () => file(niftiGz(new Uint8Array(72), dims)),
      "The tumor outline is empty.",
    ],
    [
      "an outline of another size",
      () => file(niftiGz(tumor, [3, 4, 6])),
      "The tumor outline does not fit the image.",
    ],
  ])("%s is reported, and never called no tumor", async (_, answer, text) => {
    open({ [CALL]: () => scan3d(), ...files, [`${CALL}/mask`]: answer });
    expect((await screen.findByRole("alert")).textContent).toContain(text);
    expect(
      screen.getByRole("img", { name: "Axial slice 4 of 6" }),
    ).toBeDefined();
    expect(screen.queryByText(/No tumor found/)).toBeNull();
  });

  it("an image that is not available says so and can be tried again; the result stays", async () => {
    let answer: Handler = refuse(404, "There is no image for this scan.");
    open({
      [CALL]: () => scan3d(),
      ...files,
      [`${CALL}/image`]: (body) => answer(body),
    });
    expect((await screen.findByRole("alert")).textContent).toContain(
      "There is no image for this scan.",
    );
    expect(screen.getByText("24.1 ml")).toBeDefined();
    answer = files[`${CALL}/image`]!;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("img", { name: /Axial slice/ }),
    ).toBeDefined();
  });
});

describe("a finished 3D study", () => {
  // 2 x 2 x 5 voxels: tumor core on axial slices 3 and 4, edema on 2 to 4 (largest on 3).
  const dims = [2, 2, 5] as const;
  const labels = new Uint8Array(20);
  labels.set([0, 0, 0, 2], 4);
  labels.set([1, 1, 2, 2], 8);
  labels.set([1, 0, 0, 2], 12);
  const volume = (grey: number, size: readonly [number, number, number] = dims) =>
    file(niftiGz(Float32Array.from({ length: size[0] * size[1] * size[2] }, (_, i) => i * grey), size));
  const T2 = `${CALL}/image/t2`;
  const study = (changes: Partial<Scan> = {}) =>
    scan({
      input_type: "3d_volume",
      upload_format: "nifti_gz",
      study: { sequences: ["t1c", "t2"], waiting_for: [], wait_minutes: 30, match_warning: null, t2_warning: null },
      facts: { ...FACTS, input_type: "3d_volume", hemisphere: "left", regions: ["insula"], volume_ml: 0.1 },
      analyzer: { name: "real", mock: false, volumes: { tumor_core_ml: 0.1, whole_tumor_ml: 0.2 } },
      ...changes,
    });
  const files: Record<string, Handler> = {
    [`${CALL}/image`]: () => volume(1),
    [T2]: () => volume(100),
    [`${CALL}/mask`]: () => file(niftiGz(labels, dims)),
  };
  const slice = () => screen.getByTestId("slice").textContent;
  const pressed = (name: string) => screen.getByRole("button", { name }).getAttribute("aria-pressed");
  const picture = (name: string | RegExp) => screen.findByRole("img", { name });

  it("the outline has two parts, each with its own switch; both off means no outline", async () => {
    open({ [CALL]: () => study(), ...files });
    await picture("T1C, Axial slice 3 of 5, with the outline of the tumor core and the edema");
    const toggle = (name: string) => fireEvent.click(screen.getByRole("checkbox", { name }));
    toggle("Edema");
    await picture("T1C, Axial slice 3 of 5, with the outline of the tumor core");
    fireEvent.keyDown(screen.getByTestId("viewport"), { key: "PageDown" });
    fireEvent.keyDown(screen.getByTestId("viewport"), { key: "ArrowUp" });
    await picture("T1C, Axial slice 2 of 5"); // edema only on this one, and it is off
    toggle("Tumor core");
    expect(screen.queryByTestId("mask-layer")).toBeNull();
    expect(screen.getByRole<HTMLInputElement>("slider", { name: "Outline opacity" }).disabled).toBe(true);
    toggle("Edema");
    await picture("T1C, Axial slice 2 of 5, with the outline of the edema");
    expect(screen.queryByRole("checkbox", { name: "Show tumor outline" })).toBeNull();
  });

  it.each([
    ["missing", ["t1c"]],
    ["empty", ["t1c", "t2"]],
  ] as [string, ("t1c" | "t2")[]][])("a %s T2: the warning is on the page and no T2 is offered", async (_, sequences) => {
    const t2_warning = "T2 is empty or missing; the outline may be less accurate.";
    const { sent } = open({
      [CALL]: () => study({ study: { sequences, waiting_for: [], wait_minutes: 30, match_warning: null, t2_warning }, uncertain: "Uncertain" }),
      ...files,
    });
    await picture(/Axial slice 3 of 5/);
    expect(screen.getByText(t2_warning)).toBeDefined();
    // The confidence may be high: the missing T2 is the reason, not the model (D184).
    expect(screen.getByText("Without a usable T2, this result cannot stand on its own.")).toBeDefined();
    expect(screen.queryByText(/not confident enough/)).toBeNull();
    expect(screen.queryByRole("button", { name: "T2" })).toBeNull();
    expect(sent(T2)).toHaveLength(0);
  });

  it("a tumor without edema says so", async () => {
    const core = labels.map((label) => (label === 1 ? 1 : 0));
    open({ [CALL]: () => study(), ...files, [`${CALL}/mask`]: () => file(niftiGz(core, dims)) });
    const edema = await screen.findByRole<HTMLButtonElement>("checkbox", { name: "Edema: none found" });
    expect(edema.disabled).toBe(true);
  });

  it("shows the T2 on the same slice, fetched once and only when asked; each has its own window", async () => {
    const { sent } = open({ [CALL]: () => study(), ...files });
    await picture(/^T1C, Axial slice 3/);
    expect(sent(T2)).toHaveLength(0);
    const level = () => screen.getByRole<HTMLInputElement>("slider", { name: "Level" }).value;
    fireEvent.change(screen.getByRole("slider", { name: "Level" }), { target: { value: "5" } });
    const own = level();
    fireEvent.click(screen.getByRole("button", { name: "T2" }));
    expect([pressed("T1C"), pressed("T2")]).toEqual(["true", "false"]); // still the T1C on the screen
    expect(screen.getByText("Loading the T2")).toBeDefined();
    await picture("T2, Axial slice 3 of 5, with the outline of the tumor core and the edema");
    expect([pressed("T1C"), pressed("T2")]).toEqual(["false", "true"]);
    expect(Number(level())).toBeGreaterThan(100);
    fireEvent.click(screen.getByRole("button", { name: "T1C" }));
    await picture(/^T1C/);
    expect(level()).toBe(own);
    fireEvent.click(screen.getByRole("button", { name: "T2" }));
    await picture(/^T2/);
    expect(sent(T2)).toHaveLength(1);
  });

  it.each([
    ["cannot be loaded", refuse(500, "The stored file could not be read."), "The stored file could not be read."],
    ["is on another grid", () => volume(1, [2, 5, 2]), "The T2 does not fit the T1C."],
  ] as [string, Handler, string][])("a T2 that %s: the T1C stays, with the reason, and it can be tried again", async (_, first, text) => {
    let answer = first;
    open({ [CALL]: () => study(), ...files, [T2]: (body) => answer(body) });
    await picture(/^T1C/);
    fireEvent.click(screen.getByRole("button", { name: "T2" }));
    expect((await screen.findByRole("alert")).textContent).toContain(text);
    expect(screen.getByRole("img", { name: /^T1C/ })).toBeDefined();
    answer = files[T2]!;
    fireEvent.click(screen.getByRole("button", { name: "T2" }));
    await picture(/^T2/);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("plays the slices at a steady speed, pauses, and stops at the last one", async () => {
    open({ [CALL]: () => study(), ...files });
    await picture(/slice 3 of 5/);
    vi.useFakeTimers();
    const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    const button = (name: string) => screen.getByRole("button", { name });
    fireEvent.change(screen.getByRole("slider", { name: "Slice" }), { target: { value: "1" } });
    fireEvent.click(button("Play slices"));
    await tick(100);
    expect(slice()).toBe("2 of 5");
    await tick(100);
    expect(slice()).toBe("3 of 5");
    fireEvent.click(button("Pause slices"));
    await tick(1000);
    expect(slice()).toBe("3 of 5");
    fireEvent.keyDown(screen.getByTestId("viewport"), { key: " " }); // the keyboard, from the image
    await tick(1000);
    expect(slice()).toBe("5 of 5");
    expect(button("Play slices")).toBeDefined(); // stopped by itself
    fireEvent.click(button("Play slices")); // from the end: from the first slice again
    expect(slice()).toBe("1 of 5");
    await tick(100);
    expect(slice()).toBe("2 of 5");
    fireEvent.keyDown(screen.getByTestId("viewport"), { key: "ArrowDown" }); // choosing a slice stops it
    await tick(1000);
    expect(slice()).toBe("1 of 5");
    fireEvent.click(button("Play slices"));
    fireEvent.click(button("Coronal")); // so does another plane
    const there = slice();
    await tick(1000);
    expect(slice()).toBe(there);
  });

  it("says when it could not be checked that the two files belong together", async () => {
    const match_warning = "These files do not record the patient or the study.";
    open({ [CALL]: () => study({ study: { ...study().study!, match_warning } }), ...files });
    expect(await screen.findByText(match_warning)).toBeDefined();
  });

  it("a scan with one sequence has no sequence switch", async () => {
    open({ [CALL]: () => study({ study: null }), ...files });
    await picture(/^Axial slice 3 of 5/);
    expect(screen.queryByRole("group", { name: "Sequence" })).toBeNull();
  });
});

describe("before and instead of a result", () => {
  const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  it("waits, counts from the upload, and shows the result when it is there", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-12-15T10:00:07Z") });
    let current = waiting("queued");
    const { sent } = open({ [CALL]: () => current, ...FILES });
    await tick(0);
    expect(screen.getByRole("timer").textContent).toBe("Elapsed time 0:07");
    expect(screen.getByRole("status").textContent).toBe(
      "Waiting to be analysed",
    );
    current = waiting("processing");
    await tick(2000);
    expect(screen.getByRole("status").textContent).toBe("Analysing the scan");
    expect(screen.getByRole("timer").textContent).toBe("Elapsed time 0:09");
    current = scan();
    await tick(2000);
    expect(screen.getByText("Glioma")).toBeDefined();
    const asked = sent(CALL).length;
    await tick(60_000);
    expect(sent(CALL)).toHaveLength(asked); // finished: no more questions
  });

  it("a 3D study shows the step it is at", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-12-15T10:00:07Z") });
    let current: Scan = {
      ...waiting("processing"),
      progress: "Checking the files",
    };
    open({ [CALL]: () => current, ...FILES });
    await tick(0);
    expect(screen.getByRole("timer").previousSibling?.textContent).toBe("Checking the files");
    current = {
      ...waiting("processing"),
      progress: "Segmenting: outlining the tumor",
    };
    await tick(2000);
    expect(screen.getByRole("timer").previousSibling?.textContent).toBe("Segmenting: outlining the tumor");
    expect(screen.getByRole("status").textContent).toBe("Segmenting: outlining the tumor"); // read out
    expect(screen.queryByText("Checking the files")).toBeNull();
    current = scan();
    await tick(2000);
    expect(screen.queryByText(/Segmenting/)).toBeNull(); // only while it runs
  });

  it("a 3D study is not called slow while it takes its normal minutes", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-12-15T10:08:00Z") });
    const study = { sequences: ["t1c", "t2"], waiting_for: [], wait_minutes: 30, match_warning: null, t2_warning: null } as Scan["study"];
    open({ [CALL]: () => ({ ...waiting("processing"), study }) });
    await tick(0);
    expect(screen.getByText(/usually takes several minutes/)).toBeDefined();
    expect(screen.queryByText(/longer than usual/)).toBeNull();
    await tick(13 * 60_000);
    expect(screen.getByText(/longer than usual/)).toBeDefined();
  });

  it("keeps checking when the connection drops, and stops when the page is left", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-12-15T10:00:07Z") });
    let answer: Handler = () => waiting("processing");
    const { sent, view } = open({ [CALL]: (body) => answer(body), ...FILES });
    await tick(0);
    answer = refuse(0, "Cannot reach the server.");
    await tick(2000);
    expect(screen.getByRole("alert").textContent).toContain(
      "Cannot reach the server.",
    );
    expect(screen.getByRole("timer")).toBeDefined();
    answer = () => waiting("processing");
    await tick(2000);
    expect(screen.queryByRole("alert")).toBeNull();
    const asked = sent(CALL).length;
    view.unmount();
    await tick(60_000);
    expect(sent(CALL)).toHaveLength(asked);
  });

  it("says when it takes unusually long", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-12-15T10:05:00Z") });
    open({ [CALL]: () => waiting("queued") });
    await tick(0);
    expect(screen.getByText(/waited for an hour is deleted/)).toBeDefined();
  });

  it("rejected and failed scans show the API's reason and the way on", async () => {
    const reason =
      "We could not confirm this is a brain MRI. Check the file, or try another series from the same examination.";
    open({
      [CALL]: () =>
        scan({
          status: "rejected",
          error: reason,
          facts: null,
          analyzer: null,
        }),
    });
    expect(
      await screen.findByRole("heading", { name: "Scan not accepted" }),
    ).toBeDefined();
    expect(screen.getByRole("alert").textContent).toBe(reason);
    expect(
      screen.getByRole("link", { name: "New analysis" }).getAttribute("href"),
    ).toBe("/analyses/new");
    cleanup();
    open({
      [CALL]: () =>
        scan({
          status: "failed",
          error: "Reading the file took too long.",
          facts: null,
        }),
    });
    expect(
      await screen.findByRole("heading", { name: "Analysis failed" }),
    ).toBeDefined();
    expect(screen.getByRole("alert").textContent).toBe(
      "Reading the file took too long.",
    );
  });

  it("not confirmed as a brain MRI: the image for review, no score, no result", async () => {
    const reason =
      "We could not confirm this is a brain MRI. Check the file, or try another series from the same examination.";
    const notBrain: FactsCard = {
      input_type: "2d_image",
      is_brain_mri: false,
      tumor_present: null,
      tumor_type: null,
      hemisphere: null,
      regions: null,
      volume_ml: null,
      mask_file: null,
    };
    const analyzer = {
      name: "gate2-cls4-v1",
      mock: false,
      files: [],
      gate: { probability: 0.4237, threshold: 0.99755 },
    };
    const { sent } = open({
      [CALL]: () =>
        scan({ status: "rejected", refusal: "not_brain_mri", error: reason, facts: notBrain, analyzer }),
      ...FILES,
    });
    expect(
      await screen.findByRole("heading", { name: "Scan not accepted" }),
    ).toBeDefined();
    expect(screen.getByRole("alert").textContent).toBe(reason);
    expect(
      await screen.findByRole("img", { name: "The uploaded scan" }),
    ).toBeDefined();
    expect(document.body.textContent).not.toMatch(/score|0\.42|0\.99|gate2/i);
    expect(document.body.textContent).not.toMatch(/1 in 125|specialist should review the image/); // D236
    expect(screen.getByText("There is no result for this scan.")).toBeDefined();
    expect(screen.getByText(DISCLAIMER)).toBeDefined();
    expect(screen.queryByRole("region", { name: "Result" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Write report" })).toBeNull();
    expect(screen.queryByRole("button", { name: /anyway/i })).toBeNull(); // no "analyse anyway"
    expect(sent(`${CALL}/mask`)).toHaveLength(0);
  });

  it("skull-stripped: the reason and the image, no result", async () => {
    const reason =
      "This image appears skull-stripped. The 2D models were trained on images that include the skull. Please upload the 3D scan, or have a specialist review it.";
    open({
      [CALL]: () =>
        scan({ status: "rejected", refusal: "skull_stripped", error: reason, facts: null, analyzer: null }),
      ...FILES,
    });
    expect(await screen.findByRole("heading", { name: "Scan not accepted" })).toBeDefined();
    expect(screen.getByRole("alert").textContent).toBe(reason);
    expect(await screen.findByRole("img", { name: "The uploaded scan" })).toBeDefined();
    expect(screen.queryByText(/1 in 125/)).toBeNull();
    expect(screen.getByText("There is no result for this scan.")).toBeDefined();
    expect(screen.getByText(DISCLAIMER)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Write report" })).toBeNull();
  });

  it("an unknown scan is not found; a strange address never reaches the API", async () => {
    open({ [CALL]: refuse(404, "Scan not found.") });
    expect(
      await screen.findByRole("heading", { name: "Scan not found" }),
    ).toBeDefined();
    cleanup();
    const { calls } = open({}, "../auth/me");
    expect(
      await screen.findByRole("heading", { name: "Scan not found" }),
    ).toBeDefined();
    expect(calls.filter(({ call }) => call !== "GET /auth/me")).toEqual([]);
  });

  it("a first load that fails can be tried again", async () => {
    let answer = refuse(0, "Cannot reach the server.");
    open({ [CALL]: (body) => answer(body), ...FILES });
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Cannot reach the server.",
    );
    answer = () => scan();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Glioma")).toBeDefined();
  });
});

it("names the most likely type and the runner-up, rounded down, and no runner-up below 1%", () => {
  const classes = (...p: number[]) =>
    (["pituitary", "glioma", "meningioma"] as const).map((label, i) => ({ label, probability: p[i]! }));
  expect(classificationLine(classes(0.6999, 0.2999, 0.0002), null)).toBe(
    "Most likely pituitary tumor (69%); glioma also possible (29%).",
  );
  expect(classificationLine(classes(0.9949, 0.0099, 0.0001), null)).toBe(
    "Most likely pituitary tumor (99%); every other type is below 1%.",
  );
  expect(classificationLine([], "Uncertain")).toBeNull();
  expect(classificationLine(undefined, null)).toBeNull();
});

it("writes percentages and times plainly", () => {
  expect([0.57, 0.29, 0.6999, 0.7, 0.999, 1].map(percent)).toEqual([
    57, 29, 69, 70, 99, 100,
  ]);
  expect([-5000, 7900, 750_000, 3_723_000].map(elapsedText)).toEqual([
    "0:00",
    "0:07",
    "12:30",
    "1:02:03",
  ]);
});
