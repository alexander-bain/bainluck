#!/bin/bash
# Scratch only (throwaway branch, never merged). Stands in for the nightly script on this branch: builds and
# tests the trees named below on this disposable machine and prints what happened. It only reads this
# repository, and the app's own guard keeps tests away from production.
set -uo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ]]; then
  echo 'This runs only on a disposable GitHub-hosted runner.' >&2
  exit 2
fi
export SWEEP_T0="$(date +%s)"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/build/sweep"
DERIVED="$OUT/DerivedData"
mkdir -p "$OUT"
stamp() { echo "SWEEP SETUP $1 at $(( $(date +%s) - SWEEP_T0 ))s"; }
cat > "$OUT/sweep.json" <<'SWEEP_JSON_END'
{"master": "268d0319afb671cbbd12405a3299197ceda47878", "heads": {"16497": "755465c30035a1d054f8d4ace69441dea0f8ff68", "16475": "1b9a2dc2a8bd410e770784def7da28a56035c098", "16461": "53cca1d7aceb0edd2f484220c2a66286451390b5"}, "script": "tools/nightly-iphone-tests.sh", "limit_minutes": 84, "not_after": 1798192440.0, "known_on_master": ["APregameForecastFinalReadsTheLadders9496Tests.testThereIsNoPregameScoreDifferentialChart", "DailyGame12619Tests.testDailyGameSwitchFollowsBuildSettingAndIsolatesLegacyQuizViews", "FirstRunChecklist364ATests.testMajorLeaguesLeadRow1AndRow2AheadOfWoffordCollegeGame", "GameCardAX5Layout466ATests.testCaptureFourSurfacesAtAX5TodayOrAfter", "GroupingMachinery12288Tests.testLiveFourGroupingsCardsPagesDiversityCountsAnd390PxRenders", "MyStuffPinnedStability14337Tests.testTeamFeedViewHoldsAboutRowStationaryWhenTeamFuturesArrivesLate14341", "ProjectedPointsParity10549Tests.testThePageAsksOnceAndGatesBothCardsAndTheAbsenceNoteOnIt", "SearchFamiliesAndSets14657Tests.testSearchRendersFamilyCardsAndDetailWithStandardMarketRows", "SubsecondHeldDelivery10090Tests.testHostedPageDrawsTheBurstsChangedLastFrameInTheHeroAndAtTheChartEnd", "WalkRoundTwoStress14341Tests.testRoundTwoStressWalkReportsTable14341", "TeamDivisionRaceWebParity9368Tests.testTheGridSlugTableMatchesWebEntryForEntry", "VoiceOverWeekScreensSweep13662Tests.testUsageStatsPromptChecklistAndPreferencesVoiceOver"], "pictures": [], "steps": [{"key": "alone16497", "sha": "38748ff662910d3e27584e3e272d509e68cb423e", "name": "current master with only #16497 at 755465c300", "need_minutes": 8, "reserve": 21.4, "expect": {"AFinishedGamesChipsAreTheSameOnEveryOpen8509Tests": 6, "BrowseHidesTheChallengeTile6445Tests": 6, "ChartGutterLabelShapeTests": 2, "DailyGame12619Tests": 22, "DailyGameCardRating15018Tests": 11, "DiscoverAndSportsRetryBannerHoldStill14341Tests": 2, "DiscoverFuturesCardSumsTo100Tests": 9, "EveryLinkLandsTests": 15, "GameCardAX5Layout466ATests": 4, "LeagueGridSectionKeysMatchTheAPI888Tests": 9, "MyStuffVsSportsCardParity15829Tests": 1, "NoGamblingPropVerdictWords488Tests": 5, "NoSignInUnlocksRodeoShowdownCall281Tests": 2, "OpenExtremePercent14703Tests": 4, "OutgoingShareURLAndAnalytics14758Tests": 5, "PendingRouteReachabilityTests": 5, "PeriodLabelAndChartRegex14993Tests": 5, "PriceAgeMarkTests": 27, "ProjectTreeScanIsSymlinkSafeTests": 5, "ProjectedFinalScoreFullScreen14111Tests": 2, "ReduceMotionGuard12527Tests": 4, "ReleaseBuildArchivabilityTests": 2, "SearchTeamRowSportLabelTests": 16, "SectionHeaderAX5NoWordBreakTests": 2, "SignalBarsTapAndPopup15082Tests": 8, "SportsDayRow14515Tests": 8, "SportsLeagueHeadings401BTests": 2, "SportsPinStability13669Tests": 3, "SportsReturnPinAndFooterHoldStill14341Tests": 1, "SportsTabAllGames15300Tests": 4, "SportsTabIPadWidth13869Tests": 3, "TeamLabelSingleSourceAcrossTargetsTests": 7, "ThemedPageTypography5908Tests": 7}, "sets": [{"name": "six", "classes": ["SubsecondHeldDelivery10090Tests/testHostedPageDrainsThePhonesNineFrameBurstToTheLatestHeadlineAndChart"], "minutes": 10.2, "times": 6, "allow": 300}, {"name": "all", "classes": ["AFinishedGamesChipsAreTheSameOnEveryOpen8509Tests", "BrowseHidesTheChallengeTile6445Tests", "ChartGutterLabelShapeTests", "DailyGame12619Tests", "DailyGameCardRating15018Tests", "DiscoverAndSportsRetryBannerHoldStill14341Tests", "DiscoverFuturesCardSumsTo100Tests", "EveryLinkLandsTests", "GameCardAX5Layout466ATests", "LeagueGridSectionKeysMatchTheAPI888Tests", "MyStuffVsSportsCardParity15829Tests", "NoGamblingPropVerdictWords488Tests", "NoSignInUnlocksRodeoShowdownCall281Tests", "OpenExtremePercent14703Tests", "OutgoingShareURLAndAnalytics14758Tests", "PendingRouteReachabilityTests", "PeriodLabelAndChartRegex14993Tests", "PriceAgeMarkTests", "ProjectTreeScanIsSymlinkSafeTests", "ProjectedFinalScoreFullScreen14111Tests", "ReduceMotionGuard12527Tests", "ReleaseBuildArchivabilityTests", "SearchTeamRowSportLabelTests", "SectionHeaderAX5NoWordBreakTests", "SignalBarsTapAndPopup15082Tests", "SportsDayRow14515Tests", "SportsLeagueHeadings401BTests", "SportsPinStability13669Tests", "SportsReturnPinAndFooterHoldStill14341Tests", "SportsTabAllGames15300Tests", "SportsTabIPadWidth13869Tests", "TeamLabelSingleSourceAcrossTargetsTests", "ThemedPageTypography5908Tests"], "minutes": 24.7, "allow": 300}]}, {"key": "alone16475", "sha": "c4f4ceb77195b979961f87fdd967556cad57a382", "name": "current master with only #16475 at 1b9a2dc2a8", "need_minutes": 8, "reserve": 21.4, "expect": {"AControlThatChangesNothingIsAbsent9140Tests": 6, "AFinishedGamesChipsAreTheSameOnEveryOpen8509Tests": 6, "AFuturesChartSaysWhatItObserved7077Tests": 15, "AGameChartScrubHoldsThePage925Tests": 15, "AHeldSteadyChartSaysUnchanged10141Tests": 5, "ANullChangeIsNotSpokenAsUnchanged7285Tests": 11, "AReaderCanScrollPastTheChart6705Tests": 11, "ASettlementPointIsNotAPrice10955Tests": 2, "ASparseWindowKeepsItsRangeControls7350Tests": 22, "AboutApprovedCopy12672Tests": 4, "BadgeLettersResolveTeamColourThroughTheFloor7036Tests": 14, "BrowseHidesTheChallengeTile6445Tests": 6, "ChartGutterLabelShapeTests": 2, "ChartScaleRule12750Tests": 4, "ChartTableSumsTo100_8109Tests": 17, "CutoffsAndSetNoun13386Tests": 7, "DailyGame12619Tests": 22, "DailyGameCardRating15018Tests": 11, "DifferentiateWithoutColor12317Tests": 5, "DiscoverFuturesHeroArtTests": 9, "EventAtlasGolfTournament11666Tests": 7, "EveryLinkLandsTests": 15, "EvolutionArchiveProvenance683Tests": 14, "EvolutionChartContinuousLine14238Tests": 2, "EvolutionChartDateLabels108Tests": 4, "EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests": 17, "EvolutionChartQuietStretchIsAGap11184Tests": 8, "EvolutionControlBarLayoutTests": 5, "EvolutionMaximumTextDatesAndNames4445And8429Tests": 13, "FirstTenMinutes14519Tests": 5, "FullFieldSheetTitle13127Tests": 2, "FuturesAgeAndCanonicalHistory12633Tests": 3, "FuturesAtlasPresentation11666Tests": 13, "FuturesDetailLargerText12312Tests": 2, "FuturesDetailSumsTo100_8097Tests": 14, "FuturesStreamingTests": 26, "FuturesUnpricedInPlayLeads15378Tests": 2, "FuturesWonRungConsistency15189Tests": 2, "GolfInProgressNotFinal13391Tests": 3, "GolfLiveHeadlineSat2FTests": 2, "IPadAndMacPassSat7Tests": 2, "LargeTextNoCutoffs14200Tests": 4, "LeagueGridSectionKeysMatchTheAPI888Tests": 9, "MarketChanceLabel14518Tests": 4, "MarketChartCard14887Tests": 5, "MarketChartFastLoad14373Tests": 4, "MarketChartOpensOnItsWholeHistory14007Tests": 13, "MarketDetailsPlainCopy14194Tests": 7, "MarketRefreshHoldStill14341Tests": 6, "NoFirstScreenPicker192ATests": 4, "NoGamblingPropVerdictWords488Tests": 5, "NoRuledWordsAndVoiceOverParity14701Tests": 5, "NoSignInUnlocksRodeoShowdownCall281Tests": 2, "NumericSuffixDecodeTests": 19, "NumericSuffixRenderTests": 3, "NumericalMarketScaleOrder228Tests": 6, "OpenExtremePercent14703Tests": 4, "OscarsPairedSurfaces12577Tests": 3, "OutgoingShareURLAndAnalytics14758Tests": 5, "PendingRouteReachabilityTests": 5, "PeriodLabelAndChartRegex14993Tests": 5, "ProjectTreeScanIsSymlinkSafeTests": 5, "ProjectedFinalScoreFullScreen14111Tests": 2, "RacingFieldPageAdapter10868Tests": 11, "ReduceMotionGuard12527Tests": 4, "ReleaseBuildArchivabilityTests": 2, "ReviewPromptPolicy12304Tests": 12, "Ruling201ChartScaleAndHeaderTests": 2, "SearchTeamRowSportLabelTests": 16, "SettlementResultMarks10955Tests": 12, "SignalBarsTapAndPopup15082Tests": 8, "SportCategoryLabelSingleSourceTests": 10, "SubOnePercentEveryNumberedRowTests": 2, "TeamLabelSingleSourceAcrossTargetsTests": 7, "TheEvolutionCardFitsTheScreenAtEveryTypeSize4445Tests": 6, "TheScrubReachesTheRetainedReadings7547Tests": 11, "TheSumLineRefusesAFieldThatIsNotOneQuestion8158Tests": 17, "TheWidestChartAsksForTheWholeRecoveredHistory683Tests": 15, "ThemedPageTypography5908Tests": 7, "VerifiedTitleConsumer9387Tests": 31, "VerifiedTitleHistory10244Tests": 11, "WalkRoundTwoStress14341Tests": 2}, "sets": [{"name": "all", "classes": ["AControlThatChangesNothingIsAbsent9140Tests", "AFinishedGamesChipsAreTheSameOnEveryOpen8509Tests", "AFuturesChartSaysWhatItObserved7077Tests", "AGameChartScrubHoldsThePage925Tests", "AHeldSteadyChartSaysUnchanged10141Tests", "ANullChangeIsNotSpokenAsUnchanged7285Tests", "AReaderCanScrollPastTheChart6705Tests", "ASettlementPointIsNotAPrice10955Tests", "ASparseWindowKeepsItsRangeControls7350Tests", "AboutApprovedCopy12672Tests", "BadgeLettersResolveTeamColourThroughTheFloor7036Tests", "BrowseHidesTheChallengeTile6445Tests", "ChartGutterLabelShapeTests", "ChartScaleRule12750Tests", "ChartTableSumsTo100_8109Tests", "CutoffsAndSetNoun13386Tests", "DailyGame12619Tests", "DailyGameCardRating15018Tests", "DifferentiateWithoutColor12317Tests", "DiscoverFuturesHeroArtTests", "EventAtlasGolfTournament11666Tests", "EveryLinkLandsTests", "EvolutionArchiveProvenance683Tests", "EvolutionChartContinuousLine14238Tests", "EvolutionChartDateLabels108Tests", "EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests", "EvolutionChartQuietStretchIsAGap11184Tests", "EvolutionControlBarLayoutTests", "EvolutionMaximumTextDatesAndNames4445And8429Tests", "FirstTenMinutes14519Tests", "FullFieldSheetTitle13127Tests", "FuturesAgeAndCanonicalHistory12633Tests", "FuturesAtlasPresentation11666Tests", "FuturesDetailLargerText12312Tests", "FuturesDetailSumsTo100_8097Tests", "FuturesStreamingTests", "FuturesUnpricedInPlayLeads15378Tests", "FuturesWonRungConsistency15189Tests", "GolfInProgressNotFinal13391Tests", "GolfLiveHeadlineSat2FTests", "IPadAndMacPassSat7Tests", "LargeTextNoCutoffs14200Tests", "LeagueGridSectionKeysMatchTheAPI888Tests", "MarketChanceLabel14518Tests", "MarketChartCard14887Tests", "MarketChartFastLoad14373Tests", "MarketChartOpensOnItsWholeHistory14007Tests", "MarketDetailsPlainCopy14194Tests", "MarketRefreshHoldStill14341Tests", "NoFirstScreenPicker192ATests", "NoGamblingPropVerdictWords488Tests", "NoRuledWordsAndVoiceOverParity14701Tests", "NoSignInUnlocksRodeoShowdownCall281Tests", "NumericSuffixDecodeTests", "NumericSuffixRenderTests", "NumericalMarketScaleOrder228Tests", "OpenExtremePercent14703Tests", "OscarsPairedSurfaces12577Tests", "OutgoingShareURLAndAnalytics14758Tests", "PendingRouteReachabilityTests", "PeriodLabelAndChartRegex14993Tests", "ProjectTreeScanIsSymlinkSafeTests", "ProjectedFinalScoreFullScreen14111Tests", "RacingFieldPageAdapter10868Tests", "ReduceMotionGuard12527Tests", "ReleaseBuildArchivabilityTests", "ReviewPromptPolicy12304Tests", "Ruling201ChartScaleAndHeaderTests", "SearchTeamRowSportLabelTests", "SettlementResultMarks10955Tests", "SignalBarsTapAndPopup15082Tests", "SportCategoryLabelSingleSourceTests", "SubOnePercentEveryNumberedRowTests", "TeamLabelSingleSourceAcrossTargetsTests", "TheEvolutionCardFitsTheScreenAtEveryTypeSize4445Tests", "TheScrubReachesTheRetainedReadings7547Tests", "TheSumLineRefusesAFieldThatIsNotOneQuestion8158Tests", "TheWidestChartAsksForTheWholeRecoveredHistory683Tests", "ThemedPageTypography5908Tests", "VerifiedTitleConsumer9387Tests", "VerifiedTitleHistory10244Tests", "WalkRoundTwoStress14341Tests"], "minutes": 36.6, "allow": 300}]}, {"key": "ui16475", "sha": "c4f4ceb77195b979961f87fdd967556cad57a382", "scheme": "BainLuckUITests", "name": "the same tree, screen tests of #16475", "need_minutes": 49, "reserve": 27.4, "sets": [{"name": "screens", "classes": ["AReaderCanReachOlderPricesFromASparseChart7350Tests/testTheSparseCardKeepsItsChipsAndTheLongerRangeDrawsTheChart"], "minutes": 6, "allow": 300}]}, {"key": "alone16461", "sha": "bf1a93cb1bc627d0772a6055aa71eaa34ca242cd", "name": "current master with only #16461 at 53cca1d7ac", "need_minutes": 8, "reserve": 6.4, "expect": {"ACalendarDeadlineKeepsItsDeclaredDay4081Tests": 11, "ADateBoardListsItsDrawnRowsByDate10374Tests": 9, "AdaptiveDarkMode108Tests": 3, "DiscoverFeedAvailabilityTests": 17, "DiscoverRightSwipeAndLikeHeart420DTests": 8, "DiscoverTilesAndContrast14561Tests": 4, "DiscoverViewModelPaginationTests": 40, "DistributionCardSubOnePercent108Tests": 2, "FeedConceptDecodeTests": 23, "FeedParticipantAvatarTests": 12, "FilmAndDistributionPosters15079Tests": 4, "GolfPlayoffDeadlineSourceMarksTests": 3, "LargerTextMainScreens12312Tests": 3, "NativeLifecycleTerminalTests": 28, "PriceAgeMarkTests": 24, "ReleaseReadinessWalk107Tests": 3, "SeveralCanHappenCard14561Tests": 4, "ShareImageMatchesItsCard_7998Tests": 10, "SignalBarsTapAndPopup15082Tests": 8, "SixItemsA11yAndAX5Sweep108Tests": 1, "SportsFeedNetworkTraceTests": 7, "SuspendedCardSaysItOnce6528Tests": 10, "VoiceOverWeekScreensSweep13662Tests": 6}, "sets": [{"name": "all", "classes": ["ACalendarDeadlineKeepsItsDeclaredDay4081Tests", "ADateBoardListsItsDrawnRowsByDate10374Tests", "AdaptiveDarkMode108Tests", "DiscoverFeedAvailabilityTests", "DiscoverRightSwipeAndLikeHeart420DTests", "DiscoverTilesAndContrast14561Tests", "DiscoverViewModelPaginationTests", "DistributionCardSubOnePercent108Tests", "FeedConceptDecodeTests", "FeedParticipantAvatarTests", "FilmAndDistributionPosters15079Tests", "GolfPlayoffDeadlineSourceMarksTests", "LargerTextMainScreens12312Tests", "NativeLifecycleTerminalTests", "PriceAgeMarkTests", "ReleaseReadinessWalk107Tests", "SeveralCanHappenCard14561Tests", "ShareImageMatchesItsCard_7998Tests", "SignalBarsTapAndPopup15082Tests", "SixItemsA11yAndAX5Sweep108Tests", "SportsFeedNetworkTraceTests", "SuspendedCardSaysItOnce6528Tests", "VoiceOverWeekScreensSweep13662Tests"], "minutes": 20.9, "allow": 300}]}, {"key": "master", "sha": "f53488d5b68f174b6491dcb144b1e51e2fee4767", "name": "plain master", "need_minutes": 4, "reserve": 0, "expect": {"AFinishedGamesChipsAreTheSameOnEveryOpen8509Tests": 6, "BrowseHidesTheChallengeTile6445Tests": 6, "ChartGutterLabelShapeTests": 2, "DailyGame12619Tests": 22, "DailyGameCardRating15018Tests": 11, "DiscoverAndSportsRetryBannerHoldStill14341Tests": 2, "DiscoverFuturesCardSumsTo100Tests": 9, "EveryLinkLandsTests": 15, "GameCardAX5Layout466ATests": 4, "LeagueGridSectionKeysMatchTheAPI888Tests": 9, "MyStuffVsSportsCardParity15829Tests": 1, "NoGamblingPropVerdictWords488Tests": 5, "NoSignInUnlocksRodeoShowdownCall281Tests": 2, "OpenExtremePercent14703Tests": 4, "OutgoingShareURLAndAnalytics14758Tests": 5, "PendingRouteReachabilityTests": 5, "PeriodLabelAndChartRegex14993Tests": 5, "PriceAgeMarkTests": 24, "ProjectTreeScanIsSymlinkSafeTests": 5, "ProjectedFinalScoreFullScreen14111Tests": 2, "ReduceMotionGuard12527Tests": 4, "ReleaseBuildArchivabilityTests": 2, "SearchTeamRowSportLabelTests": 16, "SectionHeaderAX5NoWordBreakTests": 2, "SignalBarsTapAndPopup15082Tests": 8, "SportsDayRow14515Tests": 8, "SportsLeagueHeadings401BTests": 2, "SportsPinStability13669Tests": 3, "SportsReturnPinAndFooterHoldStill14341Tests": 1, "SportsTabAllGames15300Tests": 4, "SportsTabIPadWidth13869Tests": 3, "TeamLabelSingleSourceAcrossTargetsTests": 7, "ThemedPageTypography5908Tests": 7, "AControlThatChangesNothingIsAbsent9140Tests": 6, "AFuturesChartSaysWhatItObserved7077Tests": 15, "AGameChartScrubHoldsThePage925Tests": 15, "AHeldSteadyChartSaysUnchanged10141Tests": 5, "ANullChangeIsNotSpokenAsUnchanged7285Tests": 11, "AReaderCanScrollPastTheChart6705Tests": 11, "ASettlementPointIsNotAPrice10955Tests": 2, "ASparseWindowKeepsItsRangeControls7350Tests": 22, "AboutApprovedCopy12672Tests": 4, "BadgeLettersResolveTeamColourThroughTheFloor7036Tests": 14, "ChartScaleRule12750Tests": 4, "ChartTableSumsTo100_8109Tests": 17, "CutoffsAndSetNoun13386Tests": 7, "DifferentiateWithoutColor12317Tests": 5, "DiscoverFuturesHeroArtTests": 9, "EventAtlasGolfTournament11666Tests": 7, "EvolutionArchiveProvenance683Tests": 14, "EvolutionChartContinuousLine14238Tests": 2, "EvolutionChartDateLabels108Tests": 4, "EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests": 17, "EvolutionChartQuietStretchIsAGap11184Tests": 8, "EvolutionControlBarLayoutTests": 5, "EvolutionMaximumTextDatesAndNames4445And8429Tests": 13, "FirstTenMinutes14519Tests": 5, "FullFieldSheetTitle13127Tests": 2, "FuturesAgeAndCanonicalHistory12633Tests": 3, "FuturesAtlasPresentation11666Tests": 13, "FuturesDetailLargerText12312Tests": 2, "FuturesDetailSumsTo100_8097Tests": 14, "FuturesStreamingTests": 26, "FuturesUnpricedInPlayLeads15378Tests": 2, "FuturesWonRungConsistency15189Tests": 2, "GolfInProgressNotFinal13391Tests": 3, "GolfLiveHeadlineSat2FTests": 2, "IPadAndMacPassSat7Tests": 2, "LargeTextNoCutoffs14200Tests": 4, "MarketChanceLabel14518Tests": 4, "MarketChartFastLoad14373Tests": 4, "MarketDetailsPlainCopy14194Tests": 7, "MarketRefreshHoldStill14341Tests": 6, "NoFirstScreenPicker192ATests": 4, "NoRuledWordsAndVoiceOverParity14701Tests": 5, "NumericSuffixDecodeTests": 19, "NumericSuffixRenderTests": 3, "NumericalMarketScaleOrder228Tests": 6, "OscarsPairedSurfaces12577Tests": 3, "RacingFieldPageAdapter10868Tests": 11, "ReviewPromptPolicy12304Tests": 12, "Ruling201ChartScaleAndHeaderTests": 2, "SettlementResultMarks10955Tests": 12, "SportCategoryLabelSingleSourceTests": 10, "SubOnePercentEveryNumberedRowTests": 2, "TheEvolutionCardFitsTheScreenAtEveryTypeSize4445Tests": 6, "TheScrubReachesTheRetainedReadings7547Tests": 11, "TheSumLineRefusesAFieldThatIsNotOneQuestion8158Tests": 17, "TheWidestChartAsksForTheWholeRecoveredHistory683Tests": 15, "VerifiedTitleConsumer9387Tests": 31, "VerifiedTitleHistory10244Tests": 11, "WalkRoundTwoStress14341Tests": 2, "ACalendarDeadlineKeepsItsDeclaredDay4081Tests": 11, "ADateBoardListsItsDrawnRowsByDate10374Tests": 9, "AdaptiveDarkMode108Tests": 3, "DiscoverFeedAvailabilityTests": 17, "DiscoverRightSwipeAndLikeHeart420DTests": 8, "DiscoverTilesAndContrast14561Tests": 4, "DiscoverViewModelPaginationTests": 40, "DistributionCardSubOnePercent108Tests": 2, "FeedConceptDecodeTests": 23, "FeedParticipantAvatarTests": 12, "FilmAndDistributionPosters15079Tests": 4, "GolfPlayoffDeadlineSourceMarksTests": 3, "LargerTextMainScreens12312Tests": 3, "NativeLifecycleTerminalTests": 28, "ReleaseReadinessWalk107Tests": 3, "SeveralCanHappenCard14561Tests": 4, "ShareImageMatchesItsCard_7998Tests": 10, "SixItemsA11yAndAX5Sweep108Tests": 1, "SportsFeedNetworkTraceTests": 7, "SuspendedCardSaysItOnce6528Tests": 10, "VoiceOverWeekScreensSweep13662Tests": 6}, "baseline_of": ["alone16497", "alone16475", "alone16461"], "sets": [{"name": "six", "classes": ["SubsecondHeldDelivery10090Tests/testHostedPageDrainsThePhonesNineFrameBurstToTheLatestHeadlineAndChart"], "minutes": 10.2, "times": 6, "allow": 300, "first": true}, {"name": "all16461", "classes": ["ACalendarDeadlineKeepsItsDeclaredDay4081Tests", "ADateBoardListsItsDrawnRowsByDate10374Tests", "AdaptiveDarkMode108Tests", "DiscoverFeedAvailabilityTests", "DiscoverRightSwipeAndLikeHeart420DTests", "DiscoverTilesAndContrast14561Tests", "DiscoverViewModelPaginationTests", "DistributionCardSubOnePercent108Tests", "FeedConceptDecodeTests", "FeedParticipantAvatarTests", "FilmAndDistributionPosters15079Tests", "GolfPlayoffDeadlineSourceMarksTests", "LargerTextMainScreens12312Tests", "NativeLifecycleTerminalTests", "PriceAgeMarkTests", "ReleaseReadinessWalk107Tests", "SeveralCanHappenCard14561Tests", "ShareImageMatchesItsCard_7998Tests", "SignalBarsTapAndPopup15082Tests", "SixItemsA11yAndAX5Sweep108Tests", "SportsFeedNetworkTraceTests", "SuspendedCardSaysItOnce6528Tests", "VoiceOverWeekScreensSweep13662Tests"], "minutes": 20.9, "least": 5.3, "allow": 300}], "same_build_as": "alone16461"}, {"key": "uimaster", "sha": "f53488d5b68f174b6491dcb144b1e51e2fee4767", "scheme": "BainLuckUITests", "name": "plain master, screen tests that failed", "need_minutes": 8, "reserve": 0, "only_tests": true, "baseline_of": ["ui16475"]}]}
SWEEP_JSON_END
cat > "$OUT/mac_run.py" <<'SWEEP_PY_END'
#!/usr/bin/env python3
"""Scratch only (throwaway branch, never merged). Builds one tree after the other on this disposable Mac,
runs the named test classes in it and prints what happened. A tree is current master joined with one pull
request and with nothing else, or plain master. No app file and no test is changed here; test files that
this job does not need are left out of the build."""
import base64, glob, json, os, re, shutil, signal, subprocess, sys, threading, time

