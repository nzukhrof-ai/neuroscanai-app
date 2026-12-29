import type { BrowserContext, Request, Route } from "@playwright/test";

import type { AdminUser, AuditEntry } from "../../lib/api/admin";
import type { Evaluations } from "../../lib/api/evaluations";
import type {
  AnalyzerInfo,
  PatientDetails,
  PatientShown,
  ReportTrail,
  ScanListItem,
  ScanReport,
  SentenceEdit,
  SeriesList,
  StudyInfo,
} from "../../lib/api/scans";
import { headMesh } from "./synthetic-mesh";
import { headRegions, headStudy, headVolume, niftiGz, type HeadSize } from "./synthetic-images";
import { NO_EVALUATIONS } from "./synthetic-evaluations";
import { DRAFT_BANNER, NOT_REVIEWED, reportOf, trailOf, withPatient } from "./synthetic-report";

// A fake of the NeuroScanAI API for the browser suite in CI (D91). It answers every API path of
// the page's own address (D75), for every tab of a browser context, from one in-memory state,
// following docs/api.md where the frontend depends on it:
// - the CSRF header is required on every POST, as the API does (403 with the API's text);
// - signed-in calls answer 401 "Sign in to continue." while the access token is expired, until
//   one POST /auth/refresh; a second refresh with no sign-in in between would be a reused token,
//   so the fake ends the session then, like the real one;
// - the two-factor endpoints answer a wrong password or code with their own 401;
// - unknown fields in a body are refused with 422;
// - POST /scans takes only a raw application/octet-stream body (the content is checked in the
//   upload tests and by the live check, because Chromium does not show a Blob body to a route).
// Pages, scripts, the CSP and headers come from the real Next.js production server.

export const PASSWORD = ["glacier", "violin", "tundra", "41"].join("-");
/** The only code the fake's "authenticator app" shows. */
export const APP_CODE = "123456";
// Synthetic values of the real shape (gitleaks: nothing key-shaped in the source).
export const SECRET = "SYNTHETIC".padEnd(32, "A");
export const CSRF = "csrf-e2e";

const LIMITATION_APPROVED = "This report was drafted by AI for decision support.";
const REPORT_CHANGED = "The report changed in another window. Reload the page.";
const NO_PATIENT = "Add the patient's name and ID before approving.";
const SIGN_IN_REQUIRED = "Sign in to continue.";
const PATIENT_FIELDS = ["name", "patient_id", "age", "sex", "referring_doctor", "indication", "exam_date"];
const CSRF_FAILED = "Missing or invalid security token. Reload the page and try again.";
const START_AGAIN = "This step has expired. Start again with Sign in with Google.";
const WRONG_CODE = "The code is incorrect. Check the time on your phone and try again.";
const SAVE_CODES =
  "Save these recovery codes somewhere safe. Each works once if you lose your phone. They are shown only now.";

/** The scan every upload becomes. */
export const SCAN_ID = "00000000-0000-4000-8000-0000000000aa";

/** GET /scans/{id} of a finished 2D scan (docs/api.md); tests change what they need. */
function finishedScan() {
  return {
    id: SCAN_ID,
    status: "done",
    upload_format: "png",
    input_type: "2d_image",
    study: null as StudyInfo | null,
    progress: null as string | null,
    step: null as "checking_files" | "segmenting" | "classifying" | "measuring" | null,
    burned_in_text_warning: null as string | null,
    orientation_warning: null as string | null,
    error: null as string | null,
    refusal: null as "not_brain_mri" | "skull_stripped" | null,
    test_banner: null as string | null,
    facts: {
      input_type: "2d_image",
      is_brain_mri: true,
      tumor_present: true,
      tumor_type: { label: "glioma", confidence: 0.93 as number | null, uncertain: false },
      hemisphere: "cannot_verify" as string | null,
      regions: [] as string[],
      volume_ml: null as number | null,
      mask_file: "masks/00000000-0000-4000-8000-0000000000bb.nii.gz" as string | null,
    },
    uncertain: null as string | null,
    uncertain_reason: null as string | null,
    checks_disagree: null as { headline: string; resembles: string } | null,
    analyzer: { name: "mock-1", mock: true } as AnalyzerInfo,
    disclaimer: "Decision support only. Not a diagnosis. Review by a qualified specialist is required.",
    created_at: new Date().toISOString(),
    finished_at: new Date().toISOString(),
  };
}

/** Rows for GET /scans, newest first: every kind of result and state (a made-up history). */
export function madeUpHistory(count: number): ScanListItem[] {
  const results = [
    { label: "glioma", confidence: 0.93, uncertain: false },
    { label: "meningioma", confidence: 0.61, uncertain: true },
    { label: "no_tumor", confidence: 0.88, uncertain: false },
    { label: "pituitary", confidence: 0.84, uncertain: false },
  ] as const;
  return Array.from({ length: count }, (_, i) => {
    const status = i === 0 ? "processing" : i % 9 === 5 ? "rejected" : i % 9 === 7 ? "failed" : "done";
    const done = status === "done";
    const flat = i % 3 === 1;
    const created = new Date(Date.UTC(2026, 11, 16, 9, 30) - i * 19 * 3600_000).toISOString();
    return {
      id: `${(0x3f9c21a0 + i * 7919).toString(16)}-0000-4000-8000-${String(i).padStart(12, "0")}`,
      status,
      upload_format: flat ? "png" : i % 2 ? "nifti_gz" : "dicom_zip",
      input_type: status === "processing" ? null : flat ? "2d_image" : "3d_volume",
      result: done ? results[i % results.length]! : null,
      analyzer: done ? { name: "mock-1", mock: true } : null,
      report: done && i % 2 === 0 ? "done" : null,
      patient_id: i % 4 === 3 ? null : `TEST-${String(count - i).padStart(4, "0")}`,
      created_at: created,
      finished_at: status === "processing" ? null : created,
    };
  });
}

