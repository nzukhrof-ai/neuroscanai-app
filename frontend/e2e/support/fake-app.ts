import { randomUUID } from "node:crypto";

import type { BrowserContext, Route } from "@playwright/test";

import type { PatientDetails, ReportTrail, Scan, ScanListItem, ScanReport } from "../../lib/api/scans";
import { FakeApi, madeUpAccounts, madeUpLog, SCAN_ID, type FakeUser } from "./fake-api";
import { madeUpEvaluations } from "./synthetic-evaluations";
import { greyPng, headPixels, pngMask, tumorPixels } from "./synthetic-images";
import { FIXED_BY_DESIGN, NOT_REVIEWED, NOTE_2D, NOTE_2D_NO_TYPE, reportOf, TEST_DETAILS, trail2d, trailOf } from "./synthetic-report";

// The whole app on made-up data, for "npm run dev:fake" (development only). FakeApi knows one scan,
// so there is one FakeApi per result and a small router in front of them:
// - `owner` alone holds the session, the accounts, the patient details and the lists;
// - the others answer only for their own scan, and are told before each call who is signed in.
// The lists are made from the results on every call, so they always say what the pages say.

type Answer = NonNullable<Parameters<Route["fulfill"]>[0]>;
type Handler = (route: Route) => Promise<void>;

interface Result {
  id: string;
  /** The email address of the account it belongs to. */
  account: string;
  api: FakeApi;
  handle: Handler;
  /** Set while a new upload is being "analysed". */
  startedAt: number | null;
  reportAskedAt: number | null;
}

export const CLINICIAN = "clinician@example.com";
export const RESEARCHER = "researcher@example.com";
export const ADMIN = "admin@example.com";
/** Signed up with Google, so without a password: Settings asks for a new sign-in first. */
export const GOOGLE_ONLY = "google@example.com";
/** Addresses that sign-in answers in a special way. */
export const UNCONFIRMED = "unconfirmed@example.com";
export const LOCKED = "locked@example.com";
/** In an email link: every other token is accepted. */
export const EXPIRED_TOKEN = "expired-link".padEnd(43, "x");

const UNCERTAIN = "Uncertain \u2014 specialist review recommended";
const CLOSING = "Review by a qualified specialist is required.";
const HOUR = 3600_000;
const STEP_MS = 2500;
const REPORT_MS = 6000;
const STEPS = [
  ["checking_files", "Checking the files"],
  ["segmenting", "Segmenting: outlining the tumor"],
  ["classifying", "Classifying the tumor type"],
  ["measuring", "Measuring side, regions and volume"],
] as const;

// ---- The made-up results. Each function gives a finished scan with the report it would get. ----

const SIZE_2D = 384;
const SIZE_3D = { dims: [120, 144, 60], spacing: [1.4, 1.4, 2.6] } as const;

const picture2d = greyPng(headPixels(SIZE_2D), SIZE_2D, SIZE_2D);
const outline2d = pngMask(tumorPixels(SIZE_2D), SIZE_2D, SIZE_2D);
const template3d = new FakeApi().use3dStudy(SIZE_3D);

/** The same head with brain where the tumor was. */
function healthyPicture(): Buffer {
  const tumor = tumorPixels(SIZE_2D);
  return greyPng(headPixels(SIZE_2D).map((grey, i) => (tumor[i] ? 130 + (i % 5) : grey)), SIZE_2D, SIZE_2D);
}

