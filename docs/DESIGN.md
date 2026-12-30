# NeuroScanAI design rules

Goal: look like real clinical / enterprise software made by a product team, not like a generated demo.
Reference feel: hospital imaging viewers (PACS), Linear, Stripe Dashboard, GitHub settings pages. Calm, dense, precise.

## Never do this
- Emojis anywhere (UI, copy, toasts, empty states, commit messages, docs).
- Italic text for emphasis.
- Gradients, glows, glassmorphism, neon, purple-to-blue "AI" colours, sparkle icons.
- Double borders, borders plus heavy shadow, cards inside cards, a shadow on every box.
- Other corners than those under "Shape and depth" (D230).
- Centred marketing hero sections with gradient text inside the app.
- An icon next to every heading. Decorative illustrations.
- The dashboard has three agreed exceptions (D231; the brain card also beside a running analysis, D233, and beside the pages before sign-in, D235): the brain illustration, soft gradients on its dark blue cards and the confidence bar, and larger type.
- Exclamation marks, hype words ("powerful", "seamless", "revolutionary", "magic").
- Title Case On Every Label.

## Do this
Typography
- Font: Inter (or IBM Plex Sans). Numbers use tabular figures.
- Sizes: 12, 13, 14 (body), 16, 20, 24. Weights 400 and 500, 600 only for page titles.
  On the dashboard also 17 (card titles), 22 (result, name), 38 (counts) and 46 (greeting, 36 on a phone), with weight 600 (D231).
  New analysis and the pages after it, up to the result: page title 34 (24 on a phone), card titles 17, main buttons 44px high (D233).
  The result, the report and the Report trail have the same; the tumor type on the result page is 28 (D234).
  History and Settings have the same too. Before sign-in: card title 28, slogan 21, fields 46px high (D235).
- Sentence case for all labels and buttons ("Analyse scan", not "Analyse Scan").

