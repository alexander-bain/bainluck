"use client";

import React, { useEffect, useRef } from "react";
import {
  CONTAINER_GRADE_LINES,
  CONTAINER_GRADE_OPTIONS,
  type ContainerGrade,
} from "@/lib/ranking/blindDeckGrade363a";

interface ContainerGradeAnswerPanelProps {
  currentGrade?: ContainerGrade;
  noteInput: string;
  onNoteChange: (next: string) => void;
  saving: boolean;
  answersDisabled?: boolean;
  noWordsMessage?: string | null;
  onSubmit: (grade: ContainerGrade) => void;
  statusMsg?: string | null;
  errorMsg?: string | null;
  useBrandTones?: boolean;
  noteTestId?: string;
  buttonTestIdPrefix?: string;
  statusTestId?: string;
}

/**
 * Shared Note + Keep/Fix/Drop grading panel rendered below the graded subject so the
 * graded subject stays high on phone viewports without scrolling back up to answer.
 */
export default function ContainerGradeAnswerPanel({
  currentGrade,
  noteInput,
  onNoteChange,
  saving,
  answersDisabled = false,
  noWordsMessage,
  onSubmit,
  statusMsg,
  errorMsg,
  useBrandTones = false,
  noteTestId,
  buttonTestIdPrefix,
  statusTestId,
}: ContainerGradeAnswerPanelProps) {
  return (
    <section
      data-testid="grade-answers-panel"
      className="rounded-xl border border-surface-border bg-surface-card p-3.5 space-y-2.5"
    >
      <input
        type="text"
        data-testid={noteTestId}
        value={noteInput}
        onChange={(e) => onNoteChange(e.target.value)}
        maxLength={300}
        placeholder="Note (optional: what to fix or why drop)"
        className="w-full rounded-lg border border-surface-border bg-surface-base px-3 py-2 text-xs text-text-primary placeholder:text-text-muted"
      />

      {noWordsMessage && (
        <p className="text-xs font-medium text-accent-danger">{noWordsMessage}</p>
      )}

      <div className="space-y-2">
        {CONTAINER_GRADE_OPTIONS.map((option) => {
          const selected = currentGrade === option;
          const tone = useBrandTones
            ? option === "Keep"
              ? selected
                ? "border-accent-brand bg-accent-brand text-text-inverse"
                : "border-accent-brand/40 bg-accent-brand/10 text-accent-brand hover:bg-accent-brand/20"
              : option === "Fix"
                ? selected
                  ? "border-accent-warning bg-accent-warning text-text-inverse"
                  : "border-accent-warning/40 bg-accent-warning/10 text-accent-warning hover:bg-accent-warning/20"
                : selected
                  ? "border-accent-danger bg-accent-danger text-text-inverse"
                  : "border-accent-danger/40 bg-accent-danger/10 text-accent-danger hover:bg-accent-danger/20"
            : selected
              ? "border-accent-brand bg-accent-brand text-text-inverse"
              : "border-surface-border bg-surface-elevated text-text-primary hover:border-accent-brand";

          return (
            <button
              key={option}
              type="button"
              data-testid={buttonTestIdPrefix ? `${buttonTestIdPrefix}${option}` : undefined}
              disabled={saving || answersDisabled}
              onClick={() => onSubmit(option)}
              className={`w-full min-h-[44px] rounded-xl border px-3.5 py-2.5 text-left transition disabled:opacity-50 ${tone}`}
            >
              <span className="block text-sm font-bold">{option}</span>
              <span
                className={`mt-0.5 block text-xs font-normal ${
                  selected ? "text-text-inverse/90" : "text-text-secondary"
                }`}
              >
                {CONTAINER_GRADE_LINES[option]}
              </span>
            </button>
          );
        })}
      </div>

      {statusMsg && (
        <div
          data-testid={statusTestId}
          className={`text-xs font-medium ${useBrandTones ? "text-accent-brand" : "text-accent-live"}`}
        >
          {statusMsg}
        </div>
      )}
      {errorMsg && <div className="text-xs font-medium text-accent-danger">{errorMsg}</div>}
    </section>
  );
}

/**
 * Scroll the window to the top whenever the graded card index changes via answer, Prev, Next, or jump.
 */
export function useScrollTopOnCardChange(index: number) {
  const prevIndexRef = useRef(index);
  useEffect(() => {
    if (prevIndexRef.current === index) return;
    prevIndexRef.current = index;
    if (typeof window !== "undefined") {
      window.scrollTo(0, 0);
    }
  }, [index]);
}