/** A report of plain sentences without a location claim, and its trail. */
function plainReport(api: FakeApi, findings: string[], impression: string[], given: Record<string, string>) {
  const lines = { findings, impression: [...impression, CLOSING] };
  const each = <T>(value: T) => ({ findings: findings.map(() => value), impression: lines.impression.map(() => value) });
  const report = reportOf({
    report: { ...lines, sources: [], model: "made-up", background: [], source_details: [] },
    checks: each({ status: "no_location_claim" as const, evidence: "No claim.", claims: [] }),
    shown: each({ status: "no_location_claim" as const, label: "\u2013", reason: null, claims: [] }),
    contradicted: null,
    test_fault: null,
    test_model: null,
    type_line: null,
    t2_warning: api.scan.study?.t2_warning ?? null,
    uncertain: api.scan.uncertain,
    uncertain_reason: api.scan.uncertain_reason,
    checks_disagree: api.scan.checks_disagree,
  });
  if (api.scan.input_type === "2d_image") {
    report.document!.examination = "MRI brain, single 2D image";
    report.document!.technique = ["One 2D image was analysed.", "Its MRI sequence is not recorded."];
    // As backend/app/reports/layout.py (D236): one note instead of what a 2D image cannot say.
    const { tumor_present, tumor_type } = api.scan.facts;
    const typed = tumor_present && tumor_type?.label !== "cannot_determine" && !api.scan.checks_disagree;
    report.document!.findings = [
      ...report.document!.findings.filter(({ text }) => !/cannot be (verified for this scan|measured on a 2D image)\.$/.test(text)),
      { text: typed ? NOTE_2D : NOTE_2D_NO_TYPE, check: null, place: null, edited: false },
    ];
  }
  const { findings: shownFindings, impression: shownImpression } = report.document!;
  const sentences: ReportTrail["final"]["sentences"] = [...shownFindings, ...shownImpression].flatMap(
    ({ text, check, place }) =>
      place ? [{ section: place.section, text, original: null, status: check!.status, label: check!.label }] : [],
  );
  api.reportToCome = report;
  api.trail = trailOf({
    ...trail2d(FIXED_BY_DESIGN),
    facts: {
      note: trailOf().facts.note,
      given: Object.entries(given).map(([label, value]) => ({ label, value })),
      also_measured: [],
    },
    check: { note: "No sentence of this report names a location that could be checked.", sentences: [] },
    final: { status: NOT_REVIEWED, sentences, history: [] },
  });
}

function image2d(label: "glioma" | "meningioma" | "pituitary", confidence: number): FakeApi {
  const api = new FakeApi();
  const uncertain = confidence < 0.7;
  api.scanImage = picture2d;
  api.scanMask = outline2d;
  api.scan.analyzer = { name: "made-up-2d", mock: false, outline_area_percent: 2 };
  api.scan.facts.tumor_type = { label, confidence, uncertain };
  if (uncertain) api.scan.uncertain = UNCERTAIN;
  const percent = `${Math.round(confidence * 100)}%`;
  plainReport(
    api,
    [
      "A tumor is outlined in the scan.",
      "The side and region of the tumor cannot be verified for this scan.",
      "The volume cannot be measured on a 2D image.",
      `The appearance suggests a ${label} tumor (model confidence ${percent}).`,
    ],
    [`The result suggests a ${label} tumor.`, ...(uncertain ? ["The result is uncertain."] : [])],
    {
      Scan: "2D image",
      "Tumor type": `${label[0]!.toUpperCase()}${label.slice(1)} (${percent} confidence)`,
      Certainty: uncertain ? "Uncertain" : "Certain",
    },
  );
  return api;
}

function noTumor2d(): FakeApi {
  const api = image2d("glioma", 0.88).useNoTumor();
  api.scanImage = healthyPicture();
  api.scan.analyzer!.outline_area_percent = null;
  plainReport(api, ["No tumor was found in the scan."], ["The result suggests no tumor."], {
    Scan: "2D image",
    "Tumor type": "No tumor (88% confidence)",
    Certainty: "Certain",
  });
  return api;
}

function checksDisagree2d(): FakeApi {
  const api = image2d("pituitary", 0.98);
  const headline = "Checks disagree: possible abnormal area. Specialist review required.";
  api.scan.facts.tumor_type.uncertain = true;
  Object.assign(api.scan, {
    uncertain: UNCERTAIN,
    uncertain_reason: "The two checks disagree.",
    checks_disagree: { headline, resembles: "Outline resembles: pituitary" },
  });
  plainReport(api, ["An abnormal area may be present."], ["The two checks of this image disagree."], {
    Scan: "2D image",
    Certainty: "Uncertain",
  });
  return api;
}