ROOT = os.environ["SWEEP_ROOT"]
OUT = os.environ["SWEEP_OUT"]
DERIVED = os.environ["SWEEP_DERIVED"]
SIM = os.environ["SIM_UDID"]
T0 = float(os.environ["SWEEP_T0"])
CFG = json.load(open(os.environ["SWEEP_CFG"]))
LIMIT = CFG["limit_minutes"] * 60
if CFG.get("not_after"):  # the clock on the wall: the nightly must find an empty lane
    LIMIT = min(LIMIT, CFG["not_after"] - T0)
SCRIPT = CFG["script"]  # the shell script that runs this: no tree may write over it
APP = "com.bainluck.Bain-Luck"
PROJECT = ROOT + "/ios/Bain Luck/Bain Luck.xcodeproj"
TESTS = "ios/Bain Luck/BainLuckTests/"
FLAGS = ["CODE_SIGNING_ALLOWED=NO", "COMPILER_INDEX_STORE_ENABLE=NO",
         "OTHER_SWIFT_FLAGS=$(inherited) -Xfrontend -disable-sandbox"]
HINT = set(CFG.get("known_on_master") or [])  # only decides what is repeated three times, never a result


SHOTS = "/tmp/runner-pictures"  # here a test may leave a picture; the wanted ones go out through the log
ENV = {"TEST_RUNNER_GAMECARD_466A_CAPTURE_DIR": SHOTS} if CFG.get("pictures") else {}


