"""
The Odds API integration service.

Handles fetching odds from the-odds-api.com and transforming
the data for storage.
"""

import logging
import os
import re
from datetime import datetime
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

from app.log_redaction import _redact_exception_chain
from app.services.base_api import BaseAPIClient
from app.utils.odds_listing_names import drop_misnamed_listings
from pydantic import BaseModel


_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


def _safe_path_segment(name: str, value: str) -> str:
    """Reject slashes, query chars, or dot-segments before interpolating into a URL."""
    if not isinstance(value, str) or not _PATH_SEGMENT_RE.fullmatch(value):
        raise ValueError(f"Invalid {name}")
    return value


def _raise_for_status_redacted(response: httpx.Response) -> None:
    """Call ``raise_for_status()`` while redacting query credentials from ``str(exc)``."""
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        _redact_exception_chain(exc)
        raise


class OddsSnapshot(BaseModel):
    """Represents a single odds reading for an event."""
    event_id: str
    sport_key: str
    commence_time: datetime
    home_team: str
    away_team: str
    bookmaker: str

    # Moneyline
    home_moneyline: Optional[int] = None
    away_moneyline: Optional[int] = None

    # Spread
    home_spread: Optional[float] = None
    home_spread_odds: Optional[int] = None
    away_spread_odds: Optional[int] = None

    # Totals
    over_under: Optional[float] = None
    over_odds: Optional[int] = None
    under_odds: Optional[int] = None


class FuturesOutcomeData(BaseModel):
    """Represents a single outcome in a futures market from one bookmaker."""
    name: str  # e.g., "Los Angeles Lakers"
    american_odds: int  # e.g., +1500
    probability: float  # 0.0-1.0 (calculated from odds)


class FuturesMarketData(BaseModel):
    """Represents a futures market with outcomes from one bookmaker."""
    sport_key: str  # e.g., "basketball_nba_championship"
    market_name: str  # e.g., "NBA Championship Winner"
    bookmaker: str  # e.g., "draftkings"
    outcomes: list[FuturesOutcomeData]
    # Raw provider identity belongs to these quotes, not the rolling sport key.
    # Missing/malformed identity must not prevent an otherwise usable price.
    event_id: Optional[str] = None
    event_commence_time: Optional[str] = None


