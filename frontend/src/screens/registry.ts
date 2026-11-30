// Finds every factor screen in this folder (files named *Screen.tsx), see types.ts.
// import.meta.glob is a Vite feature: it lists the matching files when the app is built.
import type { FactorName } from "../api";
import type { ScreenModule } from "./types";

const modules = import.meta.glob<ScreenModule>("./*Screen.tsx", { eager: true });

export const SCREENS: Partial<Record<FactorName, ScreenModule>> = Object.fromEntries(
  Object.values(modules)
    .filter((m) => typeof m.factor === "string")
    .map((m) => [m.factor, m]),
);