/** Accounts for the admin page, newest first (made up). */
export function madeUpAccounts(): AdminUser[] {
  const names = ["h.malik", "s.ahmed", "research.lab", "a.khan", "m.raza", "f.iqbal", "admin"];
  return names.map((name, i) => ({
    id: `00000000-0000-4000-8000-${String(100 + i).padStart(12, "0")}`,
    email: `${name}@example.com`,
    role: name === "admin" ? "admin" : i % 3 === 2 ? "researcher" : "clinician",
    email_confirmed: i !== 0,
    two_factor_enabled: name === "admin" || i % 2 === 1,
    created_at: new Date(Date.UTC(2026, 11, 15, 8, 12) - i * 53 * 3600_000).toISOString(),
  }));
}

/** Audit entries about those accounts, newest first. */
export function madeUpLog(accounts: AdminUser[]): AuditEntry[] {
  const person = (i: number) => ({ id: accounts[i]!.id, email: accounts[i]!.email });
  const admin = person(accounts.length - 1);
  const ip = (n: number) => `192.0.2.${n}`; // addresses reserved for examples
  const scan = "3f9c21a0-0000-4000-8000-000000000001";
  const rows: Omit<AuditEntry, "id" | "time">[] = [
    { event: "admin.audit_chain_checked", actor: admin, user: null, details: { ok: true, entries: 1283, ip: ip(4) } },
    {
      event: "admin.role_changed",
      actor: admin,
      user: person(2),
      details: { from: "clinician", to: "researcher", via: "admin_page", ip: ip(4) },
    },
    { event: "report.downloaded", actor: person(1), user: null, details: { scan_id: scan } },
    { event: "report.approval_removed", actor: person(1), user: null, details: { scan_id: scan, because: "edit" } },
    { event: "report.edited", actor: person(1), user: null, details: { scan_id: scan, edits: 1, warnings: 0 } },
    { event: "report.approved", actor: person(1), user: null, details: { scan_id: scan, edits: 0 } },
    { event: "patient.details_added", actor: person(1), user: null, details: { scan_id: scan, fields: "patient_id, age" } },
    {
      event: "report.finished",
      actor: person(1),
      user: null,
      details: {
        scan_id: scan,
        status: "done",
        device: "cuda and cpu",
        models_sha256: "5c1e0f7a92b34d68",
        times: "writing report 31.4 s, checking claims 0.6 s",
      },
    },
    { event: "scan.file_viewed", actor: person(1), user: null, details: { scan_id: scan, file: "mesh" } },
    {
      event: "scan.finished",
      actor: person(1),
      user: null,
      details: {
        scan_id: scan,
        status: "done",
        device: "cuda",
        models_sha256: "a17be04c55d2f093",
        times: "reading files 2.1 s, outline 48.7 s, tumor type 1.9 s, side and regions 0.4 s, facts 0.8 s, 3D model 1.6 s",
      },
    },
    { event: "scan.model_3d_built", actor: person(1), user: null, details: { scan_id: scan, bytes: 612345 } },
    { event: "scan.uploaded", actor: person(1), user: null, details: { scan_id: scan, format: "nifti_gz", bytes: 8412331 } },
    { event: "auth.login_succeeded", actor: person(1), user: null, details: { method: "authenticator", ip: ip(21) } },
    { event: "auth.login_failed", actor: person(1), user: null, details: { reason: "wrong_code", ip: ip(21) } },
    { event: "auth.login_failed", actor: null, user: null, details: { reason: "unknown_email", ip: ip(77) } },
    {
      event: "account.deleted",
      actor: { id: "9be1f0c2-0000-4000-8000-000000000009", email: null },
      user: null,
      details: { scans: 3, files: 7, ip: ip(30) },
    },
    { event: "admin.2fa_reset", actor: null, user: person(3), details: { via: "command_line", sessions_ended: 2 } },
    { event: "auth.password_reset_completed", actor: person(4), user: null, details: { ip: ip(12) } },
  ];
  return rows.map((row, i) => ({
    ...row,
    id: 1284 - i,
    time: new Date(Date.UTC(2026, 11, 16, 10, 40) - i * 17 * 60_000).toISOString(),
  }));
}

export interface FakeUser {
  id: string;
  email: string;
  full_name: string | null;
  role: "clinician" | "researcher" | "admin";
  two_factor_enabled: boolean;
  has_password: boolean;
  photo_changed_at: string | null;
  suggest_two_factor: boolean;
}

type Reply = { status: number; body?: unknown; file?: Buffer; headers?: Record<string, string> };

const json = (status: number, body?: unknown): Reply => ({ status, body });

function recoveryCodes(round: number): string[] {
  return Array.from({ length: 10 }, (_, i) => `R${round}AA-BBBB-CCCC-${String(i).padStart(4, "0")}`);
}