class OddsAPIService(BaseAPIClient):
    """Service for interacting with The Odds API."""

    BASE_URL = "https://api.the-odds-api.com/v4"

    EXCLUDED_PREFIXES: list[str] = []
    EXCLUDED_KEYWORDS: list[str] = []

    def __init__(self, api_key: Optional[str] = None):
        """Initialize with API key from env or parameter."""
        self.api_key = api_key or os.getenv("ODDS_API_KEY")
        if not self.api_key:
            raise ValueError("ODDS_API_KEY not set")
        super().__init__(timeout=30.0)
        self.last_requests_remaining: Optional[int] = None
        self.last_requests_used: Optional[int] = None

    def _capture_quota(self, response: httpx.Response):
        """Extract quota headers from any API response."""
        try:
            remaining = response.headers.get("x-requests-remaining")
            used = response.headers.get("x-requests-used")
            if remaining is not None:
                self.last_requests_remaining = int(remaining)
            if used is not None:
                self.last_requests_used = int(used)
        except (ValueError, TypeError):
            pass
    
    async def get_sports(self) -> list[dict]:
        """
        Get list of available sports.
        
        Returns:
            List of sport objects with keys like:
            - key: "basketball_nba"
            - group: "Basketball"
            - title: "NBA"
            - active: True
        """
        response = await self.client.get(
            f"{self.BASE_URL}/sports",
            params={"apiKey": self.api_key}
        )
        _raise_for_status_redacted(response)
        self._capture_quota(response)
        return response.json()

    async def get_odds(
        self,
        sport_key: str,
        regions: str = "us,us2",
        markets: str = "h2h,spreads,totals",
        odds_format: str = "american",
    ) -> list[dict]:
        """
        Get current odds for a sport.

        Args:
            sport_key: Sport identifier (e.g., "basketball_nba")
            regions: Bookmaker regions - comma-separated. Options:
                     "us" = Primary US bookmakers (DraftKings, FanDuel, BetMGM, etc.)
                     "us2" = Secondary US bookmakers (additional books)
                     "uk" = UK bookmakers
                     "eu" = EU bookmakers
                     "au" = Australian bookmakers
            markets: Bet types ("h2h" for moneyline, "spreads", "totals")
            odds_format: "american" or "decimal"

        Returns:
            List of events with odds from various bookmakers, without a second
            copy of a game listed under another school's name (#14596).
        """
        sport_key = _safe_path_segment("sport_key", sport_key)
        response = await self.client.get(
            f"{self.BASE_URL}/sports/{sport_key}/odds",
            params={
                "apiKey": self.api_key,
                "regions": regions,
                "markets": markets,
                "oddsFormat": odds_format,
            }
        )
        _raise_for_status_redacted(response)
        self._capture_quota(response)
        return drop_misnamed_listings(response.json())

    async def get_events(self, sport_key: str) -> list[dict]:
        """
        Get the provider's current schedule for a sport, without odds.

        The ``/events`` endpoint lists every event the provider still carries
        for the sport, whether or not any bookmaker prices it, and costs no
        quota (``x-requests-last: 0``, measured 2026-09-25). That makes it the
        only read in this client whose ABSENCE of an id means something:
        ``/odds`` omits an event no requested bookmaker prices, so an id
        missing there proves nothing. #8422 reads it to tell a re-issued id
        from a live one; #7993 reads it to tell a re-minted combat bout from
        a live one.

        Raises on any non-200 (gotcha #36): an unread schedule must never look
        like an empty one.
        """
        sport_key = _safe_path_segment("sport_key", sport_key)
        response = await self.client.get(
            f"{self.BASE_URL}/sports/{sport_key}/events",
            params={"apiKey": self.api_key},
        )
        _raise_for_status_redacted(response)
        self._capture_quota(response)
        return response.json()

    async def get_scores(
        self,
        sport_key: str,
        days_from: int = 1,
    ) -> list[dict]:
        """
        Get scores for a sport, including live and recently completed games.

        Args:
            sport_key: Sport identifier (e.g., "basketball_nba")
            days_from: Number of days in the past to return completed games.
                       Default 1 returns games from yesterday onwards.

        Returns:
            List of events with scores. Each event includes:
            - id: Event external ID
            - sport_key: Sport identifier
            - commence_time: Game start time
            - home_team, away_team: Team names
            - completed: Boolean indicating if game is finished
            - scores: List of {name, score} for each team (null if not started)
        """
        sport_key = _safe_path_segment("sport_key", sport_key)
        response = await self.client.get(
            f"{self.BASE_URL}/sports/{sport_key}/scores",
            params={
                "apiKey": self.api_key,
                "daysFrom": days_from,
            }
        )
        _raise_for_status_redacted(response)
        self._capture_quota(response)
        return response.json()
    
    async def get_event_odds(
        self,
        sport_key: str,
        event_id: str,
        markets: str = "player_pass_tds,player_pass_yds,player_pass_completions,player_pass_interceptions,player_rush_yds,player_reception_yds,player_receptions,player_anytime_td,player_first_td,player_kicking_points",
        regions: str = "us,us2",
        odds_format: str = "american",
    ) -> dict:
        """
        Fetch odds for a specific event, including player props.

        Uses the per-event endpoint which supports player prop markets.

        Args:
            sport_key: Sport identifier (e.g., "americanfootball_nfl")
            event_id: The Odds API event ID (external_id)
            markets: Comma-separated market keys
            regions: Bookmaker regions
            odds_format: "american" or "decimal"

        Returns:
            Event dict with bookmaker odds including player props.
        """
        sport_key = _safe_path_segment("sport_key", sport_key)
        event_id = _safe_path_segment("event_id", event_id)
        response = await self.client.get(
            f"{self.BASE_URL}/sports/{sport_key}/events/{event_id}/odds",
            params={
                "apiKey": self.api_key,
                "regions": regions,
                "markets": markets,
                "oddsFormat": odds_format,
            }
        )
        _raise_for_status_redacted(response)
        return response.json()

    async def get_all_odds(
        self, 
        sports: Optional[list[str]] = None
    ) -> list[OddsSnapshot]:
        """
        Fetch odds for multiple sports and flatten to snapshots.
        
        Args:
            sports: List of sport keys, or None for all supported sports.
        
        Returns:
            List of OddsSnapshot objects ready for database storage.
        """
        sports = sports or self.SPORTS
        all_snapshots = []
        
        for sport_key in sports:
            try:
                events = await self.get_odds(sport_key)
                snapshots = self._parse_events(events, sport_key)
                all_snapshots.extend(snapshots)
            except httpx.HTTPStatusError as e:
                # Log but continue with other sports
                logger.warning("Error fetching %s: %s", sport_key, e)
                continue
        
        return all_snapshots
    
    def _parse_events(
        self, 
        events: list[dict], 
        sport_key: str
    ) -> list[OddsSnapshot]:
        """
        Parse API response into OddsSnapshot objects.
        
        Takes one snapshot per bookmaker per event.
        """
        snapshots = []
        
        for event in events:
            event_id = event["id"]
            commence_time = datetime.fromisoformat(
                event["commence_time"].replace("Z", "+00:00")
            )
            home_team = event["home_team"]
            away_team = event["away_team"]
            
            for bookmaker in event.get("bookmakers", []):
                snapshot = OddsSnapshot(
                    event_id=event_id,
                    sport_key=sport_key,
                    commence_time=commence_time,
                    home_team=home_team,
                    away_team=away_team,
                    bookmaker=bookmaker["key"],
                )
                
                # Parse markets
                for market in bookmaker.get("markets", []):
                    market_key = market["key"]
                    outcomes = {o["name"]: o for o in market["outcomes"]}
                    
                    if market_key == "h2h":
                        # Moneyline
                        home_outcome = outcomes.get(home_team, {})
                        away_outcome = outcomes.get(away_team, {})
                        snapshot.home_moneyline = home_outcome.get("price")
                        snapshot.away_moneyline = away_outcome.get("price")
                    
                    elif market_key == "spreads":
                        # Point spread
                        home_outcome = outcomes.get(home_team, {})
                        away_outcome = outcomes.get(away_team, {})
                        snapshot.home_spread = home_outcome.get("point")
                        snapshot.home_spread_odds = home_outcome.get("price")
                        snapshot.away_spread_odds = away_outcome.get("price")
                    
                    elif market_key == "totals":
                        # Over/under
                        over_outcome = outcomes.get("Over", {})
                        under_outcome = outcomes.get("Under", {})
                        snapshot.over_under = over_outcome.get("point")
                        snapshot.over_odds = over_outcome.get("price")
                        snapshot.under_odds = under_outcome.get("price")
                
                snapshots.append(snapshot)
        
        return snapshots
    
    async def check_quota(self) -> dict:
        """
        Check remaining API quota.

        The Odds API includes quota info in response headers.
        This makes a lightweight request to check status.

        Returns:
            Dict with 'requests_remaining' and 'requests_used'
        """
        response = await self.client.get(
            f"{self.BASE_URL}/sports",
            params={"apiKey": self.api_key}
        )

        return {
            "requests_remaining": response.headers.get(
                "x-requests-remaining", "unknown"
            ),
            "requests_used": response.headers.get(
                "x-requests-used", "unknown"
            ),
        }

    async def get_sports_with_outrights(self) -> list[dict]:
        """
        Get list of sports that have outrights/futures markets available.

        Returns:
            List of sport objects that have has_outrights=True
        """
        all_sports = await self.get_sports()
        return [s for s in all_sports if s.get("has_outrights", False)]

    async def get_futures_odds(
        self,
        sport_key: str,
        regions: str = "us,us2",
        odds_format: str = "american",
    ) -> list[dict]:
        """
        Get futures/outrights odds for a sport.

        Args:
            sport_key: Sport identifier with futures (e.g., "basketball_nba_championship")
            regions: Bookmaker regions
            odds_format: "american" or "decimal"

        Returns:
            List with market data including outcomes and bookmaker odds
        """
        sport_key = _safe_path_segment("sport_key", sport_key)
        response = await self.client.get(
            f"{self.BASE_URL}/sports/{sport_key}/odds",
            params={
                "apiKey": self.api_key,
                "regions": regions,
                "markets": "outrights",
                "oddsFormat": odds_format,
            }
        )
        _raise_for_status_redacted(response)
        self._capture_quota(response)
        return response.json()

    def _parse_futures(
        self,
        api_response: list[dict],
        sport_key: str,
    ) -> list[FuturesMarketData]:
        """
        Parse futures API response into FuturesMarketData objects.

        The Odds API returns futures as a list with one "event" that contains
        all bookmakers and their outcome odds.
        """
        from app.utils.odds_math import american_to_probability

        markets = []

        for event in api_response:
            # For futures, the "event" is actually the market itself
            # Each bookmaker has its own set of outcomes
            for bookmaker in event.get("bookmakers", []):
                for market in bookmaker.get("markets", []):
                    if market["key"] != "outrights":
                        continue

                    outcomes = []
                    for outcome in market.get("outcomes", []):
                        odds = outcome.get("price")
                        if odds is None:
                            continue

                        prob = american_to_probability(odds)
                        outcomes.append(FuturesOutcomeData(
                            name=outcome["name"],
                            american_odds=odds,
                            probability=prob,
                        ))

                    if outcomes:
                        markets.append(FuturesMarketData(
                            sport_key=sport_key,
                            market_name=event.get("sport_title", sport_key),
                            bookmaker=bookmaker["key"],
                            outcomes=outcomes,
                            event_id=event.get("id") if isinstance(event.get("id"), str) else None,
                            event_commence_time=(event.get("commence_time")
                                if isinstance(event.get("commence_time"), str) else None),
                        ))

        return markets

    async def get_all_futures(
        self,
        sport_keys: Optional[list[str]] = None,
    ) -> list[FuturesMarketData]:
        """
        Fetch futures odds for multiple sports.

        Args:
            sport_keys: List of sport keys with futures, or None to auto-discover

        Returns:
            List of FuturesMarketData objects from all bookmakers
        """
        if sport_keys is None:
            # Auto-discover sports with outrights
            outrights_sports = await self.get_sports_with_outrights()
            sport_keys = [s["key"] for s in outrights_sports]

        all_markets = []
        for sport_key in sport_keys:
            try:
                api_response = await self.get_futures_odds(sport_key)
                markets = self._parse_futures(api_response, sport_key)
                all_markets.extend(markets)
            except httpx.HTTPStatusError as e:
                logger.warning("Error fetching futures for %s: %s", sport_key, e)
                continue

        return all_markets


# Convenience function for one-off fetches
async def fetch_current_odds(sport_key: str) -> list[OddsSnapshot]:
    """Fetch current odds for a single sport."""
    service = OddsAPIService()
    try:
        events = await service.get_odds(sport_key)
        return service._parse_events(events, sport_key)
    finally:
        await service.close()
