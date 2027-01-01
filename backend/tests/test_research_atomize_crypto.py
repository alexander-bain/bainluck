"""Crypto stays out of the research loop, and a hockey club is not crypto.

The atomizer used to read the word "avalanche" as the coin, so every Colorado Avalanche
market was set aside. Several coin names are also a club, a country's code, a person or a
plain word. This file is the table of what each of them is read as, in which wording and
under which catalog category. People and products in it are made up.
"""

from __future__ import annotations

import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.research_loop.atomize import _SPORT_CATEGORIES, _is_crypto, atomize_catalog  # noqa: E402
from tools.research_loop.club_codes import CLUB_CODES, halves  # noqa: E402

# What the catalog may say about a market that is not crypto. Each title is read under all of
# them, as `category` and as `llm_sport_category`.
SPORT = ["sports", "hockey", "basketball", "soccer", "tennis", "golf", "olympics"]
PLAIN = [None, "", "other", "championship", "economics", "tech", "politics", "entertainment"]
ANY = [*PLAIN, *SPORT, "weather"]
NO_SNOW = [*PLAIN, *SPORT]  # in a weather market an avalanche is snow

# The pattern this file replaces, to show what was read as crypto before.
OLD = re.compile(
    r"\b(?:bitcoin|btc|ethereum|eth|solana|sol|dogecoin|doge|xrp|ripple|"
    r"crypto(?:currency|currencies)?|memecoin|meme\s+coin|altcoin|cardano|"
    r"ada|bnb|avalanche|avax|litecoin|ltc|shiba(?:\s+inu)?|pepe|stablecoin|"
    r"defi|tether|usdt|usdc|chainlink|polygon|matic|uniswap|satoshi|halving|"
    r"web3|nft|nfts|bonk|sui|toncoin)\b",
    re.IGNORECASE,
)


def reads(title, categories):
    """How the title is read under each category, in either catalog column."""
    return {_is_crypto(title, c, None) for c in categories} | {_is_crypto(title, None, c) for c in categories}


def is_crypto(title, categories=ANY):
    assert reads(title, categories) == {True}, title
    return True


def is_not(title, categories=ANY):
    assert reads(title, categories) == {False}, title
    return True


# --- The Colorado Avalanche -------------------------------------------------------------

CLUB_BY_NAME = [
    "Colorado Avalanche",
    "Will the Colorado Avalanche win the Stanley Cup?",
    "Will Colorado Avalanche win the 2030-31 Stanley Cup® Finals?",
    "Will the Colorado Avalanche be named the 2030-31 NHL champion?",
    "Will the Colorado Avalanche win the Western Conference Finals?",
    "Colorado Avalanche vs Dallas Stars",
    "COLORADO AVALANCHE TO WIN THE CENTRAL DIVISION?",
    "Will the Colorado Avalanche sign a defenseman for more than $9 million a year?",
    "Will the Colorado Avalanche raise ticket prices?",
]
CLUB_BY_NICKNAME_WITH_A_LEAGUE = [
    "Will the Avalanche make the playoffs?",
    "Will the Avalanche win the Stanley Cup?",
    "Avalanche to win the Western Conference?",
    "Will the Avalanche have the best record in the NHL?",
]
NICKNAME_BESIDE_ANOTHER_NHL_CLUB = [
    "Avalanche vs Stars", "Avalanche at Wild", "Will the Avalanche finish above the Golden Knights?",
    "Will the Avalanche outscore the Maple Leafs this season?", "Blues at Avalanche",
]
NICKNAME_ALONE = [
    "Will Avalanche gain 20 percent this quarter?", "Will Avalanche double this year?",
    "Avalanche", "Will the Avalanche win on Tuesday?", "Will the Avalanche score first?", "Avalanche at Kraken",
    "Avalanche vs Lightning", "Will Avalanche go wild this year?", "Will Avalanche join the stars of the year?",
]
THE_COIN = [
    "Avalanche (AVAX)",
    "AVAX",
    "Will Avalanche (AVAX) close above $40?",
    "Will AVAX close above 40 on Friday?",
    "Will Avalanche be above $40 on Friday?",
    "Avalanche price on Friday?",
    "Will the Avalanche token be listed on Coinbase?",
    "Will Avalanche reach a new all-time high?",
    "Will Avalanche staking pass 300 million coins?",
    "Avalanche Up or Down today?",
    "Will an Avalanche ETF be approved?",
    "Will Avalanche be delisted?",
    "Will Avalanche be listed on Kraken?",
]
MIXED = [
    "Will Avalanche be above $40 the night the Colorado Avalanche open the NHL season?",
    "Will the Colorado Avalanche accept AVAX for tickets?",
    "Will the Colorado Avalanche sign a crypto sponsor?",
    "Will the Avalanche beat the Kraken before Avalanche (AVAX) tops $50?",
    "Will the Colorado Avalanche put a Bitcoin logo on their helmets?",
    "Colorado Avalanche NFT drop before the Stanley Cup?",
    "Will the Avalanche token pass the Colorado Avalanche in searches?",
    # Two coins in one title. The rules categorizer files these under hockey too.
    "Will Avalanche outperform Solana this month?",
    "Avalanche or Polygon: which gains more in the NHL playoffs week?",
]


