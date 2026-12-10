// The Safari install hint (PRD section 4.1, criterion 31; issue A6). Locked
// reading (decisions.md, 9 Dec): it shows on every open in a Safari tab until
// dismissed, then never again. The dismissal is read back from the events store
// (an install_hint_dismissed row), as there is no settings store (TDD section 4).
import { useRef } from "preact/hooks";
import { openDb, STORES } from "./db";

export const INSTALL_HINT_TEXT = "Add to Home Screen for the daily edition";
export const INSTALL_HINT_STEPS = "In Safari, tap Share, then Add to Home Screen.";

/** Whether the hint should show on this open: a Safari tab with no install_hint_dismissed event. */
export async function shouldShowInstallHint(standalone: boolean): Promise<boolean> {
  if (standalone) return false;
  const db = await openDb();
  return (await db.countFromIndex(STORES.events, "name", "install_hint_dismissed")) === 0;
}

export function InstallHint({ onDismiss }: { onDismiss: () => void | Promise<void> }) {
  const busy = useRef(false);
  async function dismiss() {
    if (busy.current) return;
    busy.current = true;
    try {
      await onDismiss();
    } finally {
      busy.current = false;
    }
  }
  return (
    <section class="install-hint" data-testid="install-hint" aria-labelledby="install-hint-title">
      <div class="install-hint-text">
        <p id="install-hint-title" class="install-hint-title">
          {INSTALL_HINT_TEXT}
        </p>
        <p class="install-hint-steps">{INSTALL_HINT_STEPS}</p>
      </div>
      <button type="button" class="header-button" onClick={() => void dismiss()}>
        Dismiss
      </button>
    </section>
  );
}
