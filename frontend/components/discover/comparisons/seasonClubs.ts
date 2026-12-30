import { ESPN_TEAM_IDS, espnTeamLogoUrl } from "@/lib/images";

// Exact labels emitted by discover_season_totals after validating league,
// contract code and market title. A city alone cannot distinguish LA's clubs.
const nba = new Map([
  ["Atlanta", "Atlanta Hawks"],
  ["Brooklyn", "Brooklyn Nets"],
  ["Boston", "Boston Celtics"],
  ["Charlotte", "Charlotte Hornets"],
  ["Chicago", "Chicago Bulls"],
  ["Cleveland", "Cleveland Cavaliers"],
  ["Dallas", "Dallas Mavericks"],
  ["Denver", "Denver Nuggets"],
  ["Detroit", "Detroit Pistons"],
  ["Golden State", "Golden State Warriors"],
  ["Houston", "Houston Rockets"],
  ["Indiana", "Indiana Pacers"],
  ["Los Angeles C", "Los Angeles Clippers"],
  ["Los Angeles L", "Los Angeles Lakers"],
  ["Memphis", "Memphis Grizzlies"],
  ["Miami", "Miami Heat"],
  ["Milwaukee", "Milwaukee Bucks"],
  ["Minnesota", "Minnesota Timberwolves"],
  ["New Orleans", "New Orleans Pelicans"],
  ["New York", "New York Knicks"],
  ["Oklahoma City", "Oklahoma City Thunder"],
  ["Orlando", "Orlando Magic"],
  ["Philadelphia", "Philadelphia 76ers"],
  ["Phoenix", "Phoenix Suns"],
  ["Portland", "Portland Trail Blazers"],
  ["Sacramento", "Sacramento Kings"],
  ["San Antonio", "San Antonio Spurs"],
  ["Toronto", "Toronto Raptors"],
  ["Utah", "Utah Jazz"],
  ["Washington", "Washington Wizards"],
]);

const nhl = new Map([
  ["Ducks", "Anaheim Ducks"],
  ["Bruins", "Boston Bruins"],
  ["Sabres", "Buffalo Sabres"],
  ["Hurricanes", "Carolina Hurricanes"],
  ["Blue Jackets", "Columbus Blue Jackets"],
  ["Flames", "Calgary Flames"],
  ["Blackhawks", "Chicago Blackhawks"],
  ["Avalanche", "Colorado Avalanche"],
  ["Stars", "Dallas Stars"],
  ["Red Wings", "Detroit Red Wings"],
  ["Oilers", "Edmonton Oilers"],
  ["Wild", "Minnesota Wild"],
  ["Canadiens", "Montreal Canadiens"],
  ["Devils", "New Jersey Devils"],
  ["Predators", "Nashville Predators"],
  ["Rangers", "New York Rangers"],
  ["Kraken", "Seattle Kraken"],
  ["Sharks", "San Jose Sharks"],
  ["Lightning", "Tampa Bay Lightning"],
  ["Maple Leafs", "Toronto Maple Leafs"],
  ["Mammoth", "Utah Mammoth"],
  ["Golden Knights", "Vegas Golden Knights"],
  ["Capitals", "Washington Capitals"],
]);

export function seasonClub(measure: "nba_wins" | "nhl_points", label: string) {
  if (measure !== "nba_wins" && measure !== "nhl_points") return null;
  const league = measure === "nba_wins" ? "nba" : "nhl";
  const name = (league === "nba" ? nba : nhl).get(label);
  if (!name) return null;
  const team = ESPN_TEAM_IDS[name.toLowerCase()];
  if (team?.sport !== league || !/^\d+$/.test(team.id)) return null;
  return { name, logo: espnTeamLogoUrl(team.id, league) };
}