export class FakeApi {
  user: FakeUser = {
    id: "00000000-0000-4000-8000-000000000001",
    email: "clinician@example.com",
    full_name: null,
    role: "clinician",
    two_factor_enabled: false,
    has_password: true,
    photo_changed_at: null, suggest_two_factor: false,
  };
  /** What the API made of the uploaded photo: here the upload itself. */
  photo: Buffer | null = null;
  private photoChanges = 0;
  signedIn = false;
  accessValid = true;
  /** Set when the Google callback would have sent the browser to a link or sign-up step. */
  googlePending: { kind: "link" | "sign_up"; email: string } | null = null;
  /** Where GET /auth/google/start sends the browser (standing in for the trip to Google). */
  googleLandsOn = "/sign-in/google/link";
  /** Milliseconds every refresh takes, so refreshes from two tabs would overlap. */
  refreshDelay = 0;
  rememberedDevices = 0;
  /** While set, uploads get no answer until it resolves. */
  holdUploads: Promise<void> | null = null;
  /** Set to refuse uploads, as the API does (for example 429). */
  refuseUpload: { status: number; detail: string } | null = null;
  scan = finishedScan();
  scanImage: Buffer | null = null;
  scanMask: Buffer | null = null;
  /** The T2 of a 3D study. */
  scanT2: Buffer | null = null;
  /** The series of an upload that holds several (useSeries); chosen ones are in `seriesChosen`. */
  series: SeriesList | null = null;
  seriesPreview: Buffer | null = null;
  seriesChosen: unknown = null;
  /** GET /scans: the user's history, newest first. */
  history: ScanListItem[] = [];
  /** GET /scans/dashboard: scans whose patient details are damaged, and the latest 3D scan (null: none). */
  damagedPatients = new Set<string>();
  latest3d: { scan: unknown; patient: PatientShown } | null = null;
  approvedReports = 0;
  /** GET /scans/{id}/report; null: none was asked for. */
  report: ScanReport | null = null;
  trail: ReportTrail = trailOf();
  /** The made-up region map of a 3D scan (use3dScan). */
  regions: Buffer | null = null;
  /** The patient details of the scan; null: none. */
  patient: PatientDetails | null = null;
  /** Set to refuse saving them, as the API does. */
  refusePatient: { status: number; detail: unknown } | null = null;
  /** What POST /scans/{id}/report leads to: queued, processing, then this. */
  reportToCome: ScanReport = reportOf();
  reportPdf = Buffer.from("%PDF-1.4 synthetic");
  dataZip = Buffer.from("PK synthetic");
  /** GET /evaluations, for researchers and admins (D219); no results file by default. */
  evaluations: Evaluations = NO_EVALUATIONS;
  /** The admin page. */
  accounts: AdminUser[] = [];
  log: AuditEntry[] = [];
  /** The user deleted the account. */
  deleted = false;

  /** The 3D view's model of that head; without it the API has none (use3dScan sets it). */
  scanMesh: Buffer | null = null;

  useMesh(size: HeadSize, outline: "brain" | "head"): this {
    this.scanMesh = headMesh(size, outline);
    return this;
  }

  /** The upload holds a whole examination: the page asks which series to use (D227). */
  useSeries(preview: Buffer): this {
    const one = (number: number, description: string | null, images: number, problem: string | null = null) => ({
      number,
      description,
      modality: "MR",
      images,
      date: "2026-12-20",
      roles: problem ? [] : (["t1c", "t2"] as ("t1c" | "t2")[]),
      problem,
      has_preview: problem === null,
    });
    this.series = {
      choose: ["t1c", "t2"],
      series: [
        one(1, "Localizer", 3, "Slices are missing, duplicated or unevenly spaced"),
        one(2, "AX T1 PRE", 24),
        one(3, "AX T1 POST GAD", 24),
        one(4, "AX T2 FSE", 24),
        one(5, "SAG T2 FSE", 30),
        one(6, null, 24),
      ],
      expires_at: "2026-12-15T10:45:00Z",
    };
    this.seriesPreview = preview;
    this.scan.status = "choosing_series";
    return this;
  }

  /** Makes the scan a 3D one: a drawn head with a tumor on the patient's left. */
  use3dScan(size: HeadSize): this {
    const { image, mask } = headVolume(size);
    this.scanImage = niftiGz(image, size.dims, size.spacing);
    this.regions = niftiGz(headRegions(size), size.dims, size.spacing);
    this.scanMask = niftiGz(mask, size.dims, size.spacing);
    this.useMesh(size, "head");
    Object.assign(this.scan, { upload_format: "dicom_zip", input_type: "3d_volume" });
    const millilitres = (mask.reduce((a, b) => a + b, 0) * size.spacing[0] * size.spacing[1] * size.spacing[2]) / 1000;
    Object.assign(this.scan.facts, {
      input_type: "3d_volume",
      hemisphere: "left",
      regions: ["frontal lobe"],
      volume_ml: Math.round(millilitres * 10) / 10,
    });
    return this;
  }

  /** Makes it a 3D study analysed by the real 3D models: T2, tumor core and edema, both volumes. */
  use3dStudy(size: HeadSize): this {
    this.use3dScan(size);
    const { t2, labels } = headStudy(size);
    this.scanT2 = niftiGz(t2, size.dims, size.spacing);
    this.scanMask = niftiGz(labels, size.dims, size.spacing);
    const voxel = (size.spacing[0] * size.spacing[1] * size.spacing[2]) / 1000;
    const ml = (counts: (label: number) => boolean) => Math.round(labels.filter(counts).length * voxel * 10) / 10;
    Object.assign(this.scan, {
      upload_format: "nifti_gz",
      study: { sequences: ["t1c", "t2"], waiting_for: [], wait_minutes: 30, match_warning: null, t2_warning: null },
      analyzer: {
        name: "nnunet3d-cls3d-v1",
        mock: false,
        files: [{ model: "nnunet3d-dataset501", version: "1", file: "fold_0/checkpoint_final.pth", sha256: "a".repeat(64) }],
        gate: null,
        segmentation: { setting: "B", description: "2 folds, left-right mirroring", device: "cpu", note: null },
        volumes: { tumor_core_ml: ml((n) => n === 1), whole_tumor_ml: ml((n) => n > 0) },
        classes: [
          { label: "glioma", probability: 0.93 },
          { label: "meningioma", probability: 0.0612 },
          { label: "pituitary", probability: 0.0088 },
        ],
        calibrated: true,
        location_note: null,
      },
    });
    this.scan.facts.volume_ml = ml((n) => n === 1);
    return this;
  }