function notOutlined2d(): FakeApi {
  const api = image2d("glioma", 0.5);
  api.scanMask = null;
  Object.assign(api.scan, {
    uncertain: UNCERTAIN,
    uncertain_reason: "A tumor is suspected but could not be outlined, so its type cannot be determined.",
  });
  Object.assign(api.scan.facts, {
    tumor_type: { label: "cannot_determine", confidence: null, uncertain: true },
    mask_file: null,
  });
  plainReport(api, ["A tumor is suspected but could not be outlined."], ["The tumor type cannot be determined."], {
    Scan: "2D image",
    "Tumor type": "Not determined",
    Certainty: "Uncertain",
  });
  return api;
}

function study3d(): FakeApi {
  const api = new FakeApi();
  const { scanImage, scanMask, scanT2, scanMesh, scan } = template3d;
  Object.assign(api, { scanImage, scanMask, scanT2, scanMesh, scan: structuredClone(scan) });
  // The report of the tests says other numbers than this drawn head has: the same report, with its own.
  const { tumor_core_ml, whole_tumor_ml } = api.scan.analyzer!.volumes!;
  const fitted = <T>(value: T): T =>
    JSON.parse(
      JSON.stringify(value)
        .replaceAll("24.1", String(tumor_core_ml))
        .replaceAll("41 mL", `${whole_tumor_ml} mL`)
        .replaceAll("61%", "93%")
        .replaceAll("(30%)", "(6%)")
        .replaceAll("The result is uncertain.", "The confidence of the model is 93%.")
        .replaceAll('"value":"Uncertain"', '"value":"Certain"'),
    ) as T;
  const plain = { uncertain: null, type_line: null, test_fault: null, test_model: null };
  api.reportToCome = fitted(reportOf(plain));
  api.trail = fitted(trailOf());
  return api;
}

function studyWithoutT2(): FakeApi {
  const api = study3d().useNoT2();
  const { tumor_core_ml } = api.scan.analyzer!.volumes!;
  plainReport(
    api,
    ["A tumor is outlined in the scan.", "The side and region of the tumor cannot be verified for this scan."],
    ["The result suggests a glioma.", "The result is uncertain."],
    {
      Scan: "3D scan",
      "Tumor type": "Glioma (93% confidence)",
      Certainty: "Uncertain",
      "Tumor core volume": `${tumor_core_ml} mL`,
    },
  );
  return api;
}

function noTumor3d(): FakeApi {
  const api = study3d().useNoTumor();
  Object.assign(api.scan.analyzer!, { volumes: null, classes: [] });
  plainReport(api, ["No tumor was found in the scan."], ["The result suggests no tumor."], {
    Scan: "3D scan",
    "Tumor type": "No tumor (88% confidence)",
    Certainty: "Certain",
  });
  return api;
}

function noOrientation(): FakeApi {
  const api = study3d().useNoOrientation();
  plainReport(
    api,
    ["A tumor is outlined in the scan.", "The side and region of the tumor cannot be verified for this scan."],
    ["The result suggests a glioma."],
    { Scan: "3D scan", "Tumor type": "Glioma (93% confidence)", Certainty: "Certain" },
  );
  return api;
}

/** Every notice a result can have beside it. */
function allNotices(): FakeApi {
  const api = study3d();
  api.scan.analyzer!.mock = true;
  api.scan.study!.match_warning =
    "The files could not show that the T1C and T2 are from the same patient and examination. Check them.";
  Object.assign(api.scan, { burned_in_text_warning: "This type of image often has text in the picture. Check it for patient details." });
  return api;
}

/** A finished 3D scan of which the outline, or the image itself, cannot be loaded. */
function broken(file: "scanMask" | "scanImage"): FakeApi {
  const api = study3d();
  api[file] = null;
  return api;
}

function reportFailed(): FakeApi {
  const api = study3d();
  api.report = reportOf({ status: "failed", error: "The report could not be written. Try again.", report: null, checks: null });
  return api;
}

function stopped(status: "rejected" | "failed", error: string, refusal: Scan["refusal"] = null): FakeApi {
  const api = new FakeApi();
  if (refusal) api.scanImage = picture2d;
  Object.assign(api.scan, { status, error, refusal, facts: null, analyzer: null });
  return api;
}

const notAccepted = () =>
  stopped(
    "rejected",
    "We could not confirm this is a brain MRI. Check the file, or try another series from the same examination.",
  );

