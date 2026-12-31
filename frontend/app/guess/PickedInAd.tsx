/**
 * Beside the result of an answer that was given by tapping a side of an ad (#15273). `next` is what
 * comes after it. It shows only on a short phone, where the line on the page that says so is below
 * the screen and the button at the bottom would cover anything under the answers.
 */
export function PickedInAd({ side, next }: { side: string; next: string | null }) {
  return (
    <p
      className="text-base font-bold leading-snug text-text-primary [@media(max-width:767px)_and_(max-height:700px)]:text-sm"
      data-testid="picked-in-ad"
    >
      In the ad you picked “{side}”.
      {next && (
        <span className="hidden [@media(max-width:767px)_and_(max-height:700px)]:inline" data-testid="picked-in-ad-next">
          {" "}
          {next}
        </span>
      )}
    </p>
  );
}

/**
 * The question and its explanation, under the button, on a short phone only. They came from the ad's
 * question, so there the result, what is next and the button go first.
 */
export function QuestionAfterResult({ prompt, context }: { prompt: string; context?: string | null }) {
  return (
    <div className="hidden space-y-1 [@media(max-width:767px)_and_(max-height:700px)]:block" data-testid="question-after-result">
      <p className="text-base font-black leading-tight text-text-primary">{prompt}</p>
      {context && <p className="text-sm leading-snug text-text-secondary">{context}</p>}
    </div>
  );
}