def target(step):
    return "BainLuckMacTests" if step.get("mac") else step.get("scheme") or "BainLuckTests"


def how(step):
    if step.get("mac"):
        place = ["-destination", "platform=macOS,arch=arm64", "-derivedDataPath", DERIVED + "-mac"]
    else:
        place = ["-destination", "platform=iOS Simulator,id=" + SIM, "-derivedDataPath", DERIVED]
    return ["-project", PROJECT, "-scheme", target(step), "-configuration", "Debug"] + place + FLAGS


def say(*parts):
    print("SWEEP", *parts, flush=True)


def left():
    return LIMIT - (time.time() - T0)


def clock():
    return "%.1fm" % ((time.time() - T0) / 60)


def watchdog():
    """The log of a job that the runner cuts off is lost, so this stops the job first."""
    time.sleep(max(1, LIMIT + 20 - (time.time() - T0)))
    print("SWEEP WATCHDOG out of time, stopping here at", clock(), flush=True)
    os._exit(3)


def flag(kind, *parts):
    """Also as a notice on the job: those stay readable when the log itself is lost."""
    flag.used[kind] = flag.used.get(kind, 0) + 1
    if flag.used[kind] <= 10:
        print("::%s title=SWEEP::%s" % (kind, " ".join(str(x) for x in parts)[:900]), flush=True)