  /** A 3D study without a T2 (D181, D184): warned, uncertain, no side and no regions; the volumes stay. */
  useNoT2(): this {
    Object.assign(this.scan.study!, {
      sequences: ["t1c"],
      t2_warning: "T2 is empty or missing; the outline may be less accurate.",
    });
    this.scan.uncertain = "Uncertain \u2014 specialist review recommended";
    this.scan.facts.tumor_type!.uncertain = true;
    Object.assign(this.scan.facts, { hemisphere: "cannot_verify", regions: [] });
    this.scan.analyzer!.location_note =
      "Side and regions cannot be verified for this scan, because its T2 is empty or missing.";
    return this;
  }

  /** The 3D file does not record its orientation (D104): no side, no regions, the volume stays. */
  useNoOrientation(): this {
    this.scan.upload_format = "nifti_gz";
    this.scan.orientation_warning = "This file does not record its orientation, so location cannot be verified.";
    Object.assign(this.scan.facts, { hemisphere: "cannot_verify", regions: [] });
    return this;
  }

  /** The analysis found nothing (docs/api.md): no type, side, volume or mask. */
  useNoTumor(): this {
    this.scanMask = null;
    Object.assign(this.scan.facts, {
      tumor_present: false,
      tumor_type: { label: "no_tumor", confidence: 0.88, uncertain: false },
      hemisphere: null,
      regions: [],
      volume_ml: null,
      mask_file: null,
    });
    return this;
  }

  /** Every API call, "METHOD /path", in order. */
  readonly calls: string[] = [];
  readonly queries: string[] = [];
  readonly bodies: { call: string; body: unknown }[] = [];

  private setupStarted = false;
  private codes: string[] = [];
  private codeRound = 0;
  private challenge = false;
  private refreshedSinceSignIn = false;

  /** Signed in already, as after an earlier visit. */
  signIn(overrides: Partial<FakeUser> = {}): this {
    this.user = { ...this.user, ...overrides };
    this.signedIn = true;
    this.accessValid = true;
    this.refreshedSinceSignIn = false;
    if (this.user.two_factor_enabled && this.codes.length === 0) this.codes = recoveryCodes(++this.codeRound);
    return this;
  }

  /** The 15-minute access token runs out; the refresh token still works (once). */
  expireAccessToken(): void {
    this.accessValid = false;
    this.refreshedSinceSignIn = false;
  }

  count(call: string): number {
    return this.calls.filter((entry) => entry === call).length;
  }

  async install(context: BrowserContext): Promise<void> {
    await context.route(
      (url) => /^\/(auth|scans)(\/|$)|^\/(health|evaluations)$/.test(url.pathname),
      (route) => this.handle(route),
    );
  }

  private async handle(route: Route): Promise<void> {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const call = `${request.method()} ${path}`;
    this.calls.push(call);
    this.queries.push(new URL(request.url()).search);
    const reply = await this.answer(call, request);
    await route.fulfill({
      status: reply.status,
      headers: reply.headers,
      contentType: reply.file ? "application/octet-stream" : reply.body === undefined ? undefined : "application/json",
      body: reply.file ?? (reply.body === undefined ? "" : JSON.stringify(reply.body)),
    });
  }

  private body(request: Request, allowed: string[]): Record<string, unknown> | Reply {
    const body = (request.postDataJSON() ?? {}) as Record<string, unknown>;
    this.bodies.push({ call: `${request.method()} ${new URL(request.url()).pathname}`, body });
    const unknown = Object.keys(body).filter((key) => !allowed.includes(key));
    if (unknown.length > 0) {
      return json(422, { detail: unknown.map((key) => ({ loc: ["body", key], msg: "Extra inputs are not permitted" })) });
    }
    return body;
  }

  private session(): Reply | null {
    if (!this.signedIn || !this.accessValid) return json(401, { detail: SIGN_IN_REQUIRED });
    return null;
  }

  /** /auth/admin (docs/api.md): for admins only. */
  private admin(call: string, request: Request): Reply {
    if (this.user.role !== "admin") return json(403, { detail: "Your account cannot do this." });
    const params = new URL(request.url()).searchParams;
    if (call === "GET /auth/admin/users") {
      const users = this.accounts.filter((user) => user.email.includes(params.get("email") ?? ""));
      return json(200, { users, total: users.length, next: null });
    }
    if (call === "GET /auth/admin/audit") {
      const [group, id] = [params.get("group"), params.get("user")];
      const entries = this.log.filter(
        (entry) =>
          (!group || entry.event.startsWith(`${group}.`)) && (!id || entry.actor?.id === id || entry.user?.id === id),
      );
      return json(200, { entries, next: null });
    }
    if (call === "POST /auth/admin/audit/verify") {
      const checked_at = new Date().toISOString();
      return json(200, { ok: true, entries_checked: 1284, first_broken_id: null, checked_at });
    }
    const change = /^POST \/auth\/admin\/users\/([0-9a-f-]{36})\/(role|reset-2fa)$/.exec(call);
    const user = this.accounts.find((one) => one.id === change?.[1]);
    if (!change || !user) return json(404, { detail: "This account no longer exists." });
    const body = this.body(request, change[2] === "role" ? ["password", "code", "role"] : ["password", "code"]);
    const refused = this.owner(body);
    if (refused) return refused;
    if (user.role === "admin") return json(409, { detail: "Admin accounts are changed on the command line only." });
    if (change[2] === "role") user.role = (body as Record<string, unknown>).role as AdminUser["role"];
    else user.two_factor_enabled = false;
    return json(200, user);
  }

