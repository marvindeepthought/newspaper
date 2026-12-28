// The app version stamped on every event (issue A8; app/tests/README.md, "App version").

const SHA = /^[0-9a-f]{40}$/i;

function shortSha(sha: string | undefined): string | null {
  const trimmed = sha?.trim() ?? "";
  return SHA.test(trimmed) ? trimmed.slice(0, 12).toLowerCase() : null;
}

/**
 * `<version>+<commit>`. `readHead` returns the checked-out commit's full sha, or
 * throws when there is no git checkout; then GITHUB_SHA, then "unknown".
 */
export function buildVersion(version: string, readHead: () => string, env: Record<string, string | undefined>): string {
  let head: string | null = null;
  try {
    head = shortSha(readHead());
  } catch {
    // No git checkout here; fall through to the runner's sha.
  }
  return `${version}+${head ?? shortSha(env.GITHUB_SHA) ?? "unknown"}`;
}