flag.used = {}


def run(cmd, log, limit, env=None):
    """Exit code, or 'TIMEOUT' after `limit` seconds."""
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
                             env=dict(os.environ, **(env or {})))
        try:
            return p.wait(timeout=max(30, limit))
        except subprocess.TimeoutExpired:
            for s in (signal.SIGINT, signal.SIGKILL):
                try:
                    os.killpg(p.pid, s)
                    p.wait(timeout=20)
                    break
                except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
                    continue
            return "TIMEOUT"


def git(*a, binary=False):
    r = subprocess.run(["git", "-C", ROOT] + list(a), capture_output=True)
    if r.returncode:
        raise RuntimeError("git %s: %s" % (a[0], r.stderr.decode("utf8", "replace")[-300:]))
    return r.stdout if binary else r.stdout.decode("utf8", "replace")


HEAD = git("rev-parse", "HEAD").strip()
current = HEAD
holes = set()  # test files that did not compile in the tree before


def fetch(sha):
    for n in range(4):
        try:
            git("fetch", "-q", "--depth", "1", "origin", sha)
            return
        except RuntimeError as e:
            say("fetch retry", n, e)
            time.sleep(5 * (n + 1))
    raise RuntimeError("could not fetch " + sha)


def write(path, data):
    full = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(data)


