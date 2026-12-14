import { useMemo } from "react";

import { qrMatrix, qrPath } from "@/lib/auth/qr-matrix";

const QUIET_ZONE = 4; // modules of white around the code, as the QR standard asks

/**
 * A QR code drawn in the page as SVG. Always dark squares on white, also in dark mode: phone
 * scanners read inverted codes poorly. The label says what it is; the text itself is shown
 * next to it for people who cannot scan.
 */
export function QrCode({ value, label, size = 184 }: { value: string; label: string; size?: number }) {
  const { path, extent } = useMemo(() => {
    const matrix = qrMatrix(value);
    return { path: qrPath(matrix, QUIET_ZONE), extent: matrix.length + QUIET_ZONE * 2 };
  }, [value]);

  return (
    <svg
      role="img"
      aria-label={label}
      width={size}
      height={size}
      viewBox={`0 0 ${extent} ${extent}`}
      shapeRendering="crispEdges"
      className="rounded-sm border border-border"
    >
      <rect width={extent} height={extent} fill="#ffffff" />
      <path d={path} fill="#000000" />
    </svg>
  );
}
