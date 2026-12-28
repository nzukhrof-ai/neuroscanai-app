import { useLayoutEffect, useState, type CSSProperties, type RefObject } from "react";

/** Space left under the viewer, so that its lower edge is seen. */
const BELOW = 12;
/** With less room than this under what stands above it, the viewer gets the window under the top bar. */
const ENOUGH = 460;
/** On a very tall screen a larger picture shows nothing more. */
const MOST = 1200;

/** The height for a viewer that starts `top` pixels down the page, so that it fits in the window. */
export function viewerHeight(windowHeight: number, top: number, bar: number): number {
  const room = windowHeight - top - BELOW;
  // Notices push the viewer down (uncertain, no T2). It then fits once it is scrolled to.
  return Math.min(room >= ENOUGH ? room : windowHeight - bar - 2 * BELOW, MOST);
}

/**
 * The viewer's frame follows the height of the window (D236): the picture takes what its controls
 * leave, however many rows they need. Measured, because the title and the notices above it wrap.
 */
export function useViewerHeight(frame: RefObject<HTMLElement | null>): CSSProperties {
  const [height, setHeight] = useState<number | null>(null);
  useLayoutEffect(() => {
    const measure = () => {
      if (!frame.current) return;
      const top = frame.current.getBoundingClientRect().top + window.scrollY;
      const bar = document.querySelector("[data-top-bar]")?.getBoundingClientRect().height ?? 0;
      setHeight(Math.round(viewerHeight(window.innerHeight, top, bar)));
    };
    measure();
    window.addEventListener("resize", measure);
    // What stands above it changes the height of the page: notices, the title on two lines.
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(document.body);
    return () => {
      window.removeEventListener("resize", measure);
      observer?.disconnect();
    };
  }, [frame]);
  return { "--viewer-height": height === null ? "calc(100dvh - 13rem)" : `${height}px` } as CSSProperties;
}
