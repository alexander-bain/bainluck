// The Rodeo's starter bank (#14919): slider cards for the prototype at /guess/rodeo.
//
// WHAT THIS IS. A fixed list, read by hand from Bain Luck's own public feed at
// 9:46 AM PT on Sun Dec 6, 2026, and written as plain statements. It exists so
// the Rodeo can be played and tested before the server hands out cards.
//
// WHAT IT IS NOT. It is not live. `answer` is the world's percent at that read
// and does not move. The page says so on its face. The next stage replaces this
// file with a served bank whose numbers are fresh (see #14919): until then no
// card here may be shown anywhere but the unlisted prototype.
//
// Every card: one market, one outcome, a percent from 1 to 99 (an open market
// never prints 0% or 100%).
//
// AN ID IS NEVER USED TWICE. A device remembers the cards a person has played
// by id, so a card taken out leaves a gap.
//   • r056, r058 and r060 came out before the first merge: their numbers, as
//     read, were not ones a careful reader would believe.
//   • r020, r021, r033, r036, r052, r053, r059, r067, r069 and r074 came out
//     after the Checker read every card (Sun Dec 6): each said something a
//     first-time reader could not pin down in one line (two teams whose chances
//     at one place added to more than 100%, a thing that had already happened,
//     a vote already held, a threshold with no direction, a "theme" nobody
//     announces). The served bank is where such a card gets written from its
//     market and checked.
//   • r001, r002, r004, r005, r006, r007, r008, r009, r010, r011, r012, r013,
//     r014, r015, r016, r017, r018, r019, r022, r023, r024, r026, r027, r028,
//     r035, r037, r039, r042, r064, r070, r071, r073 and r077 came out on Mon
//     Dec 7, after the owner rated every card in this bank without knowing who
//     wrote it. Each was rated so-so or bad: mostly a title read off one
//     market with no hook, a subject a casual fan does not know, or a number
//     nobody has a feel for (#14971, Call 189). The 32 that stay are the ones
//     rated good.
//
// A CARD THAT NAMES A MONTH NAMES ITS YEAR, and a title game names its edition.
// "By December 12" is clear the week it is written and wrong a year later.

import type { RodeoCard } from "./rodeo";

/** When the numbers were read. Printed on the page beside the bank's use. */
export const RODEO_BANK_READ = "9:46 AM PT on Sun Dec 6";

export const RODEO_BANK: RodeoCard[] = [
  { id: "r003", topic: "Sports", prompt: "The Chicago Bears win Super Bowl LXI", sub: "The NFL's title game, February 2027", answer: 10 },
  { id: "r025", topic: "Sports", prompt: "A Canadian team wins the Stanley Cup before the 2030-31 season", sub: "Stanley Cup", answer: 50 },
  { id: "r029", topic: "Screen and music", prompt: "Spider-Man: Brand New Day is the highest-grossing movie of 2026", sub: "Highest-grossing movie of 2026", answer: 82 },
  { id: "r030", topic: "Screen and music", prompt: "Avengers: Doomsday is the highest-grossing movie of 2026", sub: "Highest-grossing movie of 2026", answer: 18 },
  { id: "r031", topic: "Screen and music", prompt: "Avengers: Doomsday has the biggest opening weekend of 2026", sub: "Biggest opening weekend of 2026", answer: 94 },
  { id: "r032", topic: "Screen and music", prompt: "Johnny Depp is cast in the next Pirates of the Caribbean film", sub: "Pirates of the Caribbean", answer: 81 },
  { id: "r034", topic: "Screen and music", prompt: "Dune: Part Three scores higher than Avengers: Doomsday on Rotten Tomatoes", sub: "Dune against Avengers", answer: 84 },
  { id: "r038", topic: "Screen and music", prompt: "Beyoncé's next album is a rock album", sub: "Beyoncé's next album", answer: 68 },
  { id: "r040", topic: "Screen and music", prompt: "Sabrina Carpenter plays the NFL Christmas Day halftime show", sub: "2026 NFL Christmas Day halftime show", answer: 16 },
  { id: "r041", topic: "Screen and music", prompt: "Sweden win Eurovision 2027", sub: "Eurovision 2027", answer: 8 },
  { id: "r043", topic: "Screen and music", prompt: "The Odyssey wins the Oscar for makeup and hairstyling", sub: "Oscars 2027", answer: 32 },
  { id: "r044", topic: "Screen and music", prompt: "A new Stranger Things episode is released by March 31, 2027", sub: "Stranger Things", answer: 5 },
  { id: "r045", topic: "Screen and music", prompt: "Donald Trump goes on SNL during his second term", sub: "Saturday Night Live", answer: 14 },
  { id: "r046", topic: "Space and tech", prompt: "The United States is the next country to send humans to the Moon", sub: "Next humans on the Moon", answer: 55 },
  { id: "r047", topic: "Space and tech", prompt: "China is the next country to send humans to the Moon", sub: "Next humans on the Moon", answer: 37 },
  { id: "r048", topic: "Space and tech", prompt: "SpaceX lands something on Mars before 2030", sub: "Mars", answer: 26 },
  { id: "r049", topic: "Space and tech", prompt: "Starship carries humans to Mars before 2030", sub: "Mars", answer: 13 },
  { id: "r050", topic: "Space and tech", prompt: "A humanoid robot walks on Mars before a human does", sub: "Mars", answer: 51 },
  { id: "r051", topic: "Space and tech", prompt: "Blue Origin lands on the Moon before SpaceX", sub: "The Moon", answer: 69 },
  { id: "r054", topic: "Space and tech", prompt: "A useful quantum computer exists before 2030", sub: "Quantum computing", answer: 39 },
  { id: "r055", topic: "Space and tech", prompt: "A useful quantum computer exists before 2040", sub: "Quantum computing", answer: 62 },
  { id: "r057", topic: "Space and tech", prompt: "The U.S. confirms that aliens exist before January 20, 2029", sub: "Aliens", answer: 18 },
  { id: "r061", topic: "Space and tech", prompt: "Bryan Johnson dunks a basketball before 2027", sub: "The tech founder behind the anti-aging project Blueprint", answer: 12 },
  { id: "r062", topic: "Space and tech", prompt: "Lamine Yamal makes the top five people in Google's Year in Search 2026", sub: "Google's yearly list of trending searches", answer: 25 },
  { id: "r063", topic: "Space and tech", prompt: "Erling Haaland makes the top five people in Google's Year in Search 2026", sub: "Google's yearly list of trending searches", answer: 68 },
  { id: "r065", topic: "World and money", prompt: "Finland tops the 2027 World Happiness Report", sub: "World Happiness Report 2027", answer: 92 },
  { id: "r066", topic: "World and money", prompt: "The 2028 Los Angeles Olympics run as scheduled", sub: "LA28 Olympics", answer: 90 },
  { id: "r068", topic: "World and money", prompt: "The U.S. government shuts down by December 12, 2026", sub: "Government shutdown", answer: 23 },
  { id: "r072", topic: "World and money", prompt: "NVIDIA is worth less than $4 trillion at the end of 2026", sub: "NVIDIA's market value", answer: 85 },
  { id: "r075", topic: "World and money", prompt: "Coinbase runs an ad during Super Bowl LXI", sub: "Super Bowl ads", answer: 50 },
  { id: "r076", topic: "World and money", prompt: "No Trump veto is overridden by the end of 2027", sub: "Vetoes", answer: 56 },
  { id: "r078", topic: "World and money", prompt: "Kevin Warsh is out as Fed chair by June 30, 2027", sub: "Federal Reserve", answer: 11 },
];
