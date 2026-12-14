"use client";

import { setNonce } from "get-nonce";
import { useEffect } from "react";

/**
 * Menus and dialogs (Radix, through react-remove-scroll) lock page scrolling with a small
 * <style> tag. The Content-Security-Policy refuses a <style> tag without this page's nonce (D76),
 * so the library is given the nonce through `get-nonce`, which it asks before adding the tag.
 *
 * The nonce is read from one of Next.js's own scripts: browsers keep the `nonce` property
 * readable to scripts on the page while hiding the attribute. It is not put in the page data.
 */
export function pageNonce(): string | undefined {
  const script = document.querySelector<HTMLScriptElement>("script[nonce]");
  return script?.nonce || script?.getAttribute("nonce") || undefined;
}

export function StyleNonce() {
  useEffect(() => {
    const nonce = pageNonce();
    if (nonce) setNonce(nonce);
  }, []);
  return null;
}
