// The app version stamped on every event (issue A8; app/tests/README.md, "App version").

/** `readHead` returns the checked-out commit's full sha, or throws when there is no git checkout. */
export function buildVersion(_version: string, _readHead: () => string, _env: Record<string, string | undefined>): string {
  void [_version, _readHead, _env];
  throw new Error("not implemented: A8");
}