  /** The password again and, with the app on, a code (docs/api.md, "Confirming the owner"). */
  private owner(body: Record<string, unknown> | Reply): Reply | null {
    if ("status" in body) return body as Reply;
    const { password, code } = body as Record<string, unknown>;
    if (this.user.two_factor_enabled && !code) return json(401, { detail: "Enter a code from your authenticator app." });
    if (this.user.has_password && password !== PASSWORD) return json(401, { detail: "Password is incorrect." });
    if (this.user.two_factor_enabled && !this.codeMatches(code, true)) return json(401, { detail: WRONG_CODE });
    return null;
  }

  private startSession(): Reply {
    this.signedIn = true;
    this.accessValid = true;
    this.challenge = false;
    this.refreshedSinceSignIn = false;
    return json(200, this.user);
  }

  private codeMatches(code: unknown, allowRecovery: boolean): boolean {
    const typed = String(code ?? "").replace(/[\s-]/g, "").toUpperCase();
    if (typed === APP_CODE) return true;
    if (!allowRecovery) return false;
    const index = this.codes.findIndex((stored) => stored.replace(/-/g, "") === typed);
    if (index < 0) return false;
    this.codes.splice(index, 1); // single use
    return true;
  }

  /** A made-up name that fits the ID of the row. */
  patientShown({ id, patient_id }: ScanListItem): PatientShown {
    if (this.damagedPatients.has(id)) return { name: null, patient_id: null, unreadable: true };
    const name = patient_id ? `Test Patient ${patient_id.replace("TEST-", "")}` : null;
    return { name, patient_id: patient_id ?? null, unreadable: false };
  }

  /** GET /scans with its filters and pages (docs/api.md). */
  private list(params: URLSearchParams): Reply {
    const status = params.get("status");
    const matches = this.history.filter(
      (scan) =>
        (!status || (status === "active" ? ["queued", "processing"].includes(scan.status) : scan.status === status)) &&
        (!params.get("result") || scan.result?.label === params.get("result")) &&
        (params.get("uncertain") !== "true" || scan.result?.uncertain === true),
    );
    const limit = Number(params.get("limit") ?? 25);
    const after = params.get("after");
    const older = after ? matches.filter((scan) => scan.created_at < after) : matches;
    const scans = older.slice(0, limit);
    const withIds = params.get("patient_ids") === "true"; // only the History page asks (D208)
    return json(200, {
      scans: scans.map((scan) => ({ ...scan, patient_id: withIds ? scan.patient_id : null })),
      total: matches.length,
      next: older.length > limit ? scans[scans.length - 1]!.created_at : null,
    });
  }

  /**
   * POST /scans/{id}/report/edits. The made-up tumor is a glioma on the left: a sentence with
   * "right" contradicts the outline, one with "meningioma" names another type.
   */
  private edit({ section, index, text, version, confirm }: SentenceEdit): Reply {
    const { document, review } = this.report ?? {};
    if (!document || !review) return json(409, { detail: "The report is not finished." });
    if (version !== review.version) return json(409, { detail: REPORT_CHANGED });
    const lines = document[section];
    const at = lines.findIndex(({ place }) => place?.index === index);
    const old = lines[at];
    const wrong = text !== null && /\bright\b/.test(text);
    const reason = "The outline is mostly in the left hemisphere (97%).";
    const warnings = [
      ...(wrong ? [`This sentence does not match the measured tumor: ${reason}`] : []),
      ...(text && /meningioma/.test(text) ? ["This sentence names meningioma, but the result is glioma."] : []),
    ];
    if (warnings.length > 0 && !confirm) return json(200, { saved: false, warnings });

    if (text === null) {
      lines.splice(at, 1);
      review.removed.push({ section, index, text: old!.text });
    } else {
      const check = wrong
        ? { status: "contradicted" as const, label: "Location contradicted", reason, claims: [] }
        : { status: "verified" as const, label: "Location verified", reason: null, claims: [] };
      const place = { section, index };
      const putBack = review.removed.some((one) => one.section === section && one.index === index);
      review.removed = review.removed.filter((one) => one.section !== section || one.index !== index);
      if (old) lines[at] = { text, check, place, edited: true };
      else lines.splice(index, 0, { text, check, place, edited: !putBack });
    }
    const all = [...document.findings, ...document.impression];
    const contradicted = all.filter(({ check }) => check?.status === "contradicted").length;
    this.report!.contradicted = contradicted
      ? `${contradicted} sentence${contradicted === 1 ? "" : "s"} in this report ${contradicted === 1 ? "is" : "are"} contradicted by the tumor outline`
      : null;
    const history = this.trail.final.history;
    history.push({
      number: history.length + 1,
      at: "15 December 2026, 10:15 (UTC)",
      by: this.user.email,
      section,
      old: old?.text ?? null,
      new: text,
      status_before: old?.check?.status === "contradicted" ? "Contradicted" : "Verified",
      status_after: text === null ? "Removed" : wrong ? "Contradicted" : "Verified",
      warnings,
    });
    review.version = `${history.length}.0`;
    review.changed += 1;
    review.approved = false; // an edit ends an approval (D213)
    review.status = this.trail.final.status = NOT_REVIEWED;
    this.report!.draft_banner = DRAFT_BANNER;
    document.limitations = ["This is an AI-generated draft for decision support."];
    return json(200, { saved: true, warnings });
  }

  /** As backend/app/reports/type_words.py, for the one type the tests write (D247). */
  private approvalWarnings(): string[] {
    const { findings, impression } = this.report!.document!;
    const wrong = [...findings, ...impression].some(({ text, edited }) => edited && /meningioma/.test(text));
    return wrong ? ["Your edit names meningioma; the analysis found glioma (61%, uncertain)."] : [];
  }

