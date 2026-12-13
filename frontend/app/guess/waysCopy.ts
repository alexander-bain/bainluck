export interface GuessWayCopy {
  door: "rodeo" | "showdown";
  href: string;
  title: string;
  line: string;
}

export const RODEO_WAY: GuessWayCopy = {
  door: "rodeo",
  href: "/guess/rodeo",
  title: "Keep going: the Rodeo",
  line: "Sliders, one after another. Stay within 20 points of the world's number and the run goes on. Your handicap is your average miss: lower is better.",
};

export const SHOWDOWN_WAY: GuessWayCopy = {
  door: "showdown",
  href: "/guess/showdown",
  title: "Play it with someone: Showdown",
  line: "Ten cards, one phone: closest guess takes each, most cards wins.",
};