def sync(sha, name):
    """Make the checkout the tree of `sha`, touching only files that differ. A Swift file that is not in that
    tree becomes an empty file once something was built, so the compiler keeps what it knows."""
    global current
    fetch(sha)
    raw = git("diff", "--name-status", "--no-renames", "-z", current, sha, "--", ".", ":(exclude)" + SCRIPT, binary=True)
    parts = [x for x in raw.decode("utf8").split("\0") if x]
    n, touched = 0, sorted(set(parts[1::2]) | holes)
    for status, path in zip(parts[::2], parts[1::2]):
        full = os.path.join(ROOT, path)
        if status == "D":
            if path.endswith(".swift") and build.count:
                write(path, b"// not in this tree\n")
            elif os.path.exists(full):
                os.remove(full)
        else:
            write(path, git("cat-file", "blob", sha + ":" + path, binary=True))
        n += 1
    for path in sorted(holes):
        try:
            write(path, git("cat-file", "blob", sha + ":" + path, binary=True))
            n += 1
        except RuntimeError:
            continue
    holes.clear()
    current = sha
    say("tree is now", name, sha[:10], "files rewritten", n, clock())
    return touched


ERR = re.compile(r"^(/.+?\.swift):(\d+):(\d+): error: (.*)$")


def errors(log):
    seen, out, other = set(), [], []
    for line in open(log, errors="replace"):
        line = line.rstrip()
        m = ERR.match(line)
        if m:
            path = m[1][len(ROOT) + 1:] if m[1].startswith(ROOT) else m[1]
            key = (path, m[2], m[3], m[4])
            if key not in seen:
                seen.add(key)
                out.append(key)
        elif re.match(r"^(error: |ld: |.*: error: )", line) and "logger.error" not in line and line not in other:
            other.append(line)
    return out, other


def build(label, step):
    build.count += 1
    log = os.path.join(OUT, "build-%d-%s.log" % (build.count, label))
    t = time.time()
    rc = run(["xcodebuild", "build-for-testing", "-IDEBuildingContinueBuildingAfterErrors=YES"] + how(step), log, left() - 60)
    errs, other = errors(log)
    compiled = sum(1 for l in open(log, errors="replace") if l.startswith("SwiftCompile normal"))
    took = "took %.1fm" % ((time.time() - t) / 60)
    say("BUILD", label, "exit", rc, took, "swift files compiled", compiled, "at", clock())
    flag("notice" if rc == 0 else "error", "BUILD", label, "exit", rc, took, "errors %d" % len(errs),
         "; ".join("%s:%s %s" % (os.path.basename(e[0]), e[1], e[3][:160]) for e in errs[:5]))
    if rc != 0:
        for path, line, col, msg in errs[:80]:
            say("ERR", label, "%s:%s:%s: %s" % (path, line, col, msg[:260]))
        for o in other[:20]:
            say("ERR", label, o[:300])
        if not errs and not other:
            for l in open(log, errors="replace").read().splitlines()[-25:]:
                say("TAIL", label, l[:300])
    return rc, errs


build.count = 0


