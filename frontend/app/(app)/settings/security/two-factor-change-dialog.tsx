"use client";

import { OwnerDialog, type OwnerQuestion } from "@/components/auth/owner-dialog";
import type { RecoveryCodes } from "@/lib/api/auth";
import { useAuthApi } from "@/lib/auth/use-auth-api";

export type ChangeKind = "disable" | "new-codes";

/**
 * Turning the app off and making new recovery codes both need the password again and a current
 * code (D42), so a stolen session alone cannot weaken the account.
 */
export function TwoFactorChangeDialog({
  kind,
  onClose,
  onDisabled,
  onNewCodes,
}: {
  kind: ChangeKind | null;
  onClose: () => void;
  onDisabled: (message: string) => void;
  onNewCodes: (result: RecoveryCodes) => void;
}) {
  const auth = useAuthApi();
  const questions: Record<ChangeKind, OwnerQuestion> = {
    disable: {
      title: "Turn off two-factor authentication?",
      description:
        "Signing in will need only your password. Your other sessions end, and we email you about the change.",
      action: "Turn off",
      danger: true,
      run: async (proof) => onDisabled((await auth.disableTwoFactor(proof.code ?? "", proof.password)).message),
    },
    "new-codes": {
      title: "Make new recovery codes?",
      description: "You get 10 new codes. The old ones stop working at once.",
      action: "Make new codes",
      run: async (proof) => onNewCodes(await auth.newRecoveryCodes(proof.code ?? "", proof.password)),
    },
  };
  return <OwnerDialog question={kind && questions[kind]} returnTo="/settings/security" onClose={onClose} />;
}
