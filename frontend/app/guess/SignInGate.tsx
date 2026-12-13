"use client";

// THE RODEO AND SHOWDOWN WITHOUT A SIGN-IN GATE (Decision 748: A, ruled Wed Dec 9).
//
// Decision 674: A gated /guess/rodeo and /guess/showdown behind sign-in. Under
// Decision 748: A both games open directly for signed-out and signed-in
// visitors alike; no account ask stands between a visitor and card 1.

import type { ReactNode } from "react";

export type SignInGateState = "open" | "checking" | "ask";
export type SignInGateGame = "rodeo" | "showdown";

/** Decision 748: A leaves Rodeo and Showdown open regardless of sign-in state. */
export function useSignInGateState(): SignInGateState {
  return "open";
}

export default function SignInGate({ children }: { game: SignInGateGame; children: ReactNode }) {
  return <>{children}</>;
}
