"use client";

// "Text it to a friend": one tap opens Messages with the message written, and the player picks who
// gets it (#15273). Where Messages can't be opened, it is the ordinary share button.

import { useEffect, useRef, useState } from "react";

import { canOpenMessages, messagesHref } from "@/lib/guess/textMessage";

import { AskAFriend } from "./OneQuestion";
import { QUIET } from "./playStyles";

/** Still on this page this long after the tap: Messages did not open. */
const STUCK_MS = 3000;
/** Leaving the page any later than this is not because of the tap. */
const LEFT_MS = 10_000;

export function TextAFriend({
  text,
  url,
  otherLabel,
  onSent,
}: {
  text: string;
  url: string;
  /** The ordinary share button's words, where this one can't be used. */
  otherLabel: string;
  /** `text_message` means Messages opened with it written. Whether it was then sent stays on the phone. */
  onSent: (method: "native_share" | "copy" | "text_message") => void;
}) {
  const [stuck, setStuck] = useState(false);
  const stopWatching = useRef<(() => void) | null>(null);
  useEffect(() => () => stopWatching.current?.(), []);

  if (!canOpenMessages()) return <AskAFriend label={otherLabel} text={text} url={url} onSent={onSent} />;

  const watch = () => {
    stopWatching.current?.();
    setStuck(false);
    const stuckTimer = window.setTimeout(() => setStuck(true), STUCK_MS);
    const leftTimer = window.setTimeout(stop, LEFT_MS);
    function stop() {
      window.clearTimeout(stuckTimer);
      window.clearTimeout(leftTimer);
      document.removeEventListener("visibilitychange", left);
      stopWatching.current = null;
    }
    function left() {
      if (document.visibilityState !== "hidden") return;
      stop();
      setStuck(false);
      onSent("text_message");
    }
    document.addEventListener("visibilitychange", left);
    stopWatching.current = stop;
  };

  return (
    <div data-testid="text-a-friend">
      <a
        href={messagesHref(text, url)}
        className={`${QUIET} flex w-full items-center justify-center text-base`}
        onClick={watch}
        data-testid="ask-a-friend-send"
      >
        Text it to a friend
      </a>
      <div role="status">
        {stuck && (
          // From the first tap in here on, leaving the page is no longer Messages opening.
          <div className="mt-2 space-y-1.5" onClickCapture={() => stopWatching.current?.()} data-testid="text-a-friend-stuck">
            <p className="text-center text-sm text-text-primary">Messages didn&apos;t open here.</p>
            <AskAFriend label="Send it another way" text={text} url={url} onSent={onSent} />
          </div>
        )}
      </div>
    </div>
  );
}
