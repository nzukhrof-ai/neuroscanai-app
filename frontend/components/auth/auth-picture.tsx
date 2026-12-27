"use client";

import { usePathname } from "next/navigation";
import { useEffect, useState, useSyncExternalStore } from "react";

import still from "@/components/illustration/brain-still.webp";
import { BRAIN_RING, TurningBrain, TURNING_PICTURE } from "@/components/illustration/turning-brain";
import { cn } from "@/lib/utils";

/** The pages where the brain turns; the others keep the still picture. */
const TURNING_PAGES = ["/sign-in", "/sign-up"];

/** From here on the picture stands beside the form (the same width as in the layout). */
const BESIDE = "(min-width: 1000px)";
function watchWidth(changed: () => void) {
  const query = window.matchMedia?.(BESIDE);
  query?.addEventListener("change", changed);
  return () => query?.removeEventListener("change", changed);
}
const isBeside = () => window.matchMedia?.(BESIDE).matches ?? false;

/**
 * True once the turning picture (906 KB) is here. It is asked for only when `wanted`, and only after
 * everything else on the page has loaded. Slow or failed: it stays false, and the still picture stays.
 */
function useTurningPicture(wanted: boolean): boolean {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (!wanted || ready) return;
    let picture: HTMLImageElement | null = null;
    const load = () => {
      picture = new Image();
      picture.onload = () => setReady(true);
      picture.src = TURNING_PICTURE;
    };
    if (document.readyState === "complete") load();
    else window.addEventListener("load", load, { once: true });
    return () => {
      window.removeEventListener("load", load);
      if (picture) picture.onload = null;
    };
  }, [wanted, ready]);
  return ready;
}

/** The left side of the pages before sign-in: the brain illustration and the slogan. Decoration only. */
export function AuthPicture({ className }: { className?: string }) {
  const beside = useSyncExternalStore(watchWidth, isBeside, () => false);
  const wanted = TURNING_PAGES.includes(usePathname()) && beside;
  const turning = useTurningPicture(wanted) && wanted;
  const [controls, setControls] = useState<HTMLElement | null>(null);
  return (
    <aside
      aria-label="Brain illustration"
      className={cn(
        "stage relative min-w-0 flex-col items-center justify-center gap-6.5 rounded-lg p-9 text-stage-text [--focus:var(--stage-focus)]",
        className,
      )}
    >
      <div ref={setControls} className="absolute top-4 right-4 z-10" />
      {turning ? (
        <TurningBrain controls={controls} className="max-w-100" caption={null} />
      ) : (
        <div className={cn(BRAIN_RING, "max-w-100")}>
          {/* "lazy": a phone, where this side is not shown, does not load it. */}
          {/* eslint-disable-next-line @next/next/no-img-element -- one small fixed file, nothing to resize */}
          <img src={still.src} alt="" width={480} height={480} loading="lazy" className="w-[84%]" />
        </div>
      )}
      <p className="max-w-105 text-center text-balance text-slogan font-semibold">
        Brain MRI analysis, with every report checked against the tumor outline
      </p>
    </aside>
  );
}