function running(): FakeApi {
  const api = study3d();
  Object.assign(api.scan, { status: "processing", step: STEPS[1][0], progress: STEPS[1][1] });
  return api;
}

function choosingSeries(): FakeApi {
  const api = study3d().useSeries(picture2d);
  api.series!.expires_at = new Date(Date.now() + 45 * 60_000).toISOString();
  return api;
}

function waitingForT2(): FakeApi {
  const api = study3d();
  api.scan.status = "awaiting_files";
  Object.assign(api.scan.study!, { waiting_for: ["t2"] });
  return api;
}

/** Waits for hours already, so its page also says that this takes longer than usual. */
function inTheQueue(): FakeApi {
  const api = study3d();
  api.scan.status = "queued";
  return api;
}

interface Row {
  make: () => FakeApi;
  report?: "written" | "approved";
  patient?: boolean;
}

/** The first five are what the Dashboard shows. */
const NEWEST: Row[] = [
  { make: running, patient: true },
  { make: study3d, report: "written", patient: true },
  { make: () => image2d("meningioma", 0.61), report: "written" },
  { make: noTumor2d, report: "written", patient: true },
  { make: notAccepted },
];
const OLDER: Row[] = [
  { make: choosingSeries },
  { make: study3d, report: "approved", patient: true },
  { make: checksDisagree2d, patient: true },
  { make: () => image2d("pituitary", 0.84), report: "written", patient: true },
  { make: () => stopped("failed", "Reading the file took too long. Try again, or upload a smaller series.") },
  { make: studyWithoutT2 },
  { make: notOutlined2d, report: "written", patient: true },
  { make: () => image2d("glioma", 0.93), patient: true },
  {
    make: () =>
      stopped(
        "rejected",
        "This image appears skull-stripped. The 2D models were trained on images that include the skull. Please upload the 3D scan, or have a specialist review it.",
        "skull_stripped",
      ),
  },
  { make: waitingForT2 },
  { make: inTheQueue },
  { make: noTumor3d, report: "written", patient: true },
  { make: noOrientation, report: "written", patient: true },
  { make: allNotices, report: "written", patient: true },
  { make: () => broken("scanMask"), report: "written", patient: true },
  { make: () => broken("scanImage"), report: "written", patient: true },
  { make: reportFailed, patient: true },
];
const ROWS = 28; // more than one page of the History

// ---- The router ----

/** What FakeApi would do with a browser: which addresses it answers, and how. */
async function installed(api: FakeApi): Promise<{ matches: (url: URL) => boolean; handle: Handler }> {
  let found: { matches: (url: URL) => boolean; handle: Handler } | null = null;
  const context = {
    route: async (matches: (url: URL) => boolean, handle: Handler) => {
      found = { matches, handle };
    },
  };
  await api.install(context as unknown as BrowserContext);
  return found!;
}

/** Asks one FakeApi. It knows its scan as SCAN_ID; the browser knows it as `id`. */
async function ask(handle: Handler, route: Route, id: string | null): Promise<Answer> {
  const request = route.request();
  let answer: Answer = {};
  const forwarded = {
    request: () => ({
      method: () => request.method(),
      url: () => (id ? request.url().replace(id, SCAN_ID) : request.url()),
      headers: () => request.headers(),
      postDataJSON: () => request.postDataJSON() as unknown,
    }),
    fulfill: async (given: Answer) => {
      answer = given;
    },
  };
  await handle(forwarded as unknown as Route);
  if (id && typeof answer.body === "string") answer = { ...answer, body: answer.body.replaceAll(SCAN_ID, id) };
  return answer;
}

export class FakeApp {
  readonly owner = new FakeApi();
  private readonly accounts = new Map<string, FakeUser>();
  private readonly patients = new Map<string, PatientDetails>();
  private results: Result[] = [];
  private answerOwner!: Handler;
  private queue: Promise<void> = Promise.resolve();
  /** For the account without a password: whether it signed in again after it was asked to. */
  private fresh: "old" | "asked" | "new" = "old";
  /** Sign in with Google leads to an existing account and to a new one in turn. */
  private googleTurn = 0;

