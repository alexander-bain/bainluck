"use client";

import { createContext, useContext, useRef, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";

const GuessRetryContext = createContext<{
  canRetry: boolean;
  claimRetry: () => boolean;
} | null>(null);

function RetryForVisit({ children }: { children: ReactNode }) {
  const used = useRef(false);
  const [canRetry, setCanRetry] = useState(true);

  function claimRetry() {
    if (used.current) return false;
    used.current = true;
    setCanRetry(false);
    return true;
  }

  return (
    <GuessRetryContext.Provider value={{ canRetry, claimRetry }}>
      {children}
    </GuessRetryContext.Provider>
  );
}

export function useGuessRetry() {
  return useContext(GuessRetryContext);
}

export default function GuessRetryScope({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  // The layout outlives an error reset. A new route gets its own retry.
  return <RetryForVisit key={pathname}>{children}</RetryForVisit>;
}