@pytest.mark.parametrize("title", CLUB_BY_NAME)
def test_the_colorado_avalanche_is_a_hockey_club_under_every_category(title):
    assert OLD.search(title)  # every one of these was set aside as crypto
    assert is_not(title)


@pytest.mark.parametrize("title", CLUB_BY_NICKNAME_WITH_A_LEAGUE)
def test_the_nickname_is_the_club_when_the_title_names_a_league_or_a_cup(title):
    assert is_not(title)


@pytest.mark.parametrize("title", NICKNAME_BESIDE_ANOTHER_NHL_CLUB)
def test_the_nickname_is_the_club_beside_another_nhl_club(title):
    assert is_not(title)


@pytest.mark.parametrize("title", NICKNAME_ALONE)
def test_the_nickname_alone_stays_out_even_when_the_catalog_says_hockey(title):
    """The catalog's hockey comes from rules that read this very word. It is no second opinion.

    Kraken and Lightning do not count as the other club: one is an exchange and one a network.
    """
    assert is_crypto(title, NO_SNOW)


@pytest.mark.parametrize("title", THE_COIN + MIXED)
def test_the_coin_is_crypto_under_every_category_and_in_mixed_wording(title):
    # The rules categorizer files "Avalanche above $40" under hockey, so a sport category
    # must not let a coin through.
    assert is_crypto(title)


@pytest.mark.parametrize("title", CLUB_BY_NAME + CLUB_BY_NICKNAME_WITH_A_LEAGUE + NICKNAME_BESIDE_ANOTHER_NHL_CLUB + NICKNAME_ALONE + THE_COIN + MIXED)
@pytest.mark.parametrize("column", [0, 1])
def test_a_market_the_catalog_calls_crypto_is_crypto(title, column):
    for said in ("crypto", "Crypto", " CRYPTO "):
        assert _is_crypto(title, *((said, "hockey") if column == 0 else ("championship", said)))


# --- Other clubs whose nickname is a coin, an exchange or a network ------------------------

SIBLINGS = [
    ("Seattle Kraken", "Kraken", "Stanley Cup"),
    ("Tampa Bay Lightning", "Lightning", "Stanley Cup"),
    ("Orlando Magic", "Magic", "NBA Finals"),
    ("Utah Jazz", "Jazz", "NBA Finals"),
    ("Miami Heat", "Heat", "NBA Finals"),
    ("LA Galaxy", "Galaxy", "MLS Cup"),
    ("New York Cosmos", "Cosmos", "league title"),
]


@pytest.mark.parametrize("club, nickname, cup", SIBLINGS)
def test_a_sibling_club_is_never_crypto_in_its_own_wording(club, nickname, cup):
    for title in (
        club,
        nickname,
        f"Will the {club} win the {cup}?",
        f"Will the {nickname} win on Tuesday?",
        f"{nickname} vs Rovers",
        f"Will the {club} payroll pass $200 million?",
        f"Will the {nickname} trade their first-round pick?",
        f"Will the {nickname} win the coin toss?",
    ):
        assert is_not(title), title


@pytest.mark.parametrize("title", [
    "Will Kraken list a new token?",  # the rules categorizer files this under hockey
    "Will the Kraken token airdrop happen in June?",
    "Will Kraken add staking for its customers?",
    "Will Stellar (XLM) close above $1?",
    "Stellar (XLM)",
    "Will Cosmos (ATOM) hit $20?",
    "Will Magic (MAGIC) double this year?",
    "Will Lightning Network capacity pass 6,000 BTC?",
    "Will Lightning Network capacity grow this year?",
    "Will Galaxy launch its own blockchain?",
    "Will Genesis coins be returned to creditors?",
    "Will the Miami Heat mint an NFT?",
    "Will the Utah Jazz accept Bitcoin?",
    "Will the Seattle Kraken sign a crypto exchange as a sponsor?",
    "Will the Orlando Magic launch a fan token?",
])
def test_the_same_names_in_a_coins_wording_are_crypto(title):
    assert is_crypto(title)