  async install(context: BrowserContext): Promise<void> {
    const { owner } = this;
    const account = (n: number, email: string, role: FakeUser["role"], full_name: string | null = null) =>
      this.accounts.set(email, {
        id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
        email,
        full_name,
        role,
        two_factor_enabled: role === "admin", // required for admins (SECURITY.md section 2)
        has_password: true,
      });
    account(1, CLINICIAN, "clinician", "Dr. Example");
    account(2, RESEARCHER, "researcher");
    account(3, ADMIN, "admin");
    account(4, GOOGLE_ONLY, "clinician");
    this.accounts.get(GOOGLE_ONLY)!.has_password = false;
    owner.signIn(this.accounts.get(CLINICIAN));
    owner.accounts = madeUpAccounts();
    owner.log = madeUpLog(owner.accounts);
    owner.evaluations = madeUpEvaluations();
    owner.regions = template3d.regions;

    for (let i = 0; i < ROWS; i += 1) {
      const row = NEWEST[i] ?? OLDER[(i - NEWEST.length) % OLDER.length]!;
      const id = `${(0x3f9c21a0 + i * 7919).toString(16)}-0000-4000-8000-${String(i).padStart(12, "0")}`;
      const created = Date.now() - (i === 0 ? 60_000 : i * 19 * HOUR);
      const result = await this.add(id, CLINICIAN, row.make(), created);
      if (row.patient) {
        const number = String(ROWS - i).padStart(4, "0");
        this.patients.set(id, { ...TEST_DETAILS, name: `Test Patient ${number}`, patient_id: `TEST-${number}`, referring_doctor: "Dr. Sample" });
      }
      if (row.report) result.api.report = result.api.reportToCome;
      if (row.report === "approved") {
        const status = "Reviewed and approved by Dr. Example on 15 December 2026, 10:20 (UTC)";
        Object.assign(result.api.report!.review!, { approved: true, suggested_name: "Dr. Example", status });
        result.api.trail.final.status = status;
      }
    }

    const { matches, handle } = await installed(owner);
    this.answerOwner = handle;
    await context.route(matches, (route) => {
      // One at a time: the owner looks at one scan's patient details at a time.
      const turn = this.queue.then(async () => route.fulfill(await this.answer(route)));
      this.queue = turn.catch((error: unknown) => {
        // A page that was closed or left no longer wants its answer.
        if (!/closed|already handled|disposed/i.test(String(error))) console.error("dev:fake:", error);
      });
      return this.queue;
    });
  }

  private async add(id: string, account: string, api: FakeApi, created: number): Promise<Result> {
    const at = new Date(created).toISOString();
    const later = new Date(created + 60_000);
    Object.assign(api.scan, { created_at: at, finished_at: at });
    const written = `${later.toLocaleString("en-GB", { dateStyle: "long", timeStyle: "short", timeZone: "UTC" }).replace(" at ", ", ")} (UTC)`;
    Object.assign(api.reportToCome, { created_at: later.toISOString(), finished_at: later.toISOString() });
    const date = api.reportToCome.document?.header.find(({ label }) => label === "Report date");
    if (date) date.value = written;
    const { handle } = await installed(api);
    const result: Result = { id, account, api, handle, startedAt: null, reportAskedAt: null };
    this.results.push(result);
    return result;
  }

  /** The "worker": a new upload goes through its steps, a report gets written. Not the running example. */
  private work(result: Result): void {
    const { api } = result;
    if (result.startedAt !== null) {
      // A 2D image stays at the first step (docs/api.md).
      const steps = api.scan.input_type === "2d_image" ? STEPS.slice(0, 1) : STEPS;
      const step = steps[Math.floor((Date.now() - result.startedAt) / STEP_MS)];
      if (step) {
        Object.assign(api.scan, { status: "processing", step: step[0], progress: step[1] });
      } else {
        Object.assign(api.scan, { status: "done", step: null, progress: null, finished_at: new Date().toISOString() });
        result.startedAt = null;
      }
    }
    const writing = api.report?.status === "queued" || api.report?.status === "processing";
    if (!writing) result.reportAskedAt = null;
    else if (result.reportAskedAt === null) result.reportAskedAt = Date.now();
    else if (Date.now() - result.reportAskedAt > REPORT_MS) api.report = api.reportToCome;
  }

