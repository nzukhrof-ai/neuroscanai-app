// Typed calls for the account endpoints (docs/api.md). Pages use these, never `fetch` directly.
// `refresh: false` on calls where a 401 means a wrong password or code, or an expired step:
// refreshing the session would not help there and must not be attempted.

import { apiClient, type ApiClient } from "./client";

export type Role = "clinician" | "researcher" | "admin";
export type SelfServiceRole = Exclude<Role, "admin">;

export interface User {
  id: string;
  email: string;
  /** Optional, set in Settings (D231); without it the email address is shown. */
  full_name: string | null;
  role: Role;
  two_factor_enabled: boolean;
  has_password: boolean;
  /** When the profile photo last changed; null without one (D248). */
  photo_changed_at: string | null;
  /** Show the dashboard's "Turn on two-factor" banner (D250). Never for accounts linked to Google. */
  suggest_two_factor: boolean;
}

/** What confirms the owner again: the password (if there is one) and, with the app on, a code. */
export interface OwnerProof {
  password?: string;
  code?: string;
}

/** A sign-in step ends either signed in, or waiting for the authenticator code (202). */
export type SignInResult = { kind: "signed_in"; user: User } | { kind: "code_required" };

export interface Message {
  message: string;
}

export interface TwoFactorSetup {
  otpauth_uri: string;
  secret: string;
}

export interface RecoveryCodes {
  recovery_codes: string[];
  detail: string;
}

export interface GooglePending {
  kind: "link" | "sign_up";
  email: string;
}

function signInResult(status: number, data: unknown): SignInResult {
  return status === 202 ? { kind: "code_required" } : { kind: "signed_in", user: data as User };
}

export function authApi(client: ApiClient = apiClient()) {
  const call = client.request.bind(client);
  const noRefresh = { refresh: false } as const;
  const onlySession = { refresh: "session" } as const;

  return {
    me: async () => (await call<User>("GET", "/auth/me")).data,

    register: async (body: {
      email: string;
      password: string;
      role: SelfServiceRole;
      consent: true;
    }) => (await call<Message>("POST", "/auth/register", { body, ...noRefresh })).data,

    verifyEmail: async (token: string) =>
      (await call<Message>("POST", "/auth/verify-email", { body: { token }, ...noRefresh })).data,

    resendVerification: async (email: string) =>
      (await call<Message>("POST", "/auth/resend-verification", { body: { email }, ...noRefresh }))
        .data,

    login: async (email: string, password: string): Promise<SignInResult> => {
      const { status, data } = await call<unknown>("POST", "/auth/login", {
        body: { email, password },
        ...noRefresh,
      });
      return signInResult(status, data);
    },

    /** `remember_device`: this browser skips the code for 30 days; no effect for admins (D252). */
    loginCode: async (code: string, remember_device: boolean) =>
      (await call<User>("POST", "/auth/login/2fa", { body: { code, remember_device }, ...noRefresh })).data,

    rememberedDevices: async () => (await call<{ count: number }>("GET", "/auth/2fa/devices")).data.count,

    forgetDevices: async () => {
      await call<undefined>("DELETE", "/auth/2fa/devices");
    },

    /** The user did something: keeps the session from ending without activity (D251). */
    reportActivity: async () => {
      await call<undefined>("POST", "/auth/activity");
    },

    logout: async () => {
      await call<undefined>("POST", "/auth/logout", noRefresh);
    },

    logoutEverywhere: async () => {
      await call<undefined>("POST", "/auth/logout-all");
    },

    requestPasswordReset: async (email: string) =>
      (
        await call<Message>("POST", "/auth/password-reset/request", {
          body: { email },
          ...noRefresh,
        })
      ).data,

    confirmPasswordReset: async (token: string, password: string) =>
      (
        await call<Message>("POST", "/auth/password-reset/confirm", {
          body: { token, password },
          ...noRefresh,
        })
      ).data,

    // Two-factor settings: signed in, so an expired access token is refreshed, but only on the
    // API's "sign in" 401; their own 401 means a wrong password or code and is never resent (D90).
    // `password` is left out for accounts without one (they need a recent sign-in instead).
    startTwoFactor: async (password?: string) =>
      (await call<TwoFactorSetup>("POST", "/auth/2fa/setup", { body: { password }, ...onlySession }))
        .data,

    confirmTwoFactor: async (code: string) =>
      (await call<RecoveryCodes>("POST", "/auth/2fa/confirm", { body: { code }, ...onlySession }))
        .data,

    disableTwoFactor: async (code: string, password?: string) =>
      (
        await call<Message>("POST", "/auth/2fa/disable", {
          body: { password, code },
          ...onlySession,
        })
      ).data,

    newRecoveryCodes: async (code: string, password?: string) =>
      (
        await call<RecoveryCodes>("POST", "/auth/2fa/recovery-codes", {
          body: { password, code },
          ...onlySession,
        })
      ).data,

    /** An empty text removes the name. */
    saveFullName: async (full_name: string) =>
      (await call<User>("PUT", "/auth/me/name", { body: { full_name } })).data,

    /** Closes the dashboard's two-factor banner for good, in every browser (D250). */
    dismissTwoFactorTip: async () => (await call<User>("POST", "/auth/me/dismiss-two-factor-tip")).data,

    /** Your own photo, always a JPEG; there is no address for anybody else's (D248). */
    photo: async (signal?: AbortSignal) => client.download("/auth/me/photo", signal),

    /** A PNG or JPEG of at most 5 MB. The API stores a new, square picture of it. */
    savePhoto: async (file: Blob) => (await client.upload<User>("/auth/me/photo", file, { method: "PUT" })).data,

    removePhoto: async () => (await call<User>("DELETE", "/auth/me/photo")).data,

    /** The account with everything in it. There is no undo. */
    deleteAccount: async (proof: OwnerProof) => {
      await call<undefined>("POST", "/auth/me/delete", {
        body: { ...proof, confirm: true },
        ...onlySession,
      });
    },

    // After Google: the step lives in its own cookie; 401 means it expired (start again).
    googlePending: async () =>
      (await call<GooglePending>("GET", "/auth/google/pending", noRefresh)).data,

    googleLink: async (password: string): Promise<SignInResult> => {
      const { status, data } = await call<unknown>("POST", "/auth/google/link", {
        body: { password },
        ...noRefresh,
      });
      return signInResult(status, data);
    },

    googleSignUp: async (role: SelfServiceRole) =>
      (
        await call<User>("POST", "/auth/google/sign-up", {
          body: { role, consent: true },
          ...noRefresh,
        })
      ).data,
  };
}

/** Where the "Sign in with Google" button goes: a page navigation, never a fetch (docs/api.md). */
export const GOOGLE_START_PATH = "/auth/google/start";