@pytest.mark.parametrize("title", [
    "Will Dana Pell win the Genesis Invitational?",
    "Will the Genesis GV90 go on sale this year?",
    "Will Stellar Blade 2 be announced?",
    "Will the Samsung Galaxy S40 have a bigger battery?",
    "Will Cosmos return for a third season?",
    "Will the Kraken roller coaster reopen?",
    "Will lightning delay the final round?",
    "Will Magic Mike 4 be announced?",
])
def test_a_sometimes_coin_name_with_no_coin_word_is_not_crypto(title):
    assert not OLD.search(title)  # the old pattern did not have these words either
    assert is_not(title)


# --- Coin names that are also a person or a plain word ------------------------------------------

@pytest.mark.parametrize("title, sport_sign", [
    ("Will Solana Ferri win Wimbledon?", True),
    ("Will Solana Ferri reach the quarterfinal?", False),
    ("Will Pepe Marlow score in the Champions League final?", True),
    ("Will Pepe Marlow score on Saturday?", False),
    ("Will Satoshi Kurata win a PGA event?", True),
    ("Will Satoshi Kurata make the cut?", False),
    ("Will Bonk Tarn win the UFC title?", True),
])
def test_a_players_name_is_not_a_coin_in_sport(title, sport_sign):
    assert OLD.search(title)
    assert is_not(title, SPORT)
    assert reads(title, PLAIN) == {not sport_sign}  # with no sport named it stays out


@pytest.mark.parametrize("title", [
    "Solana", "Will Solana flip its rival this year?", "Solana (SOL)", "Will Solana (SOL) hit $300?", "Will Solana be above $300?",
    "Pepe (PEPE)", "Will Pepe pass a $10 billion market cap?", "Polygon", "Will Polygon (POL) double?", "Polygon (MATIC)",
    "Will Polygon outperform Sui this year?", "Ripple", "Will Ripple win its appeal?", "Tether", "Will Tether depeg?",
    "Shiba Inu", "Shiba Inu (SHIB)", "Bonk (BONK)", "Will Bonk be listed on Robinhood?", "Will Satoshi move any coins?",
    "Will the next halving come before May?", "Doge", "Doge (DOGE)", "Will DOGE cut spending?", "Will DOGE hit $1?",
])
def test_a_coin_name_with_nothing_to_clear_it_is_crypto(title):
    assert OLD.search(title)
    assert is_crypto(title, PLAIN)


@pytest.mark.parametrize("title", [
    "Solana (SOL)", "Will Solana (SOL) hit $300?", "Pepe (PEPE)", "Sui (SUI)", "Polygon (POL)", "Shiba Inu (SHIB)", "Bonk (BONK)",
    "Doge (DOGE)", "Will Pepe pass a $10 billion market cap?", "Will Solana be above $300?", "Solana price on Friday?",
])
def test_a_coin_with_its_ticker_or_a_price_is_crypto_even_under_a_sport_category(title):
    assert is_crypto(title)


@pytest.mark.parametrize("title", [
    "Will an avalanche close Teton Pass this winter?",
    "Will avalanche deaths in the Alps pass 100 this season?",
    "Will an avalanche warning be issued for Tarn Valley?",
    "Will the Department of Government Efficiency (DOGE) lose in court?",
    "Will DOGE, the Department of Government Efficiency, cut $100 billion?",
    "Will the Doge of Venice exhibition open on time?",
    "Will the strike have a ripple effect on ports?",
    "Will Congress pass a bill halving the deficit?",
    "Will the court call the case sui generis?",
    "Will the Costa del Sol record 40 degrees?",
    "Will Sol de Marlow win promotion?",
    "Will ETH Zurich top the ranking?",
    "Will Solana Beach vote for the measure?",
    "Will a Shiba Inu win best in show?",
    "Will a shiba be the most popular dog breed?",
])
def test_a_plain_use_of_the_word_is_not_crypto(title):
    assert OLD.search(title)
    assert is_not(title)


@pytest.mark.parametrize("title", [
    "Will hotel prices on the Costa del Sol pass $300 a night?",
    "Will Sol de Marlow sell its stadium for more than $50 million?",
    "Will the court call the token sale sui generis?",
    "Will the strike have a ripple effect on prices?",
    "Will ETH Zurich raise its prices?",
    "Will Solana Beach approve a $40 million bond?",
])
def test_a_plain_name_stays_plain_beside_a_price(title):
    assert is_not(title)


def test_a_price_decides_where_only_the_other_words_said_it_was_plain():
    """Strict on purpose: the dog, the bare nickname and the initials are each a coin beside a price."""
    assert is_crypto("Will a Shiba Inu win best in show and the $50,000 prize?")
    assert is_crypto("Will the Avalanche payroll pass $90 million?")
    assert is_crypto("Will the Avalanche raise ticket prices?")
    assert is_not("Will the Colorado Avalanche payroll pass $90 million?")


