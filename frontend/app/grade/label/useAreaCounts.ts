"use client";

import { useEffect, useState } from "react";

import { fetchEvalsLadderGrades, fetchEvalsSearch } from "@/lib/api";
import { readCounts, readSearches } from "./towardChecks";

/** One count for one visit. `value` is null while it loads and when the read failed. */
interface Read<Value> {
  value: Value | null;
  loading: boolean;
  again: () => void;
}

export interface AreaCounts {
  cards: Read<{ daily: number; rodeo: number }>;
  search: Read<{ graded: number; needed: number; unscored: number }>;
}

/**
 * Reads once when `wanted` turns true, with no timer and no second try until `again`.
 * Nothing outlives the visit, so a failed read can never show an earlier visit's number.
 */
function useOneRead<Answer, Value>(wanted: boolean, fetcher: () => Promise<Answer>, take: (answer: Answer) => Value | null) {
  const [state, setState] = useState<{ value: Value | null; loading: boolean }>({ value: null, loading: true });
  const [tries, setTries] = useState(0);
  useEffect(() => {
    if (!wanted) return;
    let here = true;
    fetcher().then(take).catch(() => null).then((value) => {
      if (here) setState({ value, loading: false });
    });
    return () => {
      here = false;
      setState({ value: null, loading: true });
    };
  }, [wanted, tries, fetcher, take]);
  return { ...state, again: () => setTries((n) => n + 1) };
}

/** The counts /evals shows. `searchesGraded` is false until the inbox has seen a graded search, and then there is nothing to ask for. */
export function useAreaCounts(open: boolean, searchesGraded: boolean): AreaCounts {
  return {
    cards: useOneRead(open, fetchEvalsLadderGrades, readCounts),
    search: useOneRead(open && searchesGraded, fetchEvalsSearch, readSearches),
  };
}