  private async answer(call: string, request: Request): Promise<Reply> {
    if (call === "GET /auth/csrf") return json(200, { csrf_token: CSRF });
    if (call === "GET /health") return json(200, { status: "ok" });
    if (request.method() !== "GET" && request.headers()["x-csrf-token"] !== CSRF) {
      return json(403, { detail: CSRF_FAILED });
    }

    const deletes = /^DELETE \/scans\/([0-9a-f-]{36})$/.exec(call);
    if (deletes) {
      const refused = this.session();
      if (refused) return refused;
      const known = this.history.length;
      this.history = this.history.filter((scan) => scan.id !== deletes[1]);
      const found = this.history.length < known || deletes[1] === this.scan.id;
      return found ? { status: 204 } : json(404, { detail: "Scan not found." });
    }

    if (call.includes(" /auth/admin/")) return this.session() ?? this.admin(call, request);

    if (call === "POST /scans/studies/examination") {
      const refused = this.session();
      if (refused) return refused;
      return json(202, { scan_id: SCAN_ID, status: "queued" });
    }
    if (new RegExp(`^GET /scans/${SCAN_ID}/series/[0-9]+/preview$`).test(call)) {
      return (
        this.session() ??
        (this.seriesPreview
          ? { status: 200, file: this.seriesPreview }
          : json(404, { detail: "There is no picture for this series." }))
      );
    }

    // A 3D study (D177): the T1C starts it, the T2 completes it.
    if (call === "POST /scans/studies" || /^PUT \/scans\/[0-9a-f-]{36}\/sequences\/t2$/.test(call)) {
      const refused = this.session();
      if (refused) return refused;
      await this.holdUploads;
      if (this.refuseUpload) return json(this.refuseUpload.status, { detail: this.refuseUpload.detail });
      const first = call.startsWith("POST");
      if (!first && !call.includes(SCAN_ID)) return json(404, { detail: "3D study not found." });
      return json(202, { scan_id: SCAN_ID, status: first ? "awaiting_files" : "queued" });
    }

    switch (call) {
      case "GET /scans":
        return this.session() ?? this.list(new URL(request.url()).searchParams);

      case "GET /scans/summary":
        return (
          this.session() ??
          json(200, {
            analysed_since: this.history.filter((scan) => scan.status === "done").length,
            active: this.history.filter((scan) => ["awaiting_files", "choosing_series", "queued", "processing"].includes(scan.status))
              .length,
            uncertain: this.history.filter((scan) => scan.result?.uncertain).length,
            to_review: this.history.filter((scan) => scan.report === "done").length - this.approvedReports,
            approved: this.approvedReports,
          })
        );

      case "GET /scans/dashboard":
        return (
          this.session() ??
          json(200, {
            recent: this.history
              .slice(0, 5)
              .map((scan) => ({ scan: { ...scan, patient_id: null }, patient: this.patientShown(scan) })),
            latest_3d: this.latest3d,
          })
        );

      case "GET /auth/me":
        return this.session() ?? json(200, this.user);

      case "PUT /auth/me/name": {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, ["full_name"]);
        if ("status" in body) return body as Reply;
        const full_name = String(body.full_name ?? "").replace(/\s+/g, " ").trim() || null;
        this.user = { ...this.user, full_name };
        return json(200, this.user);
      }

      case "POST /auth/me/dismiss-two-factor-tip": {
        const refused = this.session();
        if (refused) return refused;
        this.user = { ...this.user, suggest_two_factor: false };
        return json(200, this.user);
      }

      case "GET /auth/me/photo":
        return this.session() ?? (this.photo ? { status: 200, file: this.photo } : json(404, { detail: "There is no profile photo." }));

      case "PUT /auth/me/photo":
      case "DELETE /auth/me/photo": {
        const refused = this.session();
        if (refused) return refused;
        this.photo = request.method() === "PUT" ? request.postDataBuffer() : null;
        this.photoChanges += 1;
        this.user = { ...this.user, photo_changed_at: this.photo ? `2026-12-15T10:00:0${this.photoChanges}Z` : null };
        return json(200, this.user);
      }

      case "POST /auth/me/export":
        return this.session() ?? this.owner(this.body(request, ["password", "code"])) ?? { status: 200, file: this.dataZip };

      case "POST /auth/me/delete": {
        const refused = this.session();
        if (refused) return refused;
        if (this.user.role === "admin") {
          return json(403, { detail: "An admin account cannot be deleted. Ask the system owner to change its role first." });
        }
        const body = this.body(request, ["password", "code", "confirm"]);
        if (!("status" in body) && body.confirm !== true) {
          return json(422, { detail: [{ loc: ["body", "confirm"], msg: "Input should be true" }] });
        }
        const notOwner = this.owner(body);
        if (notOwner) return notOwner;
        this.signedIn = false;
        this.deleted = true;
        return { status: 204 };
      }

      case "GET /evaluations":
        if (this.user.role === "clinician") {
          return this.session() ?? json(403, { detail: "You do not have permission to do this." });
        }
        return this.session() ?? json(200, this.evaluations);

      case `GET /scans/${SCAN_ID}`: {
        const running = this.scan.status === "queued" || this.scan.status === "processing";
        const nothingYet: object = { input_type: null, facts: null, uncertain: null, analyzer: null, finished_at: null };
        const scan = { ...this.scan, report: this.report?.status ?? null };
        return this.session() ?? json(200, running ? { ...scan, ...nothingYet } : { ...scan, progress: null, step: null });
      }

      case `GET /scans/${SCAN_ID}/series`: {
        const none = { detail: "This study is not waiting for a choice of series." };
        return this.session() ?? (this.series ? json(200, this.series) : json(409, none));
      }

      case `POST /scans/${SCAN_ID}/series`: {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, ["t1c", "t2"]);
        if ("status" in body) return body as Reply;
        // Series 5 is sagittal: another grid than the others.
        if ((body.t1c === 5) !== (body.t2 === 5)) {
          return json(409, {
            detail: "These two series are on different grids. Choose a T1C and T2 from the same examination.",
          });
        }
        this.seriesChosen = body;
        this.series = null;
        this.scan.status = "done";
        return json(202, { scan_id: SCAN_ID, status: "queued" });
      }