def test_a_small_ticker_beside_a_players_name_is_still_a_word():
    assert is_not("Will Pepe Marlow pass Sol Tarn in goals?", SPORT)
    assert is_crypto("Will Pepe Marlow pass SOL in goals?")


def test_the_same_nickname_twice_is_still_one_club():
    assert is_not("Will the Avalanche break the Avalanche record for NHL wins?")
    assert is_not("Will Pepe Marlow pass Pepe Tarn in goals?", SPORT)


def test_the_departments_full_name_does_not_clear_a_coin():
    assert is_crypto("Will DOGE cut government spending?", PLAIN)  # the word alone is not the name
    assert is_crypto("Will the Department of Government Efficiency hold Dogecoin?")
    assert is_crypto("Will the Department of Government Efficiency (DOGE) pay staff in Solana?", PLAIN)
    assert is_crypto("Will DOGE cut $100 billion?", PLAIN)  # the initials alone do not say which


def test_snow_is_also_what_a_weather_market_means():
    assert is_not("Will the avalanche risk reach level 4 in Tarn Valley?", ["weather"])
    assert is_crypto("Will the avalanche risk reach level 4 in Tarn Valley?", PLAIN)
    assert is_crypto("Will Avalanche be above $40 this winter?", ["weather"])
    assert is_crypto("Will an Avalanche ETF be approved?") and is_crypto("Will an Avalanche upgrade ship?", PLAIN)
    assert is_crypto("Avalanche deaths", PLAIN)  # a capital at the start of a title says nothing


# --- Tickers that are also a word, a name or a country's code -------------------------------

@pytest.mark.parametrize("title", [
    "Will Marco Feld (SUI) win the downhill?", "SUI vs ITA", "Will SUI win a medal in curling?", "ETH to win the most distance medals?",
    "SOL vs FIJ", "Will ADA reach the final?",
])
def test_a_ticker_in_capitals_is_a_countrys_code_in_sport_and_a_coin_elsewhere(title):
    assert OLD.search(title)
    assert is_not(title, SPORT)
    assert is_crypto(title, PLAIN)


@pytest.mark.parametrize("title", [
    "Will the Sol 3 headset ship by spring?", "Will Sol Marlow win the seat?", "Will El Sol reopen this year?",
    "Will Ada Pell win the Booker Prize?", "Will Ada Pell Day trend?", "Will Sui Lan win the election?", "Will Eth Marlow resign?",
    "will the sol 3 headset ship by spring?",
])
def test_the_same_letters_as_a_word_or_a_name_are_not_a_ticker(title):
    assert OLD.search(title)
    assert is_not(title)


@pytest.mark.parametrize("title", [
    "SOL", "ETH", "ADA", "SUI", "Will SOL close above 300?", "Will ETH flip its rival?", "ADA above 2 on Friday?",
    "will sol hit $300?", "Will Sol price pass 300?", "Will Ada be listed on Robinhood?", "Will the Sui token unlock on time?",
    "Eth (ETH) up or down?",
])
def test_a_ticker_in_capitals_or_beside_a_coins_wording_is_crypto(title):
    assert is_crypto(title, PLAIN)


def test_a_bracket_after_a_name_is_a_ticker_only_when_it_is_that_coins_own():
    assert is_not("Will Pepe Marlow (POR) score?", SPORT)
    assert is_not("Will Solana Ferri (ARG) win Wimbledon?")
    assert is_not("Will the Avalanche (NHL) win the Stanley Cup?")
    assert is_crypto("Pepe (PEPE)") and is_crypto("Will Solana (SOL) win the week?") and is_crypto("Solana ($SOL)")
    assert is_crypto("solana (SOL)") and is_crypto("SHIBA INU (SHIB)")
    assert is_not("Will Stellar (xlm) Records sign her?") and is_not("Will Magic (ORL) win?", SPORT)


# --- Words that name nothing but crypto ---------------------------------------------------------

CRYPTO_ONLY = [
    "bitcoin", "btc", "ethereum", "dogecoin", "xrp", "crypto", "cryptocurrency", "cryptocurrencies", "memecoin", "meme coin",
    "altcoin", "cardano", "bnb", "avax", "litecoin", "ltc", "stablecoin", "defi", "usdt", "usdc", "chainlink", "matic", "uniswap",
    "web3", "nft", "nfts", "toncoin", "lightning network",
]


