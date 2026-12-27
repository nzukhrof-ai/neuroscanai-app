/** The ids of the cards that an address can lead to. */
export const CARDS = {
  profile: "your-name",
  security: "two-factor",
  data: "download-data",
  deletion: "delete-account",
} as const;
export type SettingsCard = keyof typeof CARDS;