def build_step(step):
    """A test file that does not compile in this tree is named, left out, and the rest is still built."""
    rc = None
    for _ in range(4):
        rc, errs = build(step["key"], step)
        bad = sorted({e[0] for e in errs})
        if rc == 0 or rc == "TIMEOUT" or not bad or left() < 420 or any(not f.startswith(TESTS) for f in bad):
            return rc
        for f in bad:
            write(f, b"// left out: it does not compile in this tree\n")
            holes.add(f)
            say("LEFT OUT a test file that does not compile in", step["key"], os.path.basename(f))
    return rc


build_step.last = None


def resolve(step):
    t = time.time()
    rc = run(["xcodebuild", "-resolvePackageDependencies"] + how(step)[:4] + ["-derivedDataPath", DERIVED + ("-mac" if step.get("mac") else "")],
             os.path.join(OUT, "resolve.log"), 1200)
    say("PACKAGES exit", rc, "took %.1fm" % ((time.time() - t) / 60), "at", clock())


def hogs(when):
    """Names what uses the machine, so a slow job explains itself."""
    try:
        rows = []
        for l in subprocess.run(["ps", "-A", "-c", "-r", "-o", "%cpu=", "-o", "comm="], capture_output=True, text=True).stdout.split("\n"):
            f = l.split(None, 1)
            if len(f) == 2:
                rows.append("%s%% %s" % (f[0], f[1]))
        say("BUSY", when, "|", "; ".join(rows[:7]), "| load %.1f" % os.getloadavg()[0], "| at", clock())
    except Exception as e:  # never let the helper stop the job
        say("BUSY", when, repr(e)[:100])


def boot_early():
    """Starts the simulator at once, beside the packages and the build, so its first work is done when the tests start."""
    t = time.time()
    a = run(["xcrun", "simctl", "boot", SIM], os.path.join(OUT, "boot.log"), 600)
    b = run(["xcrun", "simctl", "bootstatus", SIM, "-b"], os.path.join(OUT, "bootstatus.log"), 900)
    say("SIMULATOR start exit", a, "status exit", b, "took %.1fm" % ((time.time() - t) / 60), "at", clock())


def wait_boot():
    if not wait_boot.done and boot_early.thread:
        boot_early.thread.join(900)
        hogs("before the first test")
    wait_boot.done = True


boot_early.thread = None
wait_boot.done = False

NAME = r"'-?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]?'"
# Not tied to the start of a line: when the app prints without a line end, the result stands behind its words.
CASE = re.compile(r"Test [Cc]ase " + NAME + r" (passed|failed|skipped)(?: on '[^']*')? \(([0-9.]+) seconds\)")
BEGUN = re.compile(r"Test [Cc]ase " + NAME + r" started")
FAIL = re.compile(r"(/[^:]+?):(\d+): error: -?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]? : (.*)$")
SKIP = re.compile(r"(/[^:]+?):(\d+): (?:error: )?-?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]? : Test skipped(?: - )?(.*)$")
LATE = re.compile(r"Test Case '-?\[?(?:\w+\.)?(\w+) (\w+)\]?' exceeded execution time allowance of ([^.]+)\.")
LISTED = re.compile(r"^\s+(?:-\[)?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[. /]([A-Za-z0-9_]+)(?:\(\))?\]?\s*$")
CRASH = re.compile(r"(Restarting after unexpected exit|Fatal error|crashed|exceeded execution time allowance)")
TABLE = re.compile(r"WALK14341_MAC_(BEGIN|END)")


def parse(log):
    """(class -> test -> state, seconds per test, messages, turns, why skipped, begun and never ended, notes)"""
    res, secs, msg, tries, why, begun, notes, table = {}, {}, {}, {}, {}, {}, [], []
    listed = inside = False
    for line in open(log, errors="replace"):
        line = line.rstrip("\n")
        if "est case '" in line or "est Case '" in line:
            for m in BEGUN.finditer(line):
                begun[(m[1], m[2])] = begun.get((m[1], m[2]), 0) + 1
            for m in CASE.finditer(line):
                k = (m[1], m[2])
                tries.setdefault(k, []).append(m[3])
                begun[k] = begun.get(k, 1) - 1
                # a test that is run several times counts as failed when one of its turns failed
                res.setdefault(m[1], {})[m[2]] = "failed" if "failed" in tries[k] else m[3]
                secs[k] = secs.get(k, 0) + float(m[4])
            m = LATE.search(line)
            if m:
                res.setdefault(m[1], {})[m[2]] = "failed"
                msg.setdefault((m[1], m[2]), []).append("ran past the limit of %s" % m[3])
        m = SKIP.search(line) if ": Test skipped" in line else None
        if m:
            why[(m[3], m[4])] = "%s:%s %s" % (os.path.basename(m[1]), m[2], m[5].strip())
        elif ": error: " in line:
            m = FAIL.search(line[:20000])
            if m:
                msg.setdefault((m[3], m[4]), []).append("%s:%s %s" % (os.path.basename(m[1]), m[2], m[5].strip()))
        if len(notes) < 12 and len(line) < 2000 and CRASH.search(line):
            notes.append(line.strip()[:260])
        # xcodebuild's own list at the end also names a test that took the app down and has no line of its own
        if line.strip() == "Failing tests:":
            listed = True
            continue
        if listed:
            m = LISTED.match(line)
            if m:
                if res.get(m[1], {}).get(m[2]) != "failed":
                    msg.setdefault((m[1], m[2]), []).append("named in xcodebuild's own list of failing tests, without a result line")
                res.setdefault(m[1], {})[m[2]] = "failed"
            elif line.strip() and not line.startswith(("\t", " ")):
                listed = False
        m = TABLE.search(line) if "WALK14341_MAC_" in line else None
        if m:
            inside = m[1] == "BEGIN"
        elif inside and line.strip():
            table.append(line.strip()[:300])
    open_ = sorted("%s.%s" % k for k, n in begun.items() if n > 0 and k[1] not in res.get(k[0], {}))
    return res, secs, msg, tries, why, open_, notes, table


def pictures(label):
    if not os.path.isdir(SHOTS):
        return
    for name in sorted(os.listdir(SHOTS)):
        key = (label.split("-")[0], name)
        if name not in (CFG.get("pictures") or []) or key in pictures.sent:
            continue
        pictures.sent.add(key)
        path = os.path.join(SHOTS, name)
        size = os.path.getsize(path)
        data = base64.b64encode(open(path, "rb").read()).decode() if size < 900000 else ""
        parts = [data[i:i + 150] for i in range(0, len(data), 150)]
        say("PICTURE", label, name, size, "bytes in", len(parts), "pieces")
        for i, x in enumerate(parts):
            print("SWEEPPNG %s/%s %d/%d %s" % (label, name, i + 1, len(parts), x))
        sys.stdout.flush()
    shutil.rmtree(SHOTS, ignore_errors=True)


pictures.sent = set()