      case `GET /scans/${SCAN_ID}/image`:
      case `GET /scans/${SCAN_ID}/mask`: {
        const file = call.endsWith("/image") ? this.scanImage : this.scanMask;
        return this.session() ?? (file ? { status: 200, file } : json(404, { detail: "There is no image for this scan." }));
      }

      case `GET /scans/${SCAN_ID}/image/t2`:
        return (
          this.session() ??
          (this.scanT2 ? { status: 200, file: this.scanT2 } : json(404, { detail: "There is no T2 image for this scan." }))
        );

      case `GET /scans/${SCAN_ID}/mesh`:
        return (
          this.session() ??
          (this.scanMesh ? { status: 200, file: this.scanMesh } : json(404, { detail: "There is no 3D model for this scan." }))
        );

      case `GET /scans/${SCAN_ID}/report`: {
        const refused = this.session();
        if (refused) return refused;
        if (!this.report) return json(404, { detail: "There is no report for this scan." });
        const answer = json(200, withPatient(this.report, this.patient));
        // The worker gets one step further between two questions.
        if (this.report.status === "queued") this.report = { ...this.report, status: "processing", step: "writing" };
        else if (this.report.status === "processing") this.report = this.reportToCome;
        return answer;
      }

      case `GET /scans/${SCAN_ID}/patient-details`: {
        const none = Object.fromEntries(PATIENT_FIELDS.map((field) => [field, null]));
        return this.session() ?? json(200, this.patient ?? none);
      }

