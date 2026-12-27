"use client";

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import { applyTheme, type Theme } from "./theme";

export const THEME_LABELS: Record<Theme, string> = { system: "System", light: "Light", dark: "Dark" };

interface ThemeChoice {
  theme: Theme;
  choose: (theme: Theme) => void;
}
const ThemeChoiceContext = createContext<ThemeChoice | null>(null);

/** The chosen theme, held once for the account menu, the Settings page and the pages before sign-in, so all show the same (D235). */
export function ThemeChoiceProvider({ initial, children }: { initial: Theme; children: ReactNode }) {
  const [theme, setTheme] = useState<Theme>(initial);
  const choose = useCallback((next: Theme) => {
    setTheme(next);
    applyTheme(next);
  }, []);
  const value = useMemo(() => ({ theme, choose }), [theme, choose]);
  return <ThemeChoiceContext.Provider value={value}>{children}</ThemeChoiceContext.Provider>;
}

export function useThemeChoice(): ThemeChoice {
  const value = useContext(ThemeChoiceContext);
  if (!value) throw new Error("useThemeChoice must be used inside <ThemeChoiceProvider>");
  return value;
}