def switch_off(label):
    """Some test classes switch the simulator's accessibility tree on and leave it on for whoever comes next, and
    others read that tree without asking for it. Every start of the tests finds it off, as on a new phone."""
    def ask(*a):
        r = subprocess.run(["xcrun", "simctl", "spawn", SIM, "defaults"] + list(a), capture_output=True, text=True, timeout=25)
        return r.stdout.strip()
    try:
        was = ask("read", "com.apple.Accessibility", "AutomationEnabled") or "not set"
        if was not in ("0", "not set"):
            ask("write", "com.apple.Accessibility", "AutomationEnabled", "-bool", "false")
            say("SWITCH", label, "the accessibility tree was left on:", was, "| now", ask("read", "com.apple.Accessibility", "AutomationEnabled"))
        else:
            say("SWITCH", label, "the accessibility tree is off:", was)
    except Exception as e:  # never let the helper stop the job
        say("SWITCH", label, repr(e)[:120])


def test_once(label, step, classes, limit, allow=300, times=1, env=None):
    log = os.path.join(OUT, "tests-%s.log" % label)
    t = time.time()
    if not step.get("mac"):
        wait_boot()
        switch_off(label)
        limit -= time.time() - t
    t = time.time()
    rc = run(["xcodebuild", "test-without-building"] + how(step)
             + ["-only-testing:%s/%s" % (target(step), c) for c in classes]
             + ["-parallel-testing-enabled", "NO"] + (["-test-iterations", str(times)] if times > 1 else [])
             + ["-test-timeouts-enabled", "YES", "-maximum-test-execution-time-allowance", str(allow),
                "-collect-test-diagnostics", "never"], log, limit, dict(ENV, **(env or {})))
    res, secs, msg, tries, why, open_, notes, table = parse(log)
    n = {s: sum(1 for c in res.values() for x in c.values() if x == s) for s in ("passed", "failed", "skipped")}
    asked = {c.split("/")[0] for c in classes}
    say("TESTS", label, "exit", rc, "classes", len(res), "of", len(asked), "tests", sum(n.values()), "passed", n["passed"],
        "failed", n["failed"], "skipped", n["skipped"], "took %.1fm" % ((time.time() - t) / 60), "at", clock())
    bad = sorted("%s.%s" % (c, x) for c, v in res.items() for x, s in v.items() if s == "failed")
    flag("notice", "TESTS", label, "classes %d of %d" % (len(res), len(asked)), "passed", n["passed"], "failed", n["failed"],
         "skipped", n["skipped"], "at", clock())
    if bad:
        flag("warning", "FAILED", label, " ".join(bad))
    if (rc == 0) != (not bad) and rc != "TIMEOUT":
        say("ODD", label, "exit", rc, "with", len(bad), "failed tests")
    per = {}
    for (c, x), s in secs.items():
        per[c] = per.get(c, 0) + s
    say("SECONDS", label, "sum %d" % sum(per.values()), " ".join("%s=%.1f" % (c, s) for c, s in sorted(per.items(), key=lambda y: -y[1]) if s >= 0.2))
    if times > 1:
        for (c, x), turns in sorted(tries.items()):
            say("REPEAT", label, "%s.%s" % (c, x), "passed", turns.count("passed"), "of", len(turns), "turns:", " ".join(turns))
    if rc == "TIMEOUT":
        hogs("when time ran out")
        say("CUT", label, "running at the end:", " ".join(open_[:5]) or "nothing seen")
    for c in sorted(res):
        say("EACH", label, c, " ".join("%s=%s" % (x, "ok" if s == "passed" else s) for x, s in sorted(res[c].items())))
        for x, s in sorted(res[c].items()):
            if s == "failed":
                for m in (msg.get((c, x)) or ["(no message)"])[:4]:
                    say("FAILED", label, c + "." + x, "|", m[:600])
    for c, x in sorted(why):
        say("SKIPPED TEST", label, c + "." + x, "|", why[(c, x)][:400])
    for l in notes:
        say("NOTE", label, l)
    for l in table:
        say("TABLE", label, "|", l)
    if not res:
        for l in open(log, errors="replace").read().splitlines()[-30:]:
            say("TAIL", label, l[:300])
    pictures(label)
    return rc, res, secs


def lacking(classes, res, expect):
    """Classes with fewer results than the source has tests."""
    return [c for c in classes if "/" not in c and len(res.get(c, {})) < expect.get(c, 1)]


def merge(into, more):
    for c, tests in more.items():
        for x, s in tests.items():
            old = into.setdefault(c, {}).get(x)
            into[c][x] = "failed" if "failed" in (old, s) else s


def test(label, step, classes, limit, allow=300, times=1):
    """Runs the classes. A class that ends with fewer results than it has tests is run once more by itself."""
    if not classes or limit < 60:
        say("TESTS", label, "not run,", "no time left" if classes else "nothing to run", clock())
        return {}, {}
    end = time.time() + limit
    expect = step.get("expect") or {}
    rc, res, secs = test_once(label, step, classes, limit, allow, times)
    if times == 1:
        short = lacking(classes, res, expect)
        if short and rc != "TIMEOUT" and end - time.time() > 90:
            say("AGAIN", label, "fewer results than tests in", " ".join("%s=%d/%d" % (c, len(res.get(c, {})), expect.get(c, 1)) for c in short))
            _, more, s2 = test_once(label + "-again", step, short, end - time.time(), allow)
            merge(res, more)
            for k, s in s2.items():
                secs.setdefault(k, s)
        short = lacking(classes, res, expect)
        if short:
            say("SHORT", label, " ".join("%s=%d/%d" % (c, len(res.get(c, {})), expect.get(c, 1)) for c in short))
            if rc != "TIMEOUT":
                odd.setdefault(step["key"], set()).update(short)
    return res, secs


seen, took, odd, fresh = {}, {}, {}, {}


def failing(res):
    return sorted((c, x) for c, r in res.items() for x, s in r.items() if s == "failed")


def record(key, res, secs):
    merge(seen.setdefault(key, {}), res)
    took.setdefault(key, {}).update(secs)


def turns(key, step, names, keep):
    """Three more turns for a failure nobody has seen on plain master, so an unsteady test shows itself."""
    need = 75 + 3 * sum(took.get(key, {}).get(k, 20) for k in names)
    if names and left() - keep > need:
        test_once("%s-turns" % key, step, ["%s/%s" % k for k in names], min(need * 2, left() - keep - 30), times=3)
    elif names:
        say("TURNS not run, no time:", key, " ".join("%s.%s" % k for k in names))


