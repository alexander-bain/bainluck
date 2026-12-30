/**
 * The code in an invite link, `/grade#invite=<code>` (#16556).
 *
 * It opens the door, so it is handled like a key: it never reaches a server's
 * address log (it comes after the "#"), and it leaves the address bar before
 * anything else on the page can read it there.
 */

const KEPT_CODE = "bainluck_round_link";
const CODE = /(?:^#|&)invite=([A-Za-z0-9_-]{8,64})(?:&|$)/;

declare global {
  interface Window {
    /** The code, moved here by the page's first script (`app/grade/layout.tsx`). */
    __roundLink?: string;
  }
}

/**
 * Runs before any other script on the page, so nothing that reads the address,
 * a page counter for one, ever sees the code. Kept as text because it has to be
 * part of the HTML itself.
 */
export const HIDE_CODE_SCRIPT = `(function(){try{var m=${CODE}.exec(location.hash);if(m){window.__roundLink=m[1];history.replaceState(null,"",location.pathname+location.search)}}catch(e){}})()`;

/**
 * The code of the link this page was opened with. It leaves the address bar and is
 * kept for this tab only, so reloading during sign-in does not lose it.
 */
export function takeLinkCode(): string | null {
  const inAddress = CODE.exec(window.location.hash)?.[1];
  if (inAddress) {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  const code = inAddress ?? window.__roundLink;
  delete window.__roundLink;
  try {
    if (code) window.sessionStorage.setItem(KEPT_CODE, code);
    return code ?? window.sessionStorage.getItem(KEPT_CODE);
  } catch {
    return code ?? null; // storage is blocked: the code lasts as long as the page
  }
}

export function forgetLinkCode(): void {
  try {
    window.sessionStorage.removeItem(KEPT_CODE);
  } catch {
    // storage is blocked, so there is nothing to forget
  }
}
