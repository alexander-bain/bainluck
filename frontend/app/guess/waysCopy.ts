export interface GuessWayCopy {
  door: "rodeo" | "showdown";
  href: string;
  emoji: string;
  title: string;
  shortTitle: string;
  shortLine: string;
  line: string;
}

export const RODEO_WAY: GuessWayCopy = {
  door: "rodeo",
  href: "/guess/rodeo",
  emoji: "🤠",
  title: "Keep going: the Rodeo",
  shortTitle: "The Rodeo",
  shortLine: "Keep the streak going",
  line: "Sliders, one after another. Stay within 20 points of the world's number and the run goes on. Your handicap is your average miss: lower is better.",
};

export const SHOWDOWN_WAY: GuessWayCopy = {
  door: "showdown",
  href: "/guess/showdown",
  emoji: "⚔️",
  title: "Play it with someone: Showdown",
  shortTitle: "Showdown",
  shortLine: "Ten cards with friends",
  line: "Ten cards, one phone: closest guess takes each, most cards wins.",
};
