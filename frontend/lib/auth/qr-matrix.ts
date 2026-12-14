// The QR code for the authenticator app is made here, in the page (D40): the otpauth:// link holds
// the 2FA secret, so it is never sent to another service to be drawn. qrcode-generator only
// computes which squares are dark; components/security/qr-code.tsx draws them as SVG.

import qrcode from "qrcode-generator";

/** Rows of modules, true = dark. Error correction M (15%), the size chosen by the library. */
export function qrMatrix(text: string): boolean[][] {
  // The library's byte mode keeps only the low 8 bits of each character, which is right for
  // ASCII only. otpauth:// links are percent-encoded ASCII; anything else is a bug upstream.
  if (!/^[\x20-\x7e]*$/.test(text)) throw new Error("QR text must be printable ASCII");
  const code = qrcode(0, "M");
  code.addData(text, "Byte");
  code.make();
  const size = code.getModuleCount();
  return Array.from({ length: size }, (_, row) =>
    Array.from({ length: size }, (_, col) => code.isDark(row, col)),
  );
}

/**
 * One SVG path for the dark modules, in module units, offset by the quiet zone. Neighbouring
 * dark modules on a row are joined into one rectangle, so the path stays short.
 */
export function qrPath(matrix: boolean[][], quiet: number): string {
  const parts: string[] = [];
  matrix.forEach((row, y) => {
    let x = 0;
    while (x < row.length) {
      if (!row[x]) {
        x += 1;
        continue;
      }
      const start = x;
      while (x < row.length && row[x]) x += 1;
      parts.push(`M${start + quiet} ${y + quiet}h${x - start}v1h-${x - start}z`);
    }
  });
  return parts.join("");
}

/** The secret in groups of four, easier to type into an app by hand. */
export function groupSecret(secret: string): string {
  return secret.replace(/\s+/g, "").replace(/(.{4})(?=.)/g, "$1 ");
}
