import { useSession } from "./session-provider";

/**
 * Signs out, so that the page guard asks for a new sign-in. That comes back to the address of the
 * moment: `returnTo` first makes it the address of one card of the Settings page (D235).
 */
export function useSignInAgain(returnTo?: string): () => void {
  const { signOut } = useSession();
  return () => {
    if (returnTo) window.history.replaceState(null, "", returnTo);
    void signOut().catch(() => undefined);
  };
}
