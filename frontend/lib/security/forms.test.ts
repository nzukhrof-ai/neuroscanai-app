import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, it } from "vitest";

// A form without a method sends its fields in the address. If Enter is pressed before the page's script has
// loaded, a password would end up in the browser's history (found by OWASP ZAP, D254).
it("every form says method=\"post\"", () => {
  const forms = ["app", "components"].flatMap((folder) =>
    readdirSync(folder, { recursive: true, encoding: "utf-8" })
      .filter((name) => name.endsWith(".tsx") && !name.endsWith(".test.tsx"))
      .flatMap((name) => readFileSync(join(folder, name), "utf-8").match(/<form\b[^>]*/g) ?? []),
  );
  expect(forms.length).toBeGreaterThan(10);
  expect(forms.filter((form) => !form.includes('method="post"'))).toEqual([]);
});