@pytest.mark.parametrize("word", CRYPTO_ONLY)
def test_a_crypto_only_word_is_crypto_in_any_case_beside_any_club(word):
    for spelled in (word, word.upper(), word.title()):
        for title in (spelled, f"Will {spelled} double?", *(f"{sports} {spelled}" for sports in CLUB_BY_NAME), f"Will the Orlando Magic accept {spelled}?"):
            assert is_crypto(title), title
    assert is_not(f"Will x{word} double?") and is_not(f"Will {word}x double?")  # a whole word only


OLD_WORDS = [
    "bitcoin", "btc", "ethereum", "eth", "solana", "sol", "dogecoin", "doge", "xrp", "ripple", "crypto", "cryptocurrency",
    "cryptocurrencies", "memecoin", "meme coin", "altcoin", "cardano", "ada", "bnb", "avalanche", "avax", "litecoin", "ltc",
    "shiba", "shiba inu", "pepe", "stablecoin", "defi", "tether", "usdt", "usdc", "chainlink", "polygon", "matic", "uniswap",
    "satoshi", "halving", "web3", "nft", "nfts", "bonk", "sui", "toncoin",
]


def test_every_word_the_old_pattern_had_is_still_read():
    """Each old word alone, with no category, is still crypto. The four tickers are, in capitals."""
    assert all(OLD.fullmatch(word) for word in OLD_WORDS) and len(set(OLD_WORDS)) == 43
    assert {word for word in OLD_WORDS if not _is_crypto(word)} == {"sol", "eth", "ada", "sui"}
    assert all(_is_crypto(word.upper()) for word in OLD_WORDS)
    assert all(_is_crypto(f"Will {word.title()} be above $5 on Friday?", None, "hockey") for word in OLD_WORDS)


def test_nothing_is_newly_read_as_crypto_except_a_sometimes_coin_beside_a_coin_word():
    titles = [
        *CLUB_BY_NAME, *CLUB_BY_NICKNAME_WITH_A_LEAGUE, *NICKNAME_ALONE, *THE_COIN, *MIXED,
        *(f"Will the {club} win the {cup}?" for club, _, cup in SIBLINGS),
        "Will ground beef exceed $5 per pound?", "Will the Fed cut rates in June?", "Will a coin toss decide the election?",
        "Will the token economy bill pass?", "Will the blockchain bill pass?", "Will Tarn Labs list on an exchange?",
    ]
    for title in titles:
        for category in ANY:
            if _is_crypto(title, None, category):
                assert OLD.search(title), title
    assert not OLD.search("Will Kraken list a new token?") and _is_crypto("Will Kraken list a new token?")


# --- Every club on the list ---------------------------------------------------------------------

@pytest.mark.parametrize("league", sorted(CLUB_CODES))
def test_no_listed_club_is_crypto_by_name_nickname_or_code(league):
    codes = CLUB_CODES[league]
    clubs = sorted(set(codes.values()))
    seen = 0
    for code, club in codes.items():
        nickname = halves(club)[1]
        other = next(c for c in clubs if c != club)
        for title in (
            club,
            f"Will the {club} win the {league.upper()} title?",
            f"Will the {nickname} win the {league.upper()} title?",
            f"Will {code} beat {other}?",
            f"{club} vs {other}",
            f"Will the {club} sign a player for more than $30 million?",
        ):
            assert is_not(title, SPORT), title
            assert not _is_crypto(title, None, league) or league not in _SPORT_CATEGORIES
            seen += 1
        assert is_not(club) and is_not(f"Will the {nickname} win the {league.upper()} title?")
        assert is_crypto(f"Will the {club} accept Bitcoin?") and _is_crypto(club, "crypto", None)
    assert seen >= 6 * 30
    # The one listed club the old pattern took for a coin.
    assert [c for c in clubs if OLD.search(c)] == (["Colorado Avalanche"] if league == "nhl" else [])


# --- The sport categories are the catalog's own ---------------------------------------------------

def test_every_category_the_categorizer_gives_is_a_sport_or_named_here_as_not_one():
    from app.utils.futures_categorization import SPORT_PATTERNS

    given = {category for _, category in SPORT_PATTERNS}
    not_sport = {"crypto", "culture", "economics", "entertainment", "geopolitics", "health", "legal", "politics", "tech", "weather"}
    assert given - not_sport <= _SPORT_CATEGORIES, sorted(given - not_sport - _SPORT_CATEGORIES)
    assert not_sport.isdisjoint(_SPORT_CATEGORIES) and "other" not in _SPORT_CATEGORIES
    assert {"hockey", "basketball", "soccer", "sports"} <= _SPORT_CATEGORIES <= given | {"sports", "athletics", "snooker"}


