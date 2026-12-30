"use client";

import { useEffect, useRef, useState } from "react";
import { loadAccountId } from "@/lib/accountId";

/** The account's number for `uid`; undefined until it is known. A null uid asks nothing. */
export function useAccountId(
  uid: string | null,
  getToken: () => Promise<string | null>,
): string | undefined {
  const [known, setKnown] = useState<{ uid: string; id: string } | null>(null);
  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;

  useEffect(() => {
    if (!uid) return;
    let live = true;
    void loadAccountId(uid, () => getTokenRef.current(), () => live).then((id) => {
      if (live && id) setKnown({ uid, id });
    });
    return () => {
      live = false;
    };
  }, [uid]);

  return known && known.uid === uid ? known.id : undefined;
}