  private row({ id, api }: Result): ScanListItem {
    const { scan } = api;
    const done = scan.status === "done";
    const type = done ? scan.facts.tumor_type : null;
    const disagree = scan.checks_disagree !== null;
    return {
      id,
      status: scan.status as ScanListItem["status"],
      upload_format: scan.upload_format as ScanListItem["upload_format"],
      input_type: done ? (scan.input_type as ScanListItem["input_type"]) : null,
      result: type && {
        label: type.label as NonNullable<ScanListItem["result"]>["label"],
        confidence: disagree ? null : type.confidence,
        uncertain: type.uncertain,
        checks_disagree: disagree,
      },
      analyzer: done ? scan.analyzer : null,
      report: api.report?.status ?? null,
      patient_id: this.patients.get(id)?.patient_id ?? null,
      created_at: scan.created_at,
      finished_at: done ? scan.finished_at : null,
    };
  }

  private async answer(route: Route): Promise<Answer> {
    const { owner } = this;
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const call = `${request.method()} ${path}`;

    const mine = this.results.filter(({ account }) => account === owner.user.email);
    mine.forEach((result) => this.work(result));
    owner.history = mine
      .map((result) => this.row(result))
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    owner.approvedReports = mine.filter(({ api }) => api.report?.review?.approved).length;
    const latest = owner.history.find((scan) => scan.input_type === "3d_volume" && scan.status === "done");
    const its = mine.find((one) => one.id === latest?.id);
    owner.latest3d =
      latest && its
        ? { scan: { ...its.api.scan, id: its.id, report: latest.report }, patient: { ...owner.patientShown(latest), referring_doctor: this.patients.get(its.id)?.referring_doctor ?? null } }
        : null;

    if (/^POST \/scans(\/studies(\/examination)?)?$/.test(call)) return this.upload(route, path);

    const id = /^\/scans\/([0-9a-f]{8}-[0-9a-f-]{27})(\/|$)/i.exec(path)?.[1];
    if (id) {
      const result = mine.find((one) => one.id === id.toLowerCase());
      if (owner.signedIn && !result) {
        return { status: 404, contentType: "application/json", body: JSON.stringify({ detail: "Scan not found." }) };
      }
      if (!result || call === `DELETE /scans/${id}`) return this.askOwner(route, call);
      return path.endsWith("/patient-details") ? this.patientDetails(route, result) : this.askResult(route, result);
    }
    return this.askOwner(route, call);
  }

  /** What FakeApi does not know: new accounts, email links, and refusals before and after sign-in. */
  private async account(route: Route, call: string): Promise<Answer | null> {
    const reply = (status: number, body: object, headers = {}): Answer => ({
      status, headers, contentType: "application/json", body: JSON.stringify(body),
    });
    const sent = () => (route.request().postDataJSON() ?? {}) as { email?: string; token?: string };
    switch (call) {
      case "POST /auth/register":
      case "POST /auth/resend-verification":
      case "POST /auth/password-reset/request":
        return reply(202, { message: "Check your email. If the address can be used, we sent a link to it." });
      case "POST /auth/verify-email":
      case "POST /auth/password-reset/confirm":
        return sent().token === EXPIRED_TOKEN
          ? reply(400, { detail: "This link is invalid or has expired. Ask for a new one." })
          : reply(200, { message: "Done." });
      case "POST /auth/login": {
        const { email } = sent();
        if (email === UNCONFIRMED) {
          return reply(403, { detail: "Confirm your email address before signing in. You can ask for a new link." });
        }
        if (email === LOCKED) {
          await new Promise((resolve) => setTimeout(resolve, 5000)); // long enough for "Still checking"
          return reply(429, { detail: "Too many failed sign-ins. The account is locked." }, { "Retry-After": "1800" });
        }
        if (this.fresh === "asked") this.fresh = "new";
        return null;
      }
      case "POST /auth/2fa/setup":
      case "POST /auth/me/export":
      case "POST /auth/me/delete":
        if (!this.owner.signedIn || this.owner.user.has_password || this.fresh === "new") return null;
        this.fresh = "asked";
        return reply(403, { detail: "For your security, sign in again before you do this." });
      default:
        return null;
    }
  }

