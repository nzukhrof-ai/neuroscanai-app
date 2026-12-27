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
 * The turning picture (906 KB) as an address in memory, once it is here; null before. It is asked for only
 * when `wanted`, and only after everything else on the page has loaded. Slow, failed or broken: it stays
 * null, and the still picture stays. Kept in memory, so the file is asked for once, whatever the cache does.
 */
function useTurningPicture(wanted: boolean): string | null {
  const [address, setAddress] = useState<string | null>(null);
  useEffect(() => {
    if (!wanted || address) return;
    const stop = new AbortController();
    const load = async () => {
      let url: string | null = null;
      try {
        const answer = await fetch(TURNING_PICTURE, { signal: stop.signal });
        if (!answer.ok) return;
        url = URL.createObjectURL(await answer.blob());
        const picture = new Image();
        picture.src = url;
        await picture.decode(); // throws when it is not a picture
        if (stop.signal.aborted) throw new Error("no longer wanted");
        setAddress(url);
      } catch {
        if (url) URL.revokeObjectURL(url);
      }
    };
    const start = () => void load();
    if (document.readyState === "complete") start();
    else window.addEventListener("load", start, { once: true });
    return () => {
      window.removeEventListener("load", start);
      stop.abort();
    };
  }, [wanted, address]);
  useEffect(() => () => {
    if (address) URL.revokeObjectURL(address);
  }, [address]);
  return address;
}

/** The left side of the pages before sign-in: the brain illustration and the slogan. Decoration only. */
export function AuthPicture({ className }: { className?: string }) {
  const beside = useSyncExternalStore(watchWidth, isBeside, () => false);
  const wanted = TURNING_PAGES.includes(usePathname()) && beside;
  const turning = useTurningPicture(wanted);
  const [controls, setControls] = useState<HTMLElement | null>(null);
  return (
    <aside
      aria-label="Brain illustration"
      className={cn(
        "stage-panel relative min-w-0 flex-col items-center justify-center gap-5 rounded-panel px-5 py-9 text-stage-text [--focus:var(--stage-focus)]",
        className,
      )}
    >
      <div ref={setControls} className="absolute top-4 right-4 z-10" />
      {wanted && turning ? (
        <TurningBrain picture={turning} controls={controls} className="max-w-70" caption={null} />
      ) : (
        <div className={cn(BRAIN_RING, "max-w-70")}>
          {/* "lazy": a phone, where this side is not shown, does not load it. */}
          {/* eslint-disable-next-line @next/next/no-img-element -- one small fixed file, nothing to resize */}
          <img src={still.src} alt="" width={480} height={480} loading="lazy" className="w-[84%]" />
        </div>
      )}
      <p className="text-center text-slogan font-semibold whitespace-nowrap">
        Brain MRI analysis, with every report <br />
        checked against the tumor outline
      </p>
    </aside>
  );
}
