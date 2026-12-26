# NeuroScanAI design rules

Goal: look like real clinical / enterprise software made by a product team, not like a generated demo.
Reference feel: hospital imaging viewers (PACS), Linear, Stripe Dashboard, GitHub settings pages. Calm, dense, precise.

## Never do this
- Emojis anywhere (UI, copy, toasts, empty states, commit messages, docs).
- Italic text for emphasis.
- Gradients, glows, glassmorphism, neon, purple-to-blue "AI" colours, sparkle icons.
- Double borders, borders plus heavy shadow, cards inside cards, a shadow on every box.
- Huge rounded corners and pill shapes everywhere.
- Centred marketing hero sections with gradient text inside the app.
- An icon next to every heading. Decorative illustrations.
- Exclamation marks, hype words ("powerful", "seamless", "revolutionary", "magic").
- Title Case On Every Label.

## Do this
Typography
- Font: Inter (or IBM Plex Sans). Numbers use tabular figures.
- Sizes: 12, 13, 14 (body), 16, 20, 24. Weights 400 and 500, 600 only for page titles.
- Sentence case for all labels and buttons ("Analyse scan", not "Analyse Scan").

Colour
- Every colour is a token in `frontend/app/globals.css`, for light and dark (D228). Exceptions: the tumor outline and the Google button, whose colours are fixed.
- Neutral grey scale (slate) for text, borders and backgrounds. White surfaces on a light grey page (#F3F5F9).
- Sidebar: navy (#0B1730) in both modes, links #A9B4C8, the active item #1E3A6E with white text.
- One accent colour: blue (#1D4ED8; #2563EB in dark mode), used for primary buttons, links and focus.
- One primary (filled) button on each page: the next thing to do. All others are outlined. A dialog may have its own.
- Status colours only for meaning, always with a text label (never colour alone):
  verified = green, uncertain = amber, contradicted / error = red, cannot verify = grey. No location claim = a plain dash, no colour.
- Tumor type in tables is a small tag: glioma red, meningioma blue, pituitary grey, no tumor green. "Checks disagree" and "Type not determined" are
  amber, never the colour of a tumor type. Status in tables is coloured text. The word always says it too.
- Tumor outline, in the slices and in the 3D view: tumor core cyan (#22D3EE), edema yellow (#FACC15). Used for nothing else.
- Dark mode supported. The image viewer is always dark (#0B0D10) like real radiology software.

Shape and depth
- Borders: 1px, light grey (#E5E9F0). Radius: 10px for cards, 6px for buttons and fields, 4px for small controls.
- Cards are white with that border and no shadow.
- Shadows only on floating things: menus, popovers, dialogs, toasts.
- Tables: no outer box border, single 1px row dividers, left-aligned text, right-aligned numbers,
  compact rows (40px), sticky header on light grey.

Layout
- App shell: left sidebar (Dashboard, New analysis, History, Report trail for clinicians, Settings; Admin for admins;
  Research at the bottom for researchers and admins). The sidebar runs the full height of the page.
- White top bar: the page title on the left, then the page's main action and the user menu on the right. Only nested pages have a breadcrumb, as a
  small line above the title; on phone width it shows only the current page name.
- 8px spacing grid. Max content width for forms ~640px. Data pages use full width.
- Icons: lucide, 16px, only where they help (navigation, actions). Same stroke width everywhere.

Key screens
- Dashboard (D228): titled "Good morning", "Good afternoon" or "Good evening", without a name. Three number cards with a 3px coloured top edge (blue, sky, amber for
  Uncertain). Below: recent analyses, each row with one "Open" button, and "View all in History". Beside them: Quick actions (New analysis, History) and Account.
- New analysis (D228): one page with a step bar: Scan type, Upload, Patient details, Analyse. A chosen file is shown with its name, size and "Change file".
  A bar pinned to the bottom of the page shows the chosen file and "Analyse scan". Nothing is uploaded before that button is pressed.
- A running analysis (D229): live steps on the same page (MRI check, Outline, Tumor type, Report, Claim check), then the result by itself. "View result now" goes on
  without waiting for the report.
- Sign in / register: simple centred form on a plain background, product name as text logo. Google button styled like Google's official guidelines.
- Results: viewer on the left (dark, slice slider, mask overlay toggle and opacity, window/level),
  facts panel on the right (type, confidence bar with number, then "Measured from the outline": hemisphere, regions, volume), and a "Next step" card.
  In the top bar: "Open report" (primary) and "Report trail" (clinicians only). "New analysis" and "Delete scan" are at the bottom.
- 3D view (D217): a second tab beside the slices, only for 3D results with a tumor. The core is solid, the edema see-through, the head or brain outline faint
  grey and off at first. Opens from the feet like the axial slices, with the letters R L A P S I. The legend gives the measured volumes. It never turns by itself.
- Report: looks like a real radiology report document (D205): header with the patient, then Examination, Technique,
  Clinical indication, Findings, Impression, Limitations, Disclaimer. No comparison, background or sources.
  The patient rows are always there; a missing value reads "Not provided" in grey (D224).
  Each sentence has a small status label in words that fit the claim (D201): Location verified,
  Matches the measured volume, Location contradicted, Cannot verify, or a plain dash for no claim.
  Uncertainty is shown, not hidden (D202): contradicted (red) and cannot-verify (grey) sentences are
  highlighted, with a short plain reason under them, never only on hover. Verified sentences stay plain
  with a small green mark. Disclaimer at the bottom, always visible.
- Under the title: "AI draft, not yet reviewed" or "Reviewed and approved by <name> on <date>" (D213), the same on the PDF. Without the patient's name and ID,
  "Approve report" says what is missing and offers "Edit patient details" (D224).
- Report trail (D211): a second tab beside the report, for clinicians only. Six steps that open and close: measured facts, reference passages, first
  draft, safety filter, location and size check, final report. Steps are named by what they do. No model or tool name ever appears on a clinical page.
- Report trail page (D218): the same trail as its own sidebar page, with a picker of the user's analyses. While an analysis runs it shows six live steps, each with
  a word for its state (Waiting, Running, Done, Skipped, Stopped). A step that was not needed says why.
- Research page (D219, D228): the last item of the sidebar, for researchers and admins only. The only page that names the models.
  Say what the system does; no lists of limitations. The evidence slice has the tumor in cyan and the named place in the light accent blue.
- Review and edit (D212): doubtful sentences first, with their reason. A warning appears under the sentence, with "Save anyway".
- Patient details (D207): one form of seven optional fields, on the upload page and in "Edit patient details" on the
  report page. Filled-in values from a DICOM file are named and must be checked. History shows the patient ID only, the Dashboard nothing (D208).
- Uncertain results: amber banner "Uncertain — specialist review recommended".

Copy
- Plain clinical language. Short. No marketing tone.
- Choosing series (D227): one row per series with its middle slice (80 px), description, modality, images and date. A "T1C" and a "T2" button per row; the chosen
  one is blue. A series that cannot be used has no buttons and says why. Below: what is chosen, then "Continue with these series". The page says that the others are deleted.
- Errors say what happened and what to do ("File is larger than 500 MB. Upload a smaller series.").
- Empty states: one line of text and one action button, no illustration.

Accessibility
- WCAG 2.1 AA contrast in both modes (`frontend/lib/contrast.test.ts` computes it from the tokens), visible focus rings, full keyboard use, labels on every input, aria-live for job progress.