  /** The session, the accounts and the lists. */
  private async askOwner(route: Route, call: string): Promise<Answer> {
    const { owner } = this;
    const special = await this.account(route, call);
    if (special) return special;
    // Each refresh gives a new token here, as in the real API: only reusing an old one ends a session.
    if (call === "POST /auth/refresh" && owner.signedIn) owner.expireAccessToken();
    if (call === "POST /auth/login") {
      const { email } = (route.request().postDataJSON() ?? {}) as { email?: string };
      const user = this.accounts.get(email ?? "");
      if (user) owner.user = user;
      owner.deleted = !user;
    }
    if (call === "GET /auth/google/start") {
      const user = this.accounts.get(CLINICIAN);
      if (user) owner.user = user;
      const known = this.googleTurn++ % 2 === 0;
      owner.googlePending = known
        ? user ? { kind: "link", email: user.email } : null
        : { kind: "sign_up", email: "new.person@example.com" };
      owner.googleLandsOn = known ? "/sign-in/google/link" : "/sign-up/google";
    }
    const before = owner.history.map(({ id }) => id);
    const answer = await ask(this.answerOwner, route, null);

    if (call.startsWith("DELETE ")) {
      const gone = before.filter((id) => !owner.history.some((scan) => scan.id === id));
      this.forget((result) => gone.includes(result.id));
    }
    if (call === "POST /auth/me/delete" && owner.deleted) {
      this.accounts.delete(owner.user.email);
      this.forget((result) => result.account === owner.user.email);
    } else if (this.accounts.has(owner.user.email)) {
      this.accounts.set(owner.user.email, owner.user); // two-factor turned on or off
    }
    return answer;
  }

  private forget(gone: (result: Result) => boolean): void {
    this.results.filter(gone).forEach(({ id }) => this.patients.delete(id));
    this.results = this.results.filter((result) => !gone(result));
  }

  /** Kept by the owner; it is lent the report, because a change ends an approval (D213). */
  private async patientDetails(route: Route, { id, api }: Result): Promise<Answer> {
    const { owner } = this;
    owner.patient = this.patients.get(id) ?? null;
    owner.report = api.report;
    const answer = await ask(this.answerOwner, route, id);
    if (owner.patient) this.patients.set(id, owner.patient);
    else this.patients.delete(id);
    owner.patient = null;
    owner.report = null;
    return answer;
  }

  /** One scan: its result, files, series and report. */
  private async askResult(route: Route, result: Result): Promise<Answer> {
    const { api, id } = result;
    const { signedIn, accessValid, user } = this.owner;
    Object.assign(api, { signedIn, accessValid, user, patient: this.patients.get(id) ?? null });
    // Only a clinician edits and approves (SECURITY.md section 11).
    for (const report of [api.report, api.reportToCome] as (ScanReport | null)[]) {
      if (report?.review) report.review.can_review = user.role === "clinician";
    }
    const answer = await ask(result.handle, route, id);
    const call = `${route.request().method()} ${new URL(route.request().url()).pathname}`;
    if (answer.status === 202 && /^(PUT .*\/sequences\/t2|POST .*\/series)$/.test(call)) this.start(result);
    return answer;
  }

  private start(result: Result): void {
    if (result.api.scan.study) Object.assign(result.api.scan.study, { waiting_for: [] });
    result.startedAt = Date.now();
    this.work(result);
  }

  /** What the file holds does not matter: each kind of upload leads to its ready-made result. */
  private async upload(route: Route, path: string): Promise<Answer> {
    const whole = path.endsWith("/examination");
    const api = path === "/scans" ? image2d("glioma", 0.93) : whole ? choosingSeries() : study3d();
    const result = await this.add(randomUUID(), this.owner.user.email, api, Date.now());
    const answer = await this.askResult(route, result);
    if (answer.status !== 202) this.forget((one) => one === result);
    else if (path === "/scans") this.start(result);
    else if (!whole) {
      api.scan.status = "awaiting_files";
      Object.assign(api.scan.study!, { waiting_for: ["t2"] });
    }
    return answer;
  }
}
