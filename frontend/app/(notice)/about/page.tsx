import type { Metadata } from "next";
import Link from "next/link";

import { DISCLAIMER } from "@/lib/disclaimer";

export const metadata: Metadata = { title: "About" };

const STEPS = [
  "Checks that the upload is a brain MRI.",
  "Looks for a tumor and gives its likely type with a confidence.",
  "Outlines the tumor and measures it.",
  "Writes a draft report, and checks what it says about the location against the outline.",
];

// Open to everyone: the home page that Sign in with Google asks for (D256). "/" leads to sign-in.
export default function AboutPage() {
  return (
    <article className="mx-auto grid w-full max-w-160 gap-6 rounded-lg border border-border bg-surface p-8">
      <header>
        <h1 className="text-xl font-semibold text-text">NeuroScanAI</h1>
        <p className="mt-1 text-sm text-muted">Analysis of brain MRI scans, to support clinicians.</p>
      </header>

      <section className="grid gap-2">
        <h2 className="text-base font-medium text-text">What it does</h2>
        <p className="text-sm text-muted">
          A clinician uploads a brain MRI, as a 3D scan or a single image. NeuroScanAI then:
        </p>
        <ol className="grid list-decimal gap-1 pl-5 text-sm text-muted">
          {STEPS.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        <p className="text-sm font-medium text-text">{DISCLAIMER}</p>
      </section>

      <section className="grid gap-2">
        <h2 className="text-base font-medium text-text">Sign in with Google</h2>
        <p className="text-sm text-muted">
          You can use a Google account instead of a password. We take only your email address and your Google
          account number, to recognise you. Nothing else in your Google account is read.
        </p>
      </section>

      <section className="grid gap-2">
        <h2 className="text-base font-medium text-text">Who makes it</h2>
        <p className="text-sm text-muted">
          A final-year project in computer science at the University of Central Punjab, group S26CS005: Zukhrof
          Naveed, Sana Shahzad and Ayesha Tariq, supervised by Dr. Ghulam Mustafa.
        </p>
      </section>

      <footer className="flex gap-6 border-t border-border pt-4 text-13 font-medium text-accent-text">
        <Link href="/sign-in" className="hover:underline">
          Sign in
        </Link>
        <Link href="/privacy" className="hover:underline">
          Privacy notice
        </Link>
      </footer>
    </article>
  );
}