      case `PUT /scans/${SCAN_ID}/patient-details`: {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, PATIENT_FIELDS);
        if ("status" in body) return body as Reply;
        if (this.refusePatient) return json(this.refusePatient.status, { detail: this.refusePatient.detail });
        const details = body as unknown as PatientDetails;
        this.patient = Object.values(details).some((value) => value !== null) ? details : null;
        if (this.report?.review?.approved) {
          this.report.review.approved = false; // printed on the approved report, so it ends the approval (D213)
          this.report.review.status = NOT_REVIEWED;
          this.report.draft_banner = DRAFT_BANNER;
        }
        return json(200, details);
      }

      case `POST /scans/${SCAN_ID}/report`: {
        const refused = this.session();
        if (refused) return refused;
        // Asking again never makes a second report; only a failed one starts again (docs/api.md).
        if (!this.report || this.report.status === "failed") {
          this.report = reportOf({ status: "queued", report: null, checks: null });
        }
        return json(202, { status: this.report.status });
      }

      case "GET /scans/atlas-regions":
        return this.session() ?? (this.regions ? { status: 200, file: this.regions } : json(404, { detail: "Not found." }));

      case `GET /scans/${SCAN_ID}/report/trail`:
        return this.session() ?? json(200, this.trail);

      case `POST /scans/${SCAN_ID}/report/edits`: {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, ["section", "index", "text", "version", "confirm"]);
        return "status" in body ? (body as Reply) : this.edit(body as unknown as SentenceEdit);
      }

      case `POST /scans/${SCAN_ID}/report/approval`: {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, ["name", "version", "confirm"]);
        if ("status" in body) return body as Reply;
        const review = this.report?.review;
        if (!review || body.version !== review.version) return json(409, { detail: REPORT_CHANGED });
        if (!this.patient?.name || !this.patient.patient_id) return json(409, { detail: NO_PATIENT });
        const warnings = this.approvalWarnings();
        const asked = this.trail.final.approval_warnings;
        if (warnings.length > 0) {
          if (asked.at(-1)?.choice !== "No answer") {
            asked.push({ at: "15 December 2026, 10:19 (UTC)", by: this.user.email, warnings, choice: "No answer" });
          }
          if (!body.confirm) return json(200, { approved: false, warnings });
          asked.at(-1)!.choice = "Approved anyway";
        }
        review.approved = true;
        review.suggested_name = String(body.name);
        review.status = `Reviewed and approved by ${review.suggested_name} on 15 December 2026, 10:20 (UTC)`;
        this.trail.final.status = review.status;
        this.report!.draft_banner = null;
        this.report!.document!.limitations = [LIMITATION_APPROVED];
        return json(200, { approved: true, warnings: [] });
      }

      case `POST /scans/${SCAN_ID}/report/approval/went-back`: {
        const refused = this.session();
        if (refused) return refused;
        const last = this.trail.final.approval_warnings.at(-1);
        if (last?.choice === "No answer") last.choice = "Went back";
        return { status: 204 };
      }

      case `GET /scans/${SCAN_ID}/report/pdf`: {
        const refused = this.session();
        if (refused) return refused;
        if (this.report?.status !== "done") return json(409, { detail: "The report is not finished." });
        // The real PDF carries the approval line; the text is tested in backend/tests/test_report_review_api.py.
        const approved = this.report.review?.approved ? Buffer.from(`\n% ${this.report.review.status}`) : Buffer.alloc(0);
        return { status: 200, file: Buffer.concat([this.reportPdf, approved]) };
      }

      case "POST /scans": {
        const refused = this.session();
        if (refused) return refused;
        if (request.headers()["content-type"] !== "application/octet-stream") {
          return json(415, { detail: "Send the file itself as the request body (application/octet-stream)." });
        }
        await this.holdUploads;
        if (this.refuseUpload) return json(this.refuseUpload.status, { detail: this.refuseUpload.detail });
        return json(202, { scan_id: SCAN_ID, status: "queued" });
      }

      case "POST /auth/refresh": {
        await new Promise((resolve) => setTimeout(resolve, this.refreshDelay));
        if (!this.signedIn) return json(401, { detail: "Your session has ended. Sign in again." });
        if (this.accessValid && this.refreshedSinceSignIn) {
          this.signedIn = false; // the same refresh token twice: the whole session ends (D27)
          return json(401, { detail: "Your session has ended. Sign in again." });
        }
        this.accessValid = true;
        this.refreshedSinceSignIn = true;
        return { status: 204 };
      }

      case "POST /auth/login": {
        const body = this.body(request, ["email", "password"]);
        if ("status" in body) return body as Reply;
        if (this.deleted || body.email !== this.user.email || body.password !== PASSWORD) {
          return json(401, { detail: "Email or password is incorrect." });
        }
        if (this.user.two_factor_enabled) {
          this.challenge = true;
          return json(202, { code_required: true, detail: "Enter the 6-digit code." });
        }
        return this.startSession();
      }

      case "POST /auth/login/2fa": {
        const body = this.body(request, ["code", "remember_device"]);
        if ("status" in body) return body as Reply;
        if (!this.challenge) {
          return json(401, { detail: "The sign-in has expired. Sign in again with your email and password." });
        }
        if (!this.codeMatches(body.code, true)) return json(401, { detail: WRONG_CODE });
        if (body.remember_device === true) this.rememberedDevices += 1;
        return this.startSession();
      }

      case "GET /auth/2fa/devices":
        return this.session() ?? json(200, { count: this.rememberedDevices });

      case "DELETE /auth/2fa/devices":
        this.rememberedDevices = 0;
        return this.session() ?? { status: 204 };

      case "POST /auth/activity":
        return this.session() ?? { status: 204 };

      case "POST /auth/logout":
        this.signedIn = false;
        return { status: 204 };

      case "POST /auth/logout-all": {
        const refused = this.session();
        if (refused) return refused;
        this.signedIn = false;
        return { status: 204 };
      }

      case "POST /auth/2fa/setup": {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, ["password"]);
        if ("status" in body) return body as Reply;
        if (this.user.has_password && body.password !== PASSWORD) {
          return json(401, { detail: "Password is incorrect." });
        }
        if (this.user.two_factor_enabled) return json(409, { detail: "Two-factor authentication is already on." });
        this.setupStarted = true;
        const label = encodeURIComponent(`NeuroScanAI:${this.user.email}`);
        return json(200, {
          otpauth_uri: `otpauth://totp/${label}?secret=${SECRET}&issuer=NeuroScanAI`,
          secret: SECRET,
        });
      }

      case "POST /auth/2fa/confirm": {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, ["code"]);
        if ("status" in body) return body as Reply;
        if (!this.setupStarted) return json(409, { detail: "Start the setup first, then enter a code from the app." });
        if (!this.codeMatches(body.code, false)) return json(401, { detail: WRONG_CODE });
        this.setupStarted = false;
        this.user = { ...this.user, two_factor_enabled: true };
        this.codes = recoveryCodes(++this.codeRound);
        return json(200, { recovery_codes: [...this.codes], detail: SAVE_CODES });
      }

      case "POST /auth/2fa/disable":
      case "POST /auth/2fa/recovery-codes": {
        const refused = this.session();
        if (refused) return refused;
        const body = this.body(request, ["password", "code"]);
        if ("status" in body) return body as Reply;
        if (!this.user.two_factor_enabled) return json(409, { detail: "Two-factor authentication is not on." });
        if (this.user.has_password && body.password !== PASSWORD) {
          return json(401, { detail: "Password is incorrect." });
        }
        if (!this.codeMatches(body.code, true)) return json(401, { detail: WRONG_CODE });
        if (call === "POST /auth/2fa/disable") {
          this.user = { ...this.user, two_factor_enabled: false };
          this.codes = [];
          return json(200, { message: "Two-factor authentication is off." });
        }
        this.codes = recoveryCodes(++this.codeRound);
        return json(200, { recovery_codes: [...this.codes], detail: SAVE_CODES });
      }

      case "GET /auth/google/start":
        // Stands in for the trip to Google and back through the callback (docs/api.md).
        return { status: 303, headers: { location: this.googleLandsOn } };

      case "GET /auth/google/pending":
        return this.googlePending ? json(200, this.googlePending) : json(401, { detail: START_AGAIN });

      case "POST /auth/google/link": {
        const body = this.body(request, ["password"]);
        if ("status" in body) return body as Reply;
        if (this.googlePending?.kind !== "link") return json(401, { detail: START_AGAIN });
        if (body.password !== PASSWORD) return json(401, { detail: "Password is incorrect." });
        this.googlePending = null;
        if (this.user.two_factor_enabled) {
          this.challenge = true;
          return json(202, { code_required: true, detail: "Enter the 6-digit code." });
        }
        return this.startSession();
      }

      case "POST /auth/google/sign-up": {
        const body = this.body(request, ["role", "consent"]);
        if ("status" in body) return body as Reply;
        if (this.googlePending?.kind !== "sign_up") return json(401, { detail: START_AGAIN });
        if (body.consent !== true || !["clinician", "researcher"].includes(String(body.role))) {
          return json(422, { detail: [{ loc: ["body", "role"], msg: "Input should be 'clinician' or 'researcher'" }] });
        }
        this.user = {
          ...this.user,
          email: this.googlePending.email,
          role: body.role as FakeUser["role"],
          has_password: false,
          two_factor_enabled: false,
        };
        this.googlePending = null;
        return this.startSession();
      }

      default:
        return json(404, { detail: "Not found." });
    }
  }
}
