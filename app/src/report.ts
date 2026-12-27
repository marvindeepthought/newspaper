// Phone errors and "Report a problem" (issue A8; app/tests/README.md, "Report a problem").
import type { EventRecord } from "./events";

/** Where the link shows, and the `screen` field of `report_problem_tap`. */
export type ReportScreen = "stats" | "error" | "delayed";

export interface ErrorGroup {
  signature: string;
  count: number;
}

export interface ReportDetails {
  appVersion: string;
  editionDate: string;
  screen: ReportScreen;
  online: boolean;
  errors: readonly ErrorGroup[];
}

export function errorSignature(_where: string, _message: string): string {
  void [_where, _message];
  throw new Error("not implemented: A8");
}

export function recentErrors(_events: readonly EventRecord[], _now: Date): ErrorGroup[] {
  void [_events, _now];
  throw new Error("not implemented: A8");
}

export function reportUrl(_details: ReportDetails): string {
  void [_details];
  throw new Error("not implemented: A8");
}