COIN_SIGNS = [
    "$5", "$ 5", "€5", "£5", "5 USD", "price", "prices", "priced", "token", "tokens", "coin", "coins", "blockchain", "blockchains",
    "on-chain", "onchain", "mainnet", "testnet", "airdrop", "airdrops", "staking", "staked", "market cap", "all-time high",
    "all time high", "new high", "new highs", "ETF", "ETFs", "TVL", "validator", "validators", "hard fork", "depeg", "depegged",
    "up or down", "Coinbase", "Binance", "Bybit", "OKX", "Upbit", "Robinhood", "listing", "delist", "delisted",
    "dollar", "dollars", "cent", "cents", "listed on", "lists on", "list by", "trade above", "trading below", "traded at",
    "closes over", "closing near", "settle higher", "settled lower",
]
SPORT_SIGNS = [
    "NHL", "NBA", "NFL", "MLB", "MLS", "WNBA", "NWSL", "NCAA", "Stanley Cup", "Super Bowl", "World Series", "playoff", "playoffs",
    "postseason", "Western Conference", "Eastern Conference", "Premier League", "Champions League", "La Liga", "LaLiga", "Serie A",
    "Bundesliga", "Ligue 1", "World Cup", "Olympic", "Olympics", "Wimbledon", "Roland Garros", "US Open", "French Open",
    "Australian Open", "ATP", "WTA", "Grand Slam", "UFC", "PGA", "Formula 1", "Formula One", "F1", "Grand Prix",
]


@pytest.mark.parametrize("sign", COIN_SIGNS)
def test_each_sign_of_a_coins_market_keeps_a_coin_out_even_under_a_sport_category(sign):
    for coin in ("Avalanche", "Solana", "Pepe", "sol"):
        assert is_crypto(f"Will {coin} and {sign} make news in June?"), (coin, sign)
    for plain in ("Will Pepe Marlow make news in June?", "Will SUI make news in June?"):
        assert is_not(plain, SPORT)  # the sign is what decided
    assert is_not("Will the Avalanche and the Stars make news in June?")
    assert is_crypto(f"Will the Avalanche and the Stars and {sign} make news in June?")
    assert is_not(f"Will the Colorado Avalanche and {sign} make news in June?")  # the club by name has no coin in it
    assert is_not(f"Will the Fed and {sign} make news in June?")  # and a sign alone is not crypto


@pytest.mark.parametrize("sign", SPORT_SIGNS)
def test_each_league_or_competition_in_a_title_makes_a_nickname_or_a_name_plain(sign):
    for word in ("the Avalanche", "Solana Ferri", "Pepe Marlow", "SUI"):
        assert is_not(f"Will {word} win in the {sign} this year?"), (word, sign)
        assert is_crypto(f"Will {word} win this year?", PLAIN)  # the sign is what decided
    assert is_crypto("Will the Avalanche win this year?", NO_SNOW)  # under hockey too
    assert is_crypto(f"Will Avalanche hit $40 before the {sign} ends?")  # it never clears a coin's wording
    assert is_crypto(f"Will the {sign} accept Bitcoin?")


@pytest.mark.parametrize("word", ["tokens", "token", "coins", "coin", "blockchain", "blockchains", "on-chain", "onchain", "mainnet", "airdrop", "airdrops", "staking"])
@pytest.mark.parametrize("name", ["Kraken", "Lightning", "Magic", "Galaxy", "Cosmos", "Genesis", "Stellar"])
def test_a_sometimes_coin_is_crypto_beside_each_coin_word_and_not_beside_a_price(name, word):
    assert is_crypto(f"Will {name} and {word} make news in June?")
    for plain in ("$5", "price", "ETF", "Coinbase", "listing", "market cap", "all-time high"):
        assert is_not(f"Will {name} and {plain} make news in June?"), plain
    assert is_not(f"Will the Jazz and {word} make news in June?") and is_not(f"Will the Heat and {word} make news in June?")


COINS = ["Avalanche", "Solana", "Doge", "Ripple", "Pepe", "Polygon", "Tether", "Bonk", "Shiba Inu", "SOL", "ETH", "ADA", "SUI"]
COIN_SHAPES = [
    "Will {} be above $5 on Friday?", "{} price on Friday?", "{} Up or Down today?", "Will {} hit $5 this year?",
    "What price will {} hit in June?", "Will {} reach a new all-time high?", "Will {} be listed on Coinbase?",
    "Will a {} ETF be approved?", "Will {} pass a $10 billion market cap?", "Will the {} token unlock on time?",
]


def test_a_coins_market_stays_out_under_whatever_the_rules_categorizer_calls_it():
    """The catalog's category comes from rules that read "Avalanche" as hockey. It must not clear a coin."""
    from app.utils.futures_categorization import categorize_by_rules

    called = set()
    for coin in COINS:
        for shape in COIN_SHAPES:
            title = shape.format(coin)
            category = categorize_by_rules(title)
            called.add(category)
            assert _is_crypto(title, None, category) and _is_crypto(title, category, None), (title, category)
    assert "hockey" in called  # the case this guards
    # The rules read the bare word as hockey whatever the rest says, so their answer clears nothing.
    for title in NICKNAME_ALONE:
        assert categorize_by_rules(title) == "hockey" and _is_crypto(title, None, "hockey")


