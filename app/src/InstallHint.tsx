// The Safari install hint (PRD section 4.1, criterion 31; issue A6). Contract stub:
// shown in a Safari tab (not standalone) on every open until dismissed; logs
// install_hint_shown once per open and install_hint_dismissed on Dismiss.
// Contract: app/tests/README.md (test id `install-hint`, button "Dismiss",
// text "Add to Home Screen for the daily edition" followed by the iOS steps).

export const INSTALL_HINT_TEXT = "Add to Home Screen for the daily edition";

/** Whether the hint should show on this open: a Safari tab with no install_hint_dismissed event. */
export async function shouldShowInstallHint(standalone: boolean): Promise<boolean> {
  void standalone;
  throw new Error("not implemented");
}

export function InstallHint(props: { onDismiss: () => void }): never {
  void props;
  throw new Error("not implemented");
}