def one_step(step):
    key, keep = step["key"], step.get("reserve", 0) * 60
    pairs, news, lost = [], [], []
    if step.get("baseline_of"):
        pairs = sorted({k for b in step["baseline_of"] for k in failing(seen.get(b, {}))})
        news = sorted({k for b in step["baseline_of"] for k in fresh.get(b, [])})
        lost = sorted({c for b in step["baseline_of"] for c in odd.get(b, ())})
        if not pairs and not lost and not step.get("sets"):
            say("BASELINE not needed: nothing failed in", " ".join(step["baseline_of"]), clock())
            return
    if left() < step.get("need_minutes", 8) * 60:
        say("SKIPPED, no time left:", step["name"], clock())
        return
    before = current
    touched = sync(step["sha"], step["name"])
    twin = step.get("same_build_as")
    if twin and build_step.last == twin and not [f for f in touched if f.startswith("ios/")]:
        # the app and its tests come from ios/ alone, so the build of the tree before is the build of this tree too
        say("SAME BUILD", key, "keeps the build of", twin, "| the folder ios is", git("rev-parse", before + ":ios").strip()[:10], "there and",
            git("rev-parse", step["sha"] + ":ios").strip()[:10], "here | files that differ:", len(touched), " ".join(touched)[:1500])
    elif build_step(step) != 0:
        say("NOT BUILT", key, clock())
        return
    build_step.last = key
    if not step.get("mac"):
        # every tree starts like a new phone: nothing stays from the tree before
        wait_boot()
        say("removed", APP, "exit", run(["xcrun", "simctl", "uninstall", SIM, APP], os.path.join(OUT, "uninstall.log"), 60))
    sets = step.get("sets") or []
    first = [s for s in sets if s.get("first")]
    run_sets(first, step, key, keep)
    if (pairs or lost) and not step.get("reds_in_sets"):
        baseline(step, key, keep, pairs, lost, news)
    run_sets([s for s in sets if s not in first], step, key, keep)
    if not step.get("baseline_of"):
        fresh[key] = [k for k in failing(seen.get(key, {})) if "%s.%s" % k not in HINT]
        turns(key, step, fresh[key], keep)


def baseline(step, key, keep, pairs, lost, news):
    """Plain master is asked for every test that failed: first the test alone, and when it passes alone, once more
    inside its whole class, because that is how it ran on the head."""
    there = step.get("expect") or {}
    absent = [] if step.get("only_tests") else sorted(({c for c, _ in pairs} | set(lost)) - set(there))
    if absent:
        say("NEW CLASS, not on plain master:", " ".join(absent))
    pairs = [k for k in pairs if k[0] not in absent and k[1] not in seen.get(key, {}).get(k[0], {})]  # not what a whole set has just answered
    lost = [c for c in lost if c not in absent]
    news = [k for k in news if k[0] not in absent]
    say("BASELINE for", len(pairs), "tests that failed before:", " ".join("%s.%s" % k for k in pairs), "| classes without a full result:", " ".join(lost) or "none")
    if pairs:
        res, secs = test("%s-red" % key, step, ["%s/%s" % k for k in pairs], left() - 45 - keep)
        record(key, res, secs)
    if not step.get("only_tests"):
        now = seen.get(key, {})
        whole = sorted({c for c, x in pairs if now.get(c, {}).get(x) != "failed"} | set(lost))
        if whole:
            res, secs = test("%s-class" % key, step, whole, left() - 45 - keep)
            record(key, res, secs)
    turns(key, step, news, keep)


def run_sets(sets, step, key, keep):
    for s in sets:
        room = left() - 45 - keep
        if room < max(100, s.get("least", 0) * 60):
            say("SET LEFT OUT, no time:", key, s["name"], clock())
            continue
        res, secs = test("%s-%s" % (key, s["name"]), step, s["classes"], min(s.get("minutes", 6) * 60, room), s.get("allow", 300), s.get("times", 1))
        if s.get("times", 1) == 1:
            record(key, res, secs)


def main():
    threading.Thread(target=watchdog, daemon=True).start()
    if LIMIT < 600:
        say("TOO LATE to begin, the lane belongs to the nightly soon")
        return 0
    say("start", clock(), "may run for %.0f minutes" % (LIMIT / 60), "head", HEAD[:10], "master", CFG["master"], "|", " ".join("#%s=%s" % x for x in sorted(CFG["heads"].items())))
    if any(not s.get("mac") for s in CFG["steps"]):
        boot_early.thread = threading.Thread(target=boot_early, daemon=True)
        boot_early.thread.start()
    resolve(CFG["steps"][0])
    for step in CFG["steps"]:
        one_step(step)
    say("done", clock())
    return 0


if __name__ == "__main__":
    sys.exit(main())
SWEEP_PY_END
xcodebuild -version > "$OUT/toolchain.txt"; stamp "xcode $(tr '\n' ' ' < "$OUT/toolchain.txt")"
stamp "macOS $(sw_vers -productVersion) $(uname -m), cores $(sysctl -n hw.ncpu)"
SIM_UDID=none
if [[ "yes" == yes ]]; then
  SDK_VERSION="$(xcrun --sdk iphonesimulator --show-sdk-version)"
  xcrun simctl list --json > "$OUT/simulators.json"; stamp "listed simulators"
  python3 - "$OUT/simulators.json" "$SDK_VERSION" > "$OUT/destination-spec.txt" <<'PY'
import json, re, sys
from pathlib import Path
info = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
target = sys.argv[2].split(".")[:2]
runtimes = sorted(
    (r for r in info.get("runtimes", []) if r.get("isAvailable") and ".iOS-" in r.get("identifier", "")),
    key=lambda r: (
        1 if r.get("version", "").split(".")[:2] == target else 0,
        1 if r.get("version", "").split(".")[:1] == target[:1] else 0,
        tuple(int(v) for v in r["version"].split(".") if v.isdigit()),
        1 if re.fullmatch(r".*\.iOS-\d+-\d+", r["identifier"]) else 0,
    ),
    reverse=True,
)
for runtime in runtimes:
    found = []
    for device in info.get("devices", {}).get(runtime["identifier"], []):
        kind = device.get("deviceTypeIdentifier", "")
        if device.get("isAvailable") and "iPhone" in kind:
            found.append((0 if "Duo" in kind else 1, kind, runtime["identifier"]))
    if found:
        found.sort(key=lambda item: item[0], reverse=True)
        print(found[0][1])
        print(found[0][2])
        raise SystemExit(0)
raise SystemExit("No available iPhone simulator matching SDK " + sys.argv[2])
PY
  SIM_UDID="$(xcrun simctl create "sweep-$$" "$(sed -n '1p' "$OUT/destination-spec.txt")" "$(sed -n '2p' "$OUT/destination-spec.txt")")"
  stamp "made a simulator $(tr '\n' ' ' < "$OUT/destination-spec.txt")"
fi
export SWEEP_ROOT="$ROOT" SWEEP_OUT="$OUT" SWEEP_DERIVED="$DERIVED" SIM_UDID SWEEP_CFG="$OUT/sweep.json"
python3 "$OUT/mac_run.py"
SWEEP_EXIT=$?
# Leave a quiet machine to the steps that follow, or the log is lost.
(
  for name in xcodebuild swift-frontend launchd_sim update_dyld_sim_shared_cache; do sudo -n pkill -9 "$name"; done
  sudo -n pkill -9 -f CoreSimulator
) > /dev/null 2>&1 &
CLEAN=$!
for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do kill -0 "$CLEAN" 2>/dev/null || break; sleep 3; done
echo "SWEEP ended at $(( $(date +%s) - SWEEP_T0 ))s"
exit "$SWEEP_EXIT"
