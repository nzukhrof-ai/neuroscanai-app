// The password strength meter (SECURITY.md section 1, D19). It mirrors the server's rule in
// backend/app/core/passwords.py: 12 to 128 characters, and a zxcvbn score of at least 3, scored on
// the first 72 characters with the same context words (product name, the email and its parts).
// The meter only advises; the server decides, and its message is shown if it refuses.
//
// zxcvbn is large (about 400 KB with its word lists), so it is loaded only when a password page
// asks for it, never with the rest of the app.

export const MIN_LENGTH = 12;
export const MAX_LENGTH = 128;
export const MIN_SCORE = 3;
const SCORED_LENGTH = 72;
const PRODUCT_WORDS = ["neuroscan", "neuroscanai"];

export type Strength = {
  /** 0 to 4 as zxcvbn gives it; null while too short to score. */
  score: number | null;
  acceptable: boolean;
  /** One short line for the user. */
  label: string;
};

export function contextWords(email: string | undefined): string[] {
  const words = [...PRODUCT_WORDS];
  const address = email?.trim().toLowerCase();
  if (address) {
    const local = address.split("@", 1)[0] ?? "";
    words.push(address, local);
    words.push(...local.replace(/[_-]/g, ".").split(".").filter((part) => part.length >= 3));
  }
  return words;
}

type Scorer = (password: string, userInputs: string[]) => { score: number };

let scorer: Promise<Scorer> | null = null;

/** Loads zxcvbn once, on first use. */
export function loadScorer(): Promise<Scorer> {
  scorer ??= import("zxcvbn").then((module) => module.default as Scorer);
  return scorer;
}

export function strengthOf(score: (password: string, inputs: string[]) => { score: number }) {
  return (password: string, email?: string): Strength => {
    const normalized = password.normalize("NFKC");
    if (normalized.length === 0) return { score: null, acceptable: false, label: "" };
    if (normalized.length < MIN_LENGTH) {
      const left = MIN_LENGTH - normalized.length;
      return {
        score: null,
        acceptable: false,
        label: `${left} more ${left === 1 ? "character" : "characters"} needed.`,
      };
    }
    if (normalized.length > MAX_LENGTH) {
      return { score: null, acceptable: false, label: `Use at most ${MAX_LENGTH} characters.` };
    }
    const value = score(normalized.slice(0, SCORED_LENGTH), contextWords(email)).score;
    if (value < MIN_SCORE) {
      return { score: value, acceptable: false, label: "Too easy to guess. Try a longer phrase." };
    }
    return { score: value, acceptable: true, label: value === 3 ? "Good password." : "Strong password." };
  };
}
