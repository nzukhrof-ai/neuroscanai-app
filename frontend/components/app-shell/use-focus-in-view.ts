import { useEffect } from "react";

/** These float above the page: scrolling the page would not bring anything in them into view. */
const FLOATING = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], a[href="#main"]';

/**
 * What gets the focus is never left partly under the sticky bars (D237). Every browser follows the scroll-padding
 * of globals.css, but Firefox does not scroll at all when a part of the element can be seen already.
 */
export function useFocusInView() {
  useEffect(() => {
    let pressed = false; // what is clicked must not move away under the mouse
    const press = () => void (pressed = true);
    const release = () => void (pressed = false);
    const show = ({ target }: FocusEvent) => {
      if (pressed || !(target instanceof HTMLElement) || target.closest(FLOATING)) return;
      if (target.offsetHeight > window.innerHeight / 2) return; // a whole card or the page, not a control
      target.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    };
    document.addEventListener("mousedown", press, true);
    document.addEventListener("mouseup", release, true);
    document.addEventListener("focusin", show);
    return () => {
      document.removeEventListener("mousedown", press, true);
      document.removeEventListener("mouseup", release, true);
      document.removeEventListener("focusin", show);
    };
  }, []);
}
