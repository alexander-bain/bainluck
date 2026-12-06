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

import type { RodeoCard } from "./rodeo";

/** When the numbers were read. Printed on the page beside the bank's use. */
export const RODEO_BANK_READ = "9:46 AM PT on Sun Dec 6";

export const RODEO_BANK: RodeoCard[] = [
  { id: "r001", topic: "Sports", prompt: "The San Francisco 49ers win the Super Bowl", sub: "NFL Super Bowl winner", answer: 19 },
  { id: "r002", topic: "Sports", prompt: "The Buffalo Bills win the Super Bowl", sub: "NFL Super Bowl winner", answer: 15 },
  { id: "r003", topic: "Sports", prompt: "The Chicago Bears win the Super Bowl", sub: "NFL Super Bowl winner", answer: 10 },
  { id: "r004", topic: "Sports", prompt: "The Carolina Hurricanes win the Stanley Cup", sub: "2026-27 Stanley Cup Final", answer: 17 },
  { id: "r005", topic: "Sports", prompt: "The Edmonton Oilers win the Stanley Cup", sub: "2026-27 Stanley Cup Final", answer: 11 },
  { id: "r006", topic: "Sports", prompt: "The Minnesota Wild win the Stanley Cup", sub: "2026-27 Stanley Cup Final", answer: 10 },
  { id: "r007", topic: "Sports", prompt: "Spain win the 2027 Women's World Cup", sub: "FIFA Women's World Cup 2027", answer: 31 },
  { id: "r008", topic: "Sports", prompt: "The United States win the 2027 Women's World Cup", sub: "FIFA Women's World Cup 2027", answer: 23 },
  { id: "r009", topic: "Sports", prompt: "England win the 2027 Women's World Cup", sub: "FIFA Women's World Cup 2027", answer: 12 },
  { id: "r010", topic: "Sports", prompt: "The Los Angeles Dodgers win the 2027 World Series", sub: "MLB World Series 2027", answer: 18 },
  { id: "r011", topic: "Sports", prompt: "The Milwaukee Brewers win the 2027 World Series", sub: "MLB World Series 2027", answer: 13 },
  { id: "r012", topic: "Sports", prompt: "The Chicago White Sox win the 2027 World Series", sub: "MLB World Series 2027", answer: 11 },
  { id: "r013", topic: "Sports", prompt: "Spain win the 2030 World Cup", sub: "2030 FIFA World Cup", answer: 17 },
  { id: "r014", topic: "Sports", prompt: "France win the 2030 World Cup", sub: "2030 FIFA World Cup", answer: 14 },
  { id: "r015", topic: "Sports", prompt: "England win the 2030 World Cup", sub: "2030 FIFA World Cup", answer: 9 },
  { id: "r016", topic: "Sports", prompt: "Real Madrid finish first in the Champions League league phase", sub: "UEFA Champions League", answer: 53 },
  { id: "r017", topic: "Sports", prompt: "Paris Saint-Germain finish first in the Champions League league phase", sub: "UEFA Champions League", answer: 25 },
  { id: "r018", topic: "Sports", prompt: "Barcelona finish first in the Champions League league phase", sub: "UEFA Champions League", answer: 10 },
  { id: "r019", topic: "Sports", prompt: "The San Antonio Spurs reach the NBA Cup championship game", sub: "2026 NBA Cup", answer: 74 },
  { id: "r020", topic: "Sports", prompt: "The Boston Celtics reach the NBA Cup championship game", sub: "2026 NBA Cup", answer: 60 },
  { id: "r021", topic: "Sports", prompt: "The Atlanta Hawks reach the NBA Cup championship game", sub: "2026 NBA Cup", answer: 43 },
  { id: "r022", topic: "Sports", prompt: "The Vancouver Whitecaps win the 2026 MLS Cup", sub: "MLS Cup 2026", answer: 38 },
  { id: "r023", topic: "Sports", prompt: "The New England Revolution win the 2026 MLS Cup", sub: "MLS Cup 2026", answer: 23 },
  { id: "r024", topic: "Sports", prompt: "The Montreal Canadiens reach the second round of the playoffs", sub: "NHL playoffs", answer: 54 },
  { id: "r025", topic: "Sports", prompt: "A Canadian team wins the Stanley Cup before the 2030-31 season", sub: "Stanley Cup", answer: 50 },
  { id: "r026", topic: "Sports", prompt: "Cruz Azul win Liga MX's 2026 Apertura", sub: "Liga MX", answer: 46 },
  { id: "r027", topic: "Sports", prompt: "Guadalajara win Liga MX's 2026 Apertura", sub: "Liga MX", answer: 43 },
  { id: "r028", topic: "Sports", prompt: "Team Vitality win the PGL Major in Singapore", sub: "Esports", answer: 33 },
  { id: "r029", topic: "Screen and music", prompt: "Spider-Man: Brand New Day is the highest-grossing movie of 2026", sub: "Highest-grossing movie of 2026", answer: 82 },
  { id: "r030", topic: "Screen and music", prompt: "Avengers: Doomsday is the highest-grossing movie of 2026", sub: "Highest-grossing movie of 2026", answer: 18 },
  { id: "r031", topic: "Screen and music", prompt: "Avengers: Doomsday has the biggest opening weekend of 2026", sub: "Biggest opening weekend of 2026", answer: 94 },
  { id: "r032", topic: "Screen and music", prompt: "Johnny Depp is cast in the next Pirates of the Caribbean film", sub: "Pirates of the Caribbean", answer: 81 },
  { id: "r033", topic: "Screen and music", prompt: "Robert Downey Jr. is back as Iron Man this year", sub: "Marvel", answer: 40 },
  { id: "r034", topic: "Screen and music", prompt: "Dune: Part Three scores higher than Avengers: Doomsday on Rotten Tomatoes", sub: "Dune against Avengers", answer: 84 },
  { id: "r035", topic: "Screen and music", prompt: "Half-Life 3 is announced before 2027", sub: "Video games", answer: 4 },
  { id: "r036", topic: "Screen and music", prompt: "GTA VI reaches PC after March 2027", sub: "GTA VI on PC", answer: 59 },
  { id: "r037", topic: "Screen and music", prompt: "The Elder Scrolls VI is released before 2028", sub: "Video games", answer: 6 },
  { id: "r038", topic: "Screen and music", prompt: "Beyoncé's next album is a rock album", sub: "Beyoncé's next album", answer: 68 },
  { id: "r039", topic: "Screen and music", prompt: "Frank Ocean releases a new album in 2027", sub: "Frank Ocean's next album", answer: 31 },
  { id: "r040", topic: "Screen and music", prompt: "Sabrina Carpenter plays the NFL Christmas Day halftime show", sub: "2026 NFL Christmas Day halftime show", answer: 16 },
  { id: "r041", topic: "Screen and music", prompt: "Sweden win Eurovision 2027", sub: "Eurovision 2027", answer: 8 },
  { id: "r042", topic: "Screen and music", prompt: "Italy win Eurovision 2027", sub: "Eurovision 2027", answer: 7 },
  { id: "r043", topic: "Screen and music", prompt: "The Odyssey wins the Oscar for makeup and hairstyling", sub: "Oscars 2027", answer: 32 },
  { id: "r044", topic: "Screen and music", prompt: "A new Stranger Things episode is released by March 31, 2027", sub: "Stranger Things", answer: 5 },
  { id: "r045", topic: "Screen and music", prompt: "Donald Trump goes on SNL during his second term", sub: "Saturday Night Live", answer: 14 },
  { id: "r046", topic: "Space and tech", prompt: "The United States is the next country to send humans to the Moon", sub: "Next humans on the Moon", answer: 55 },
  { id: "r047", topic: "Space and tech", prompt: "China is the next country to send humans to the Moon", sub: "Next humans on the Moon", answer: 37 },
  { id: "r048", topic: "Space and tech", prompt: "SpaceX lands something on Mars before 2030", sub: "Mars", answer: 26 },
  { id: "r049", topic: "Space and tech", prompt: "Starship carries humans to Mars before 2030", sub: "Mars", answer: 13 },
  { id: "r050", topic: "Space and tech", prompt: "A humanoid robot walks on Mars before a human does", sub: "Mars", answer: 51 },
  { id: "r051", topic: "Space and tech", prompt: "Blue Origin lands on the Moon before SpaceX", sub: "The Moon", answer: 69 },
  { id: "r052", topic: "Space and tech", prompt: "Nuclear fusion is achieved before 2030", sub: "Nuclear fusion", answer: 30 },
  { id: "r053", topic: "Space and tech", prompt: "Nuclear fusion is achieved before 2040", sub: "Nuclear fusion", answer: 61 },
  { id: "r054", topic: "Space and tech", prompt: "A useful quantum computer exists before 2030", sub: "Quantum computing", answer: 39 },
  { id: "r055", topic: "Space and tech", prompt: "A useful quantum computer exists before 2040", sub: "Quantum computing", answer: 62 },
  { id: "r056", topic: "Space and tech", prompt: "The Riemann hypothesis wins the Millennium Prize before 2030", sub: "Millennium Prize", answer: 65 },
  { id: "r057", topic: "Space and tech", prompt: "The U.S. confirms that aliens exist before January 20, 2029", sub: "Aliens", answer: 18 },
  { id: "r058", topic: "Space and tech", prompt: "A major meteor strike hits Earth before 2030", sub: "Meteor strike", answer: 48 },
  { id: "r059", topic: "Space and tech", prompt: "The AI bubble bursts in 2026", sub: "AI", answer: 22 },
  { id: "r060", topic: "Space and tech", prompt: "An AI lab announces another Millennium Prize solution by the end of 2027", sub: "AI and math", answer: 89 },
  { id: "r061", topic: "Space and tech", prompt: "Bryan Johnson dunks a basketball before 2027", sub: "Culture", answer: 12 },
  { id: "r062", topic: "Space and tech", prompt: "Lamine Yamal is one of Google's five most searched people of 2026", sub: "Google's most searched people", answer: 25 },
  { id: "r063", topic: "Space and tech", prompt: "Erling Haaland is one of Google's five most searched people of 2026", sub: "Google's most searched people", answer: 68 },
  { id: "r064", topic: "World and money", prompt: "Marine Le Pen wins the next French presidential election", sub: "French presidential election", answer: 41 },
  { id: "r065", topic: "World and money", prompt: "Finland tops the 2027 World Happiness Report", sub: "World Happiness Report 2027", answer: 92 },
  { id: "r066", topic: "World and money", prompt: "The 2028 Los Angeles Olympics run as scheduled", sub: "LA28 Olympics", answer: 90 },
  { id: "r067", topic: "World and money", prompt: "Christopher Luxon is New Zealand's prime minister after the election", sub: "New Zealand election", answer: 90 },
  { id: "r068", topic: "World and money", prompt: "The U.S. government shuts down by December 12", sub: "Government shutdown", answer: 23 },
  { id: "r069", topic: "World and money", prompt: "Donald Trump's approval rating hits 32% by June 30, 2027", sub: "Approval rating", answer: 25 },
  { id: "r070", topic: "World and money", prompt: "NVIDIA closes above $140 at the end of December", sub: "NVIDIA", answer: 49 },
  { id: "r071", topic: "World and money", prompt: "The 5-year Treasury yield dips below 4.50% before 2027", sub: "Treasury yields", answer: 21 },
  { id: "r072", topic: "World and money", prompt: "NVIDIA is worth less than $4 trillion at the end of 2026", sub: "NVIDIA's market value", answer: 85 },
  { id: "r073", topic: "World and money", prompt: "The Bank of England leaves rates alone in March", sub: "Bank of England", answer: 57 },
  { id: "r074", topic: "World and money", prompt: "TIME's Person of the Year theme is tech, AI or space", sub: "TIME Person of the Year 2026", answer: 15 },
  { id: "r075", topic: "World and money", prompt: "Coinbase runs an ad during Super Bowl LXI", sub: "Super Bowl ads", answer: 50 },
  { id: "r076", topic: "World and money", prompt: "No Trump veto is overridden by the end of 2027", sub: "Vetoes", answer: 56 },
  { id: "r077", topic: "World and money", prompt: "The Bank of Canada raises rates a quarter point in December", sub: "Bank of Canada", answer: 94 },
  { id: "r078", topic: "World and money", prompt: "Kevin Warsh is out as Fed chair by June 30, 2027", sub: "Federal Reserve", answer: 11 },
];