Colour
- Every colour is a token in `frontend/app/globals.css`, for light and dark (D228). Exceptions: the tumor outline and the Google button, whose colours are fixed.
- Light: white surfaces on a pale blue page (#ECF1FA), dark blue text (#13203F). Dark: near-black page (#0C0D0F), grey surfaces (#17181B), no blue tint (D230).
- Top menu: the bar has the page's colour, only the menu group has its own. Light: white with a border, the active item #2456BE with white text. Dark: #17181B, the active item #F3F4F5 with #111214 text.
- One accent colour for each mode: blue (#2456BE) in light, orange (#F26B3A, links #FF9A70) in dark. Only for the main action, links, focus and selected controls.
  Also for the current step, the spinner and the upload's progress bar of a new analysis (D233); a finished step is green with a tick. Never for a status or a result:
  the confidence bar is blue in both modes, also for "No tumor found"; an uncertain one has the uncertain colour (D234). The live steps and the number of step 5 on the Report trail have the accent. The text on orange is dark (#190B05): white has too little contrast.
- One primary (filled) button on each page: the next thing to do. All others are outlined. A dialog may have its own.
  Exception: Settings has two, "Turn on" and "Download my data", because its cards are separate tasks (D235).
- Status colours only for meaning, always with a text label (never colour alone):
  verified = green, uncertain = amber, contradicted / error = red, cannot verify = grey. No location claim = a plain dash, no colour.
- The dates in History are links in the text colour with a quiet underline, not in the accent (D230).
- Tumor type in tables is a small tag: glioma red, meningioma blue, pituitary purple (grey in dark), no tumor green. "Checks disagree" and "Type not determined" are
  amber, never the colour of a tumor type. Status in tables is coloured text. The word always says it too.
- Tumor outline, in the slices and in the 3D view: tumor core cyan (#22D3EE), edema yellow (#FACC15). Used for nothing else.
- Dark mode supported. The picture in the viewer is always on black (#0B0D10) like real radiology software. The frame round it is dark blue (#13234A) on a light page, with a blue accent
  and the light mode's corners, and #17181B in dark (D234). A group of choices (tabs, planes, sequences) is one rounded track with the chosen one filled.

Shape and depth
- Borders: 1px (#D3DDF0 light, #2A2D32 dark). Corners follow the mode (tokens `--shape-*`): light 12px cards and menu, 8px buttons and fields, 6px tags;
  dark 20px cards, pill buttons, tags and menu, 12px fields. Small controls 4px in both. The Google button keeps Google's own corners.
- Cards have that border and no shadow.
- Shadows only on floating things: menus, popovers, dialogs, toasts.
- Exception to both (D235): the one large card before sign-in has 24px corners and a soft shadow, the picture inside it 16px corners, in both modes.
- Tables: no outer box border, single 1px row dividers, left-aligned text, right-aligned numbers,
  compact rows (40px; 63px in History, D235), sticky header on light grey.

Layout
- App shell: a sticky top bar with the product name on the left, the centred menu (Dashboard, New analysis, History, Report trail for clinicians, Settings; then Admin for admins;
  Research for researchers and admins) and the account menu with the full name (or the email, if there is none) and role on the right. The open menu always has the email. The menu is always one line; below 1024px a button opens it as a panel.
- Under the bar, scrolling with the page: the page title on the left, the page's main action on the right. Only nested pages have a breadcrumb, as a
  small line above the title; on phone width it shows only the current page name.
- A sticky bar never covers a heading or field that a jump or the Tab key brings into view. What gets the focus also comes out completely when a part of it was in view already (D237). Tables fit at 1264px without a scroll bar.
- 8px spacing grid. Max content width for forms ~640px. Data pages use full width.
- Icons: lucide, 16px, only where they help (navigation, actions). Same stroke width everywhere.

Key screens
- Dashboard (D231): titled "Good morning", "Good afternoon" or "Good evening", without a name, with History and New analysis under it. Beside it three counts, which lead to the
  filtered History; the marks under a count repeat its number. Two columns from 1200px, one below.
  - Above everything, for clinicians and researchers without two-factor or Google: one line "Turn on two-factor (recommended)" with a close button. Closed once, it never returns (D250).
  - Latest 3D scan: a turning brain with a Pause button and always "Illustration, not this patient's scan". Buttons with icons load the patient's own axial and sagittal slice.
    The High/Low bar is titled "Model confidence". Below: result, confidence, volume, "Open result". Uncertain and "Checks disagree" have the same words as everywhere.
  - Recent analyses: patient name with the ID under it, scan, result, confidence, report, one "Open" button. Light has a dark blue title bar (#13234A). On a phone the table scrolls in its box.
  - The user: the own photo or a grey figure, a button that opens the choice of a photo (D248), full name, role, analyses this month, and for clinicians the reports to review and approved.
  - Account: three boxes with icons: email, role, two-factor authentication (D243).
- New analysis (D228): one page with a step bar: Scan type, Upload, Patient details, Analyse. A chosen file is shown with its name, size and "Change file".
  A bar pinned to the bottom of the page shows the chosen file and "Analyse scan". Nothing is uploaded before that button is pressed.
  Two cards side by side from 1024px (D233): scan type with upload, and patient details. The bar is rounded, dark blue in light; during the upload it has the progress, the
  amount and "Cancel upload" in one row. Messages stand above that row, inside the bar.
- A running analysis (D229): live steps on the same page (MRI check, Outline, Tumor type, Report, Claim check), then the result by itself. "View result now" goes on
  without waiting for the report. The turning brain on the left, the running card and the steps on the right, both ending level (D233); on a narrow screen the brain comes last.
  The brain is decoration: the page is complete without its picture. The patient's name is not shown here.
- Scan not accepted, Analysis failed (D233): one card with an icon, the reason, "New analysis" and "Delete scan". A scan refused as "no brain MRI" (2D or 3D, D249) or as skull-stripped stays visible beside it.
- Before sign-in (D235): one card in the middle, 915px wide. In it on the left the brain illustration (52%, a small gap to the card's edge) with the slogan on two lines, on the right the
  form without a box of its own. Under the card the disclaimer and the Privacy notice link. Below 1000px only the form, in the same card.
  At the top the product name, and on the right a small theme choice (System, Light, Dark), the same choice as in Settings and the account menu; the privacy notice has it too.
  The brain turns on Sign in and Create account, with its Pause button; the other pages have a still picture. The form and the still picture come first, the turning
  file is loaded after the page, and a phone loads no picture. For the keyboard the form comes before the picture. The product name is a text logo, the
  Google button keeps Google's own look. The privacy notice stays one text column, and so is the page About NeuroScanAI (D256).
- History (D235): the filters, then one card "Your analyses" with "Showing 9 of 9" at its top right. Patient ID only.
- Every signed-in page, after 28 minutes without activity (D251): a dialog "You'll be signed out in 2 minutes" with one button, "Stay signed in". After signing out, the sign-in page says why.
- Code step of signing in (D252): an unticked checkbox "Remember this device for 30 days". Settings, in the two-factor card: how many devices are remembered and "Forget all devices"; not shown when there are none.
- Settings (D235): all sections on one page. Left: Your profile (photo and name, D248), Two-factor authentication, Password (D243), Sessions, Theme. Right: Download your data, Delete your account. Both columns end level; one
  column below 1024px. The older addresses (/settings/profile, /settings/security, /settings/data) open it with the keyboard focus on their card. Theme is the same choice as in the account menu.
- The viewer's height follows the window (D236): the picture takes what the controls leave, so the picture, the slice slider and the window and level sliders fit without
  scrolling at 1366 x 768 and larger. Below 820px of height its buttons are 36px and the page title is 24. On a phone the picture is 320px high.
- Results (D234): viewer on the left (dark, slice slider, mask overlay toggle and opacity, window/level),
  facts panel on the right (type, confidence as a row of small bars with its number, then "Measured from the outline": hemisphere, regions, volume), the notices, and a
  "Next step" card with "Open report" or "Write report" (primary). The right side may end lower than the viewer (D236). On a phone they stand one below the other.
  Beside the title: "Report trail" (clinicians only), "New analysis" and "Delete scan".
- 3D view (D217): a second tab beside the slices, only for 3D results with a tumor. The core is solid cyan, the edema clear yellow round it, both as in the
  legend. The brain (or head) is there from the start and can be switched off (D236): smooth, softly lit, see-through in the middle and brighter at its rim. It fills the
  window; the letters stand beside it, never on it. Opens from the feet like the axial slices, with the letters R L A P S I. The legend gives the measured volumes. It never turns by itself.
- Report: looks like a real radiology report document (D205): header with the patient, then Examination, Technique,
  Clinical indication, Findings, Impression, Limitations, Disclaimer. No comparison, background or sources.
  The patient rows are always there; a missing value reads "Not provided" in grey (D224).
  Each sentence has a small status label in words that fit the claim (D201): Location verified,
  Matches the measured volume, Location contradicted, Cannot verify, or a plain dash for no claim.
  Uncertainty is shown, not hidden (D202): contradicted (red) and cannot-verify (grey) sentences are
  highlighted, with a short plain reason under them, never only on hover. A report without any mark has no status column and no card about marks (D236).
  A 2D result has one line in place of side, region and volume; without a tumor it has neither (D245).
  A 2D report has one note at the end of its findings instead of sentences about side, region and volume, and the text of its PDF fits on one page; with the picture (D259) it has two. The report does not say which sentences were edited; the Report trail does. Verified sentences stay plain
  with a small green mark. Disclaimer at the bottom, always visible.
  The PDF has one picture after the impression (D259): the scan with the outline, half a page wide, with the disclaimer in its caption.
  Beside it (D234): "Key image", the slice where the outline is largest with its lines and the measured values, never a coloured region; and "What the marks mean", with the
  API's own sentences. The key image loads after the report, and nothing waits for it. On a phone the report comes first.
- Until it is approved, a red line stands above the report, and the PDF has it too, with "DRAFT — NOT APPROVED" across every page (D246).
- Under the title: "AI draft, not yet reviewed" or "Reviewed and approved by <name> on <date>" (D213), the same on the PDF. Without the patient's name and ID,
  "Approve report" says what is missing and offers "Edit patient details" (D224).
- Report trail (D211): a second tab beside the report, for clinicians only. Six steps that open and close: measured facts, reference passages, first
  draft, safety filter, location and size check, final report. Six cards with a number (D234); with fixed sentences, steps 2 to 4 are one line that says why (D236); the slice of an opened sentence stands beside what was compared. Steps are named by what they do. No model or tool name ever appears on a clinical page.
- Report trail page (D218): the same trail as its own page in the menu, with a picker of the user's analyses. While an analysis runs it shows six live steps, each with
  a word for its state (Waiting, Running, Done, Skipped, Stopped). A step that was not needed says why.
- Research page (D219, D228): the last item of the menu, for researchers and admins only. The only page that names the models.
  Say what the system does; no lists of limitations. The evidence slice has the tumor in cyan and the named place in light blue.
- Review and edit (D212): doubtful sentences first, with their reason. A warning appears under the sentence, with "Save anyway". "Approve report" asks once more when an edit contradicts the analysis on the tumor: "Approve anyway" or "Go back" (D247).
- Patient details (D207): one form of seven optional fields, on the upload page and in "Edit patient details" on the
  report page. Filled-in values from a DICOM file are named and must be checked. History shows the patient ID only (D208), the Dashboard name and ID (D231).
- Uncertain results: amber banner "Uncertain — specialist review recommended".

Copy
- Plain clinical language. Short. No marketing tone.
- Choosing series (D227): one row per series with its middle slice (80 px), description, modality, images and date. A "T1C" and a "T2" button per row; the chosen
  one is filled with the accent. A series that cannot be used has no buttons and says why. Beside the list, or after it on a narrow screen, the card "Your choice": what is chosen, that the
  others are deleted, "Continue with these series" and "Delete scan" (D233).
- Errors say what happened and what to do ("File is larger than 500 MB. Upload a smaller series.").
- Empty states: one line of text and one action button, no illustration.

Accessibility
- WCAG 2.1 AA contrast in both modes (`frontend/lib/contrast.test.ts` computes it from the tokens), visible focus rings, full keyboard use, labels on every input, aria-live for job progress.
