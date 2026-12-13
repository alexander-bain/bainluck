"use client";

const PRIMARY =
  "min-h-[48px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white transition-transform active:scale-95";
const QUIET =
  "min-h-[48px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-5 text-base font-black text-text-primary transition-transform active:scale-95";

/** Shared Apple/Google sign-in provider choices rendered on results prompts (#14822 finding 5). */
export default function SignInProviderButtons({
  testIdPrefix,
  onApple,
  onGoogle,
  errorText,
}: {
  testIdPrefix: string;
  onApple: () => void;
  onGoogle: () => void;
  errorText?: string | null;
}) {
  return (
    <div className="space-y-2" data-testid={`${testIdPrefix}-choices`}>
      <button
        type="button"
        className={PRIMARY}
        data-testid={`${testIdPrefix}-apple`}
        onClick={onApple}
      >
        Continue with Apple
      </button>
      <button
        type="button"
        className={QUIET}
        data-testid={`${testIdPrefix}-google`}
        onClick={onGoogle}
      >
        Continue with Google
      </button>
      {errorText ? (
        <p className="text-sm font-bold text-accent-danger" data-testid={`${testIdPrefix}-error`} role="alert">
          That did not work. Try again.
        </p>
      ) : null}
    </div>
  );
}
