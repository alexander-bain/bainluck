import { ABOUT_PROBABILITY_COPY } from "@/lib/story-content";

export default function AboutProbabilityStatement() {
  return (
    <p className="text-body text-text-primary leading-relaxed">
      <strong className="font-semibold">{ABOUT_PROBABILITY_COPY.lead}</strong>{" "}
      {ABOUT_PROBABILITY_COPY.body}
    </p>
  );
}