# The Checker's cases at 7906504e84: a coin beside another coin's ticker, and a price in words.
COMPARISONS = [
    "Will {a} outperform {b} this quarter?", "{a} or {b}: which has the better quarter?", "Will {b} beat {a} on quarterly performance?",
    "{a} vs {b} quarterly return", "Will {a} gain more than {b} this year?", "Which will have the better quarter, {b} or {a}?",
]
IN_WORDS = [
    "Will {a} trade above forty dollars this quarter?", "Will {a} close above forty dollars?", "Will {a} fall below fifty cents?",
    "Will {a} trade above forty this quarter?", "Will {a} close below forty this week?", "Will {a} settle higher this quarter?",
    "Will {a} be worth forty dollars by June?",
]


def _four_ways(title):
    """The rules' own category in either column, in both, and beside "other" in the first."""
    from app.utils.futures_categorization import categorize_by_rules

    said = categorize_by_rules(title)
    return said, [_is_crypto(title, said, None), _is_crypto(title, None, said), _is_crypto(title, said, said), _is_crypto(title, "other", said)]


@pytest.mark.parametrize("name", ["Avalanche", "Solana", "Pepe", "Polygon", "Ripple", "Doge", "Tether", "Bonk", "Shiba Inu", "Satoshi"])
def test_a_coin_beside_another_coins_ticker_is_crypto_whatever_the_rules_call_it(name):
    hockey = 0
    for ticker in ("SOL", "ETH", "ADA", "SUI"):
        for shape in COMPARISONS:
            said, read = _four_ways(shape.format(a=name, b=ticker))
            assert read == [True] * 4, (shape.format(a=name, b=ticker), said)
            hockey += said == "hockey"
    for other in ("Solana", "Polygon", "Pepe", "Avalanche"):
        if other != name:
            assert _four_ways(COMPARISONS[0].format(a=name, b=other))[1] == [True] * 4
    assert (hockey >= 12) is (name == "Avalanche") and (hockey == 0) is (name != "Avalanche")  # hockey to the rules


@pytest.mark.parametrize("shape", IN_WORDS)
def test_a_price_in_words_is_a_coins_wording(shape):
    for name in ("Avalanche", "Solana", "Pepe", "SOL", "sol"):
        said, read = _four_ways(shape.format(a=name))
        assert read == [True] * 4, (shape.format(a=name), said)
    assert is_not(shape.format(a="the Colorado Avalanche"))  # the club by name has no coin in it


def test_a_code_in_brackets_after_a_name_is_a_country_and_a_loose_one_is_a_ticker():
    assert is_not("Will Pepe Marlow (SUI) score on Saturday?", SPORT)
    assert is_not("Will Solana Ferri ( SUI ) reach the final?", SPORT)
    assert is_crypto("Will Pepe Marlow score in SUI vs ITA?")  # strict: a coin's name beside a loose ticker
    assert is_crypto("Will Pepe (SUI) pass SOL?") and is_crypto("Avalanche (SOL) or ETH?")
    assert is_crypto("Will Pepe Marlow score (SUI vs ITA)?")  # only a code alone in its brackets is a country
    assert is_not("SUI vs ETH", SPORT) and is_not("Will SUI beat SOL?", SPORT)  # two codes and no coin's name: countries
    assert is_crypto("SUI vs ETH", PLAIN)


def test_the_club_controls_still_come_through_under_the_rules_own_category():
    for title in CLUB_BY_NAME + CLUB_BY_NICKNAME_WITH_A_LEAGUE + NICKNAME_BESIDE_ANOTHER_NHL_CLUB:
        said, read = _four_ways(title)
        assert read == [False] * 4 and said != "crypto", (title, said)


# --- Through the atomizer ------------------------------------------------------------------------

