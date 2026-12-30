/** Beside the result of an answer that was given by tapping a side of an ad (#15273). */
export function PickedInAd({ side }: { side: string }) {
  return (
    <p className="text-base font-bold leading-snug text-text-primary" data-testid="picked-in-ad">
      In the ad you picked “{side}”.
    </p>
  );
}
