// The contract between the login page (M4) and a factor's own screens (M2, M3).
//
// A factor owner adds ONE file to frontend/src/screens/, named <Something>Screen.tsx, that exports:
//   export const factor = "face";                 // which factor it belongs to
//   export function LoginScreen(props) {...}      // optional: shown when the login asks for this factor
//   export function EnrollScreen(props) {...}     // optional: shown when the user sets the factor up
// registry.ts finds these files automatically: no other file has to change, and a missing file
// does not break the build.
import type { FC } from "react";
import type { EnrollResult, FactorName } from "../api";

export type LoginScreenProps = {
  challenge: Record<string, unknown>; // what the factor's start() returned (docs/interface.md §6)
  busy: boolean; // a request is in flight: disable buttons
  onAnswer: (payload: Record<string, unknown>) => void; // sends the verify payload
};

export type EnrollScreenProps = {
  session: string; // the logged-in user's session (Authorization: Bearer ...)
  onDone: (result: EnrollResult) => void; // call when enrollment finished (done or refused)
};

export type ScreenModule = {
  factor: FactorName;
  LoginScreen?: FC<LoginScreenProps>;
  EnrollScreen?: FC<EnrollScreenProps>;
};