def _atoms(tmp_path, markets):
    """markets: (title, category, llm_sport_category, [(option, price), ...])."""
    catalog, out = tmp_path / "catalog.sqlite", tmp_path / "atoms.sqlite"
    with closing(sqlite3.connect(catalog)) as conn, conn:
        conn.execute(
            "CREATE TABLE markets (market_id INTEGER, source TEXT, market_external_id TEXT, market_title TEXT, category TEXT,"
            " llm_sport_category TEXT, market_type TEXT, group_id TEXT, mutually_exclusive INTEGER, event_linked INTEGER,"
            " status TEXT, resolution_date TEXT, volume_24h REAL)"
        )
        conn.execute("CREATE TABLE outcomes (market_id INTEGER, outcome_external_id TEXT, outcome_title TEXT, raw_probability REAL)")
        for n, (title, category, llm, options) in enumerate(markets):
            field = options[0][0] != "Yes"
            conn.execute(
                "INSERT INTO markets VALUES (?,'fixture',?,?,?,?,?,NULL,?,0,'open',NULL,100)",
                (n, f"m{n}", title, category, llm, "field" if field else "binary", int(field)),
            )
            conn.executemany("INSERT INTO outcomes VALUES (?,?,?,?)", [(n, f"o{n}-{i}", name, p) for i, (name, p) in enumerate(options)])
    atomize_catalog(catalog, out)
    with closing(sqlite3.connect(out)) as conn:
        rows = conn.execute(
            "SELECT canonical_proposition, atom_kind, is_crypto, book_valid, book_invalid_reason, old_1450_eligible"
            " FROM market_atoms ORDER BY atom_id"
        ).fetchall()
    return {row[0]: row[1:] for row in rows}


YES_NO = [("Yes", 0.32), ("No", 0.68)]
SKATERS = [("Tarn Kessler", 0.40), ("Milo Verrin", 0.35), ("Dag Holloway", 0.25)]


def test_an_avalanche_market_comes_through_the_atomizer_and_the_coin_does_not(tmp_path):
    atoms = _atoms(tmp_path, [
        ("Will the Colorado Avalanche win the Stanley Cup?", "championship", "hockey", YES_NO),
        ("Will the Colorado Avalanche win the Central Division?", None, None, YES_NO),
        ("Which Avalanche skater will lead the NHL in goals?", "prop", "hockey", SKATERS),
        ("Who will lead the Colorado Avalanche in points?", "other", "other", SKATERS),
        ("Will Avalanche (AVAX) close above $40?", "championship", "hockey", YES_NO),
        ("Will Avalanche be above $40 on Friday?", "championship", "hockey", YES_NO),
        ("Will the Colorado Avalanche accept AVAX for tickets?", "championship", "hockey", YES_NO),
        ("Which Avalanche token will gain the most?", "prop", "hockey", SKATERS),
        ("Will the Avalanche win on Tuesday?", "other", "other", YES_NO),
        ("Will the Avalanche win on Friday?", "championship", "hockey", YES_NO),
        ("Will Avalanche outperform SOL this quarter?", "championship", "hockey", YES_NO),
        ("Will Avalanche trade above forty dollars this quarter?", "hockey", None, YES_NO),
        ("Avalanche vs Stars", "championship", "hockey", YES_NO),
        ("Will the Colorado Avalanche win the Presidents' Trophy?", "crypto", "hockey", YES_NO),
        ("Will the Seattle Kraken make the playoffs?", "championship", "hockey", YES_NO),
        ("Will Kraken list a new token?", "championship", "hockey", YES_NO),
    ])
    good = (0, 1, None)
    crypto = (1, 0, "crypto")
    assert atoms["Will the Colorado Avalanche win the Stanley Cup?"] == ("binary_market", *good, 1)
    assert atoms["Will the Colorado Avalanche win the Central Division?"] == ("binary_market", *good, 1)
    assert atoms["Will the Seattle Kraken make the playoffs?"] == ("binary_market", *good, 1)
    assert atoms["Avalanche vs Stars"][1:4] == good
    for field in ("Which Avalanche skater will lead the NHL in goals?", "Who will lead the Colorado Avalanche in points?"):
        assert atoms[field] == ("field_market", *good, 0)
        legs = {name: atoms[f"{name} — {field}"] for name, _ in SKATERS}
        assert set(legs.values()) == {("field_outcome_leg", *good, 0)}  # each option is kept, and is not crypto
    for title in (
        "Will Avalanche (AVAX) close above $40?",
        "Will Avalanche be above $40 on Friday?",
        "Will the Colorado Avalanche accept AVAX for tickets?",
        "Will the Avalanche win on Tuesday?",
        "Will the Avalanche win on Friday?",
        "Will Avalanche outperform SOL this quarter?",
        "Will Avalanche trade above forty dollars this quarter?",
        "Will the Colorado Avalanche win the Presidents' Trophy?",
        "Will Kraken list a new token?",
    ):
        assert atoms[title] == ("binary_market", *crypto, 0), title
    assert atoms["Which Avalanche token will gain the most?"] == ("field_market", *crypto, 0)
    assert not [p for p in atoms if p.endswith(" — Which Avalanche token will gain the most?")]  # a crypto field has no options
    assert len(atoms) == 16 + 6
