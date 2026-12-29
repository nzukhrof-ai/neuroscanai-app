import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

export const metadata: Metadata = { title: "Privacy notice" };

// SECURITY.md section 11: shown at sign-up, where the consent box links here. Every statement
// must match what the system does (docs/decisions.md); change this page when that changes.
const UPDATED = "30 December 2026";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid gap-2">
      <h2 className="text-base font-medium text-text">{title}</h2>
      <div className="grid gap-2 text-sm text-muted">{children}</div>
    </section>
  );
}

function List({ items }: { items: ReactNode[] }) {
  return (
    <ul className="grid list-disc gap-1 pl-5">
      {items.map((item, index) => (
        <li key={index}>{item}</li>
      ))}
    </ul>
  );
}

export default function PrivacyPage() {
  return (
    <article className="mx-auto grid w-full max-w-160 gap-6 rounded-lg border border-border bg-surface p-8">
      <header>
        <h1 className="text-xl font-semibold text-text">Privacy notice</h1>
        <p className="mt-1 text-13 text-subtle">Last updated {UPDATED}</p>
      </header>

      <Section title="About NeuroScanAI">
        <p>
          NeuroScanAI is a final-year project at the University of Central Punjab. It analyses brain
          MRI scans to support clinicians. It is not a medical device, and its results are not a
          diagnosis: a qualified specialist must review them.
        </p>
      </Section>

      <Section title="What we keep about you">
        <List
          items={[
            "Your email address and the role you chose (clinician or researcher).",
            "Your full name, only if you enter it in Settings. Only you see it.",
            "Your profile photo, only if you add one. It is stored encrypted, as a new picture without the place, camera and other details in the file. Only you see it.",
            "Your password, only as a one-way hash that cannot be turned back into the password.",
            "Two-factor settings: the authenticator secret, encrypted, and your recovery codes as one-way hashes.",
            "If you sign in with Google: your Google account number and the email address Google gives us.",
            "Your sessions, with the name of the browser they were started in.",
            "A security log of important events, described below.",
          ]}
        />
      </Section>

      <Section title="Scans and results">
        <p>
          Before a scan is analysed, patient details are removed from the file: names, identifiers, dates,
          the institution and other text fields, and the metadata of PNG and JPEG images. File names
          are never stored. Scans, outlines of findings and reports are stored encrypted, and only
          you can open your own.
        </p>
        <p>
          Some images have patient details printed into the picture itself, which cannot be removed
          automatically. You are warned when an image type often has them. Upload only scans you are
          allowed to use.
        </p>
      </Section>

      <Section title="Patient details you enter">
        <p>
          You can add who the patient is: name, patient ID, age, sex, referring doctor, clinical
          indication and exam date. All of it is optional. For a DICOM scan your browser can fill in
          the form from the file, for you to check; a date of birth is only used to work out the age
          and is never sent or stored.
        </p>
        <p>
          These details are stored encrypted, apart from the scan, and only you can see them. No
          part of the AI gets them: they are added to the report when you open or download it. The
          patient ID is also shown in your History, the name and the ID on your dashboard. You can change or empty them on the report page,
          and they are deleted with the scan.
        </p>
        <p>
          Changes you make to a report, and the name you enter when you approve one, are stored encrypted
          and deleted with the scan too. The original AI text is kept beside your changes.
        </p>
      </Section>

      <Section title="Security log">
        <p>
          Sign-ins, failed sign-ins, password and two-factor changes, uploads, analyses, report views,
          when patient details are added, viewed, changed or deleted (never what they say),
          when a report is edited or approved (never the text or the name), when your name or photo changes (never what they are), downloads, deletions and administrator actions are recorded with the time and, for
          sign-in events, the network (IP) address. The log helps find misuse. It cannot be changed,
          and it is kept after an account is deleted. It then names the account only by a random number that
          leads to nothing. It never holds passwords, codes, scan content
          or patient details.
        </p>
        <p>
          Administrators can read this log and see the list of accounts: email address, role, and
          whether the address is confirmed and two-factor authentication is on. They can change your
          role and reset two-factor authentication; you get an email when they do. They cannot open
          your scans, results, reports, patient details or profile photo.
        </p>
      </Section>

      <Section title="Where your data goes">
        <List
          items={[
            "Scans, results and reports are stored on the NeuroScanAI server only. The model that writes reports runs on that server too; no scan, result or report is sent to an outside AI service.",
            "At neuroscanai.space the server is rented from a hosting company and switched on only for demonstrations. After one it is deleted; the team keeps an encrypted backup so that accounts work the next time.",
            "At neuroscanai.space every page and upload passes through Cloudflare, which protects the connection. It is encrypted on the way to Cloudflare and from there to our server; Cloudflare handles it in between.",
            "At neuroscanai.space our emails are sent through Brevo, which gets your email address and the text of the email.",
            "There are no analytics, trackers or advertising.",
            "We send you emails only about your account: confirming your address, password resets and security notices.",
            "Google is involved only if you choose Sign in with Google.",
          ]}
        />
      </Section>

      <Section title="Cookies">
        <p>
          Only cookies the service needs: to keep you signed in, to protect forms against forged
          requests, to finish a Google or two-factor sign-in, and to remember your light or dark
          theme. None of them track you across other sites.
        </p>
      </Section>

      <Section title="Your choices">
        <p>
          In Settings, you can download a copy of your data, with your own sign-ins
          and password and two-factor changes from the security log, and delete your account with
          everything in it, permanently. In History you can delete a single scan with everything made
          from it. Your data is kept until you delete it; the security log is kept as described above.
        </p>
      </Section>

      <Section title="Contact">
        <p>The NeuroScanAI project team, group S26CS005, University of Central Punjab.</p>
      </Section>

      <footer className="border-t border-border pt-4 text-13">
        <Link href="/sign-up" className="font-medium text-accent-text hover:underline">
          Back to create an account
        </Link>
      </footer>
    </article>
  );
}
