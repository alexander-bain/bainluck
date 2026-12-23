#!/bin/bash
# Scratch only (throwaway branch, never merged). Stands in for the Watch journey script on this branch:
# builds and tests the trees named below on this disposable machine and prints what happened.
# It reads this repository only, and the app's own guard keeps tests away from production.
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
{"master": "252725ac45ee8ada85dc0ee221f70b561af77586", "pulls": ["16441", "16446", "16453", "16454", "16462", "16464", "16467", "16479", "16490", "16475"], "heads": {"16441": "94e2bbc73d6117ab43075dd57a2d15256ff9a263", "16446": "cc534bdf9e7180d4215a317091e71c4cbdcd3c4e", "16453": "ab28894c7ba4ce72e156499a121f821344b3919c", "16454": "dfd31cb69e04ca50520d7526b45a775822ade084", "16462": "7b224570c1ca129d1f302ae3628bb4c71f8afa72", "16464": "4b2c22b317599eec1335b954bd2ab9497e191912", "16467": "46006b2afadb7e9df88eca186bdd82412c9a5532", "16479": "5d633bc316eae29175c93d59bfba3ae9fed88a03", "16490": "026f41c0344e972688fd16ffad9e2e329d2df29d", "16475": "dda4db4674f528d989bed782262bab2d18122add"}, "files": {"ios/Bain Luck/Bain Luck/Components/TeamLogoView.swift": ["16441"], "ios/Bain Luck/Bain Luck/Utilities/FirstRunChecklistModels364A.swift": ["16441", "16462"], "ios/Bain Luck/Bain Luck/Utilities/TwoOutcomePairDisplay15205.swift": ["16441"], "ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift": ["16441"], "ios/Bain Luck/Bain Luck/Views/MyStuffLandingView295A.swift": ["16441", "16462", "16479"], "ios/Bain Luck/BainLuckTests/VoiceOverOneStop13724Tests.swift": ["16441"], "ios/Bain Luck/Bain Luck/Components/EvolutionChartView.swift": ["16446", "16462", "16464", "16475"], "ios/Bain Luck/BainLuckTests/ASparseWindowKeepsItsRangeControls7350Tests.swift": ["16446", "16475"], "ios/Bain Luck/Bain Luck/ViewModels/DailyGameViewModel12619.swift": ["16453"], "ios/Bain Luck/BainLuckTests/PlayDoorWelcomeBack15310Tests.swift": ["16453"], "ios/Bain Luck/Bain Luck/Components/FuturesAtlasPresentation11666.swift": ["16454", "16462", "16464", "16479", "16475"], "ios/Bain Luck/BainLuckTests/FuturesUnpricedInPlayLeads15378Tests.swift": ["16454"], "ios/Bain Luck/Bain Luck/AppClip12307/ClipInvocation12307.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ChartReadoutPhase9483.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/DailyGameGroupBoardCard12619.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlas11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasChartMarks11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasCombatCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasCricketCards11666.swift": ["16462", "16464"], "ios/Bain Luck/Bain Luck/Components/EventAtlasFootballCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasLacrosseDartsSquashCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasMlbCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasNhlCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasRugbyAflCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasSoccerCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasSoccerStoryCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasStoryCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasTennisCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/GamePlayCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/GroupingMachineryViews12288.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/LiquidityMarkView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/LivePriceChangeFeedback.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/MakeBainLuckYoursCard14536.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/OddsChartView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/PlayerPropsCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/PlayerStatCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ProjectedFinalPointsChartView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/RelativeTimeText.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ResolutionCard.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/SourceMarkView12581.swift": ["16462", "16467"], "ios/Bain Luck/Bain Luck/Components/StatusBadge.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/TennisChartReading9483.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/VisibleLivePriceStatusView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Intents/ProbabilityAnswer10873.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/CalibrationCorrections.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/CalibrationStaleness.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/DiscoverPullRefreshNotice.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/EventSportHeadlines12472.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/EvolutionArchiveProvenance683.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/FormattingUtilities.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/LivePregameComparison11296.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/LiveUpdateStream10090.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/PlayerPropsFamily.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/RacingFieldPageAdapter10868.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/TournamentHubPresentation.swift": ["16462"], "ios/Bain Luck/Bain Luck/ViewModels/CalibrationViewModel.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/BugReportView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/CalibrationView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/DiscoverView.swift": ["16462", "16464"], "ios/Bain Luck/Bain Luck/Views/EventDetailView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/FriendChallengeView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/FuturesDetailView.swift": ["16462", "16479"], "ios/Bain Luck/Bain Luck/Views/MyStuffView.swift": ["16462", "16479"], "ios/Bain Luck/Bain Luck/Views/PoliticsView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedItemOpenIntent12305.swift": ["16462"], "ios/Bain Luck/BainLuckTests/APullOnDiscoverCompletesAndSaysSo7074Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ARefreshReportsItsOwnOutcome7170Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/AccountPitchCard14536Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/AppClip12307Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CalibrationCensoredSourceRow6211Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CalibrationRowOrderingTests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ChartReadoutNamesPhaseAndTime9483Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ChartSingleClock12628Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CompactGameCard12616Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/DailyGameLargestText14822A8Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasHeadlineE1_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasMlbCardsE6a_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasNhlCardsE6b_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasSoccerCardsE6c_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasSoccerStoryCards11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasTennisCardsE6d_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EvolutionArchiveProvenance683Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/Fixtures/ruled_out_words_14669.json": ["16462"], "ios/Bain Luck/BainLuckTests/FooterRefreshSaysWhatItIsDoing1472Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/FuturesAgeAndCanonicalHistory12633Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/FuturesAtlasPresentation11666Tests.swift": ["16462", "16479"], "ios/Bain Luck/BainLuckTests/LiveUpdatePopover12938Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/MarketDetailsPlainCopy14194Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/MyStuffPinnedStability14337Tests.swift": ["16462", "16479"], "ios/Bain Luck/BainLuckTests/MyStuffTeamFuturesFailure13552Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/NoRuledWordsAndVoiceOverParity14701Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ReadableCompactEventMarkets10830Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/SourceMarkAndAge12578Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/SuspendedNoResult563A14432Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TennisRecordedChanceBeforeScheduledStart9483Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TheEventPageEkgBeatsOnlyOnEvidence10090Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TheEventPageGivesTheChartTheRoom10830Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TournamentHubPresentationTests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/WatchFutures846Tests.swift": ["16462"], "ios/Bain Luck/BainLuckUITests/AReaderCanSeeTheFooterRefreshWorking1472Tests.swift": ["16462"], "ios/Bain Luck/BainLuckUITests/AReaderCanSwipeAndRefreshDiscoverTests.swift": ["16462"], "ios/Bain Luck/BainLuckWatch Watch App/WatchFutureDetailView15195.swift": ["16462"], "ios/Bain Luck/Bain Luck/Bain_LuckApp.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/CardContextMenu.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/ChartScaleRule201.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/EventPropsMatrixView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/LadderCardView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Intents/IntentRouteCloser10873.swift": ["16464"], "ios/Bain Luck/Bain Luck/Models/GroupingMachineryModels12288.swift": ["16464"], "ios/Bain Luck/Bain Luck/Models/LiveCollections16165.swift": ["16464"], "ios/Bain Luck/Bain Luck/Services/ContainerHubService.swift": ["16464"], "ios/Bain Luck/Bain Luck/Services/NavigationCoordinator.swift": ["16464"], "ios/Bain Luck/Bain Luck/Spotlight/SpotlightHooks10874.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/DiscoverCardVisuals.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/EventPropsMatrixSelection.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/SetShareSheetPresenter13103.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/ShareURLs.swift": ["16464"], "ios/Bain Luck/Bain Luck/ViewModels/ContainerHubViewModel.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/ContainerHubView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/SharedLinkArrivalView212A.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/TeamDetailView.swift": ["16464"], "ios/Bain Luck/BainLuckTests/BadgeLettersResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/ContainerHubNavigationTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/ContainerHubServiceTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DarkTeamInk13764Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverCachedPhotoFlash13670Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverGroupBanner12840Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverGroupedCardsSwipeAndActionBar14193Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/EventPropsMatrix10236Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/IntentRouteCloser10873Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/OutgoingShareURLAndAnalytics14758Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/Ruling201ChartScaleAndHeaderTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/SetShareButton13103Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/TextSitesResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/UniversalLinkCollections13103Tests.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/DistributionCardView.swift": ["16467"], "ios/Bain Luck/Bain Luck/Models/SourceMark12581.swift": ["16467"], "ios/Bain Luck/BainLuckTests/FilmAndDistributionPosters15079Tests.swift": ["16467"], "ios/Bain Luck/BainLuckTests/SourceSheetRecordedTime13263Tests.swift": ["16467"], "ios/Bain Luck/Bain Luck/Models/RodeoAndShowdownModels14919.swift": ["16479"], "ios/Bain Luck/Bain Luck/Services/DailyGameCardRating15018.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/RodeoCopy14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/RodeoRules14919.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/Search840D.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/MyStuffLandingViewModel295A.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/RodeoViewModel14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/SavedPinContentViewModel.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/RodeoView14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/SearchView.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownLinkRoundView15350.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownSharePlayViews15250.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownView14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedGameHeadlineWidget12616.swift": ["16479"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedWidgetReading10875.swift": ["16479"], "ios/Bain Luck/BainLuckMessages/MessagesShowdownView15351.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Fixtures/rodeo_and_showdown_parity_14919_fixture.json": ["16479"], "ios/Bain Luck/BainLuckTests/Rodeo14973Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/RodeoAndShowdownRules14919Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/RodeoPureLuck15557Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Search840DTests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Showdown14973Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/WidgetFeedDecodeTests.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/BainLuckWidget.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/LiveGamesWidget.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/SavedWidgetLooks12466.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/WidgetAPIClient.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/WidgetFeedDecoding.swift": ["16479"], "ios/Bain Luck/Bain Luck/Services/APIClient.swift": ["16490"], "ios/Bain Luck/Bain Luck/ViewModels/TasteArenaViewModel.swift": ["16490"], "ios/Bain Luck/Bain Luck/Views/TasteArenaView.swift": ["16490"], "ios/Bain Luck/Bain Luck/Models/FuturesModels.swift": ["16475"], "ios/Bain Luck/Bain Luck/Utilities/EvolutionFullRange683.swift": ["16475"], "ios/Bain Luck/Bain Luck/Utilities/VerifiedTitleHistory10244.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartBackgroundHistory14465Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartCard14887Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartOpensOnItsWholeHistory14007Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/NoFirstScreenPicker192ATests.swift": ["16475"], "ios/Bain Luck/BainLuckUITests/AReaderCanReachOlderPricesFromASparseChart7350Tests.swift": ["16475"]}, "extra": [{"sha": "be525ac15268177012111223ffa3cb9572221c20", "key": "master", "name": "plain master", "classes": [], "need_minutes": 6, "mac": false, "pics": ["SweepPicHChartRangeTests"], "shots": "before", "groups": null, "leave_minutes": 0, "first": ["CutoffsAndSetNoun13386Tests", "DiscoverCachedPhotoFlash13670Tests", "FirstRunChecklist364ATests", "FooterRefreshSaysWhatItIsDoing1472Tests", "GameCardAX5Layout466ATests", "GroupingMachinery12288Tests"], "first_minutes": 7, "env": {"TEST_RUNNER_BUILDER_C_RENDER_13386_DIR": "/tmp/sweep1223/out"}}, {"sha": "0189a83574f83c44754ef64b73f7fe86a0392767", "key": "joined", "name": "plain master with all ten app pull requests, #16462 at 7b224570c1 and #16464 at 4b2c22b317", "classes": [], "need_minutes": 6, "mac": false, "pics": ["SweepPicHChartRangeTests"], "shots": "after", "groups": [["EventAtlasGolfTournament11666Tests", "FuturesStreamingTests", "GolfInProgressNotFinal13391Tests", "GolfLiveHeadlineSat2FTests", "IPadAndMacPassSat7Tests", "MarketChanceLabel14518Tests", "MarketChartCard14887Tests", "MarketChartFastLoad14373Tests", "MarketChartOpensOnItsWholeHistory14007Tests", "MarketDetailsPlainCopy14194Tests", "MarketRefreshHoldStill14341Tests", "NoFirstScreenPicker192ATests", "NumericSuffixDecodeTests", "NumericSuffixRenderTests", "NumericalMarketScaleOrder228Tests", "RacingFieldPageAdapter10868Tests", "ReviewPromptPolicy12304Tests", "Ruling201ChartScaleAndHeaderTests", "SettlementResultMarks10955Tests", "SubOnePercentEveryNumberedRowTests", "TheEvolutionCardFitsTheScreenAtEveryTypeSize4445Tests", "TheScrubReachesTheRetainedReadings7547Tests", "TheSumLineRefusesAFieldThatIsNotOneQuestion8158Tests", "TheWidestChartAsksForTheWholeRecoveredHistory683Tests", "VerifiedTitleConsumer9387Tests", "VerifiedTitleHistory10244Tests", "WalkRoundTwoStress14341Tests"], ["DailyFinishedGroupHoldStill14341Tests", "DailyGame12619Tests", "DailyGameBackTomorrowPendingE2_15268Tests", "DailyGameBetCheck632Tests", "DailyGameBoardBlock15642Tests", "DailyGameBoardParity858ATests", "DailyGameBoards15024Tests", "DailyGameCall295Tests", "DailyGameCardByCardCall250Tests", "DailyGameChecklistDecision728Tests", "DailyGameDisabledLockInContrastTests", "DailyGameFirstRunCalls240_241_15198Tests", "DailyGameGroupBoard12619Tests", "DailyGameMorningReminder14725Tests", "DailyGameOfflineDotBadgeJob3Tests", "DailyGameRevealCall249Tests", "DailyGameRevealPrompt862BTests", "DailyGameRoastAndStepStrip14803Tests", "DailyGameScoreCurve704ATests", "DailyGameSlice1Postgame12619Tests", "DailyGameSliderStepButtons15315Tests", "DailyGameWinChanceA9Tests", "DailyGameWiringCalls211_213_218Tests", "DailyResultsRebuild15642Slice1Tests", "OpenCardContextCall311Tests", "PlayDoor14973Tests", "PlayDoorReminder15236Tests", "PlayDoorStats15594Tests", "PlayDoorWelcomeBack15310Tests", "PureLuckFace716ATests", "PureLuckFacesHoldStillSweepCall406Tests", "ChecklistPreferencesExit14351Tests", "MyStuffIPadRowWidth13770Tests", "MyStuffLandingStability14107Tests", "MyStuffLogoTruth14350Tests", "MyStuffPullDownLayout13661Tests", "MyStuffTeamFuturesFailure13552Tests", "MyStuffVsSportsCardParity15829Tests", "NHLTeamLogoFallback12730Tests", "ProjectedFinalPendingDash815ATests", "SearchRelatedGameListing10298Tests", "SectionHeaderAX5NoWordBreakTests", "ShareCardAbbrAndDarkCrest13213Tests", "TeamAvatarLadderTests", "TeamLogoBadgeTests", "TextSitesResolveTeamColourThroughTheFloor7036Tests", "TwoOutcomeBothPercents15205Tests", "VoiceOverOneStop13724Tests", "VoiceOverWeekScreensSweep13662Tests", "WelcomeOnboardingPublishesNoStatistic7580Tests"]], "leave_minutes": 0, "first": ["CutoffsAndSetNoun13386Tests", "DiscoverCachedPhotoFlash13670Tests", "FirstRunChecklist364ATests", "FooterRefreshSaysWhatItIsDoing1472Tests", "GameCardAX5Layout466ATests", "GroupingMachinery12288Tests"], "first_minutes": 7, "env": {"TEST_RUNNER_BUILDER_C_RENDER_13386_DIR": "/tmp/sweep1223/out"}}], "only_steps": true, "limit_minutes": 31, "workers": 2, "variants": [], "suspects": [], "new": [], "core": [], "wide": [], "pics": [], "scratch_in_trees": true}
SWEEP_JSON_END
cat > "$OUT/sweep_run.py" <<'SWEEP_PY_END'
#!/usr/bin/env python3
"""Scratch only (throwaway branch, never merged): build the merged iPhone branches, run the affected
tests, draw the pictures, then do the same on plain master in the same build folder, and print it all."""
import base64, json, os, re, shutil, signal, subprocess, sys, threading, time

ROOT = os.environ["SWEEP_ROOT"]
OUT = os.environ["SWEEP_OUT"]
DERIVED = os.environ["SWEEP_DERIVED"]
SIM = os.environ["SIM_UDID"]
T0 = float(os.environ["SWEEP_T0"])
CFG = json.load(open(os.environ.get("SWEEP_CFG") or os.path.join(ROOT, "tools", "sweep.json")))
LIMIT = CFG.get("limit_minutes", 86) * 60
SHOTS = "/tmp/sweep1223/out"
COMMON = [
    "-project", ROOT + "/ios/Bain Luck/Bain Luck.xcodeproj", "-scheme", "BainLuckTests",
    "-configuration", "Debug", "-destination", "platform=iOS Simulator,id=" + SIM,
    "-derivedDataPath", DERIVED, "CODE_SIGNING_ALLOWED=NO", "COMPILER_INDEX_STORE_ENABLE=NO",
    "OTHER_SWIFT_FLAGS=$(inherited) -Xfrontend -disable-sandbox",
]


MAC = [
    "-project", ROOT + "/ios/Bain Luck/Bain Luck.xcodeproj", "-scheme", "BainLuckMacTests",
    "-configuration", "Debug", "-destination", "platform=macOS,arch=arm64",
    "-derivedDataPath", DERIVED + "-mac", "CODE_SIGNING_ALLOWED=NO", "COMPILER_INDEX_STORE_ENABLE=NO",
    "OTHER_SWIFT_FLAGS=$(inherited) -Xfrontend -disable-sandbox",
]
PACIFIC = {"TEST_RUNNER_TZ": "America/Los_Angeles"}


def say(*parts):
    print("SWEEP", *parts, flush=True)


def watchdog():
    """The log of a job that the runner cuts off is lost, so this stops the job first."""
    time.sleep(max(1, LIMIT + 40 - (time.time() - T0)))
    print("SWEEP WATCHDOG out of time, stopping here at %.1fm" % ((time.time() - T0) / 60), flush=True)
    subprocess.run(["pkill", "-9", "xcodebuild"], capture_output=True)
    os._exit(3)


def left():
    return LIMIT - (time.time() - T0)


def clock():
    return "%.1fm" % ((time.time() - T0) / 60)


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


def is_scratch(path):
    return os.path.basename(path).startswith("Sweep")


def fetch(sha):
    for n in range(4):
        try:
            git("fetch", "-q", "--depth", "1", "origin", sha)
            return
        except RuntimeError as e:
            say("fetch retry", n, e)
            time.sleep(5 * (n + 1))
    raise RuntimeError("could not fetch " + sha)


holes = set()


def stub(path):
    with open(os.path.join(ROOT, path), "w") as f:
        f.write("// not in this tree\n")


def sync(sha, name):
    """Make ios/ the tree of `sha`, touching only files that differ. A Swift file that is not in that
    tree becomes an empty file, so the compiler keeps its incremental state."""
    global current
    fetch(sha)
    raw = git("diff", "--name-status", "--no-renames", "-z", current, sha, "--", "ios", binary=True).decode("utf8")
    parts = [x for x in raw.split("\0") if x]
    n = 0
    for status, path in zip(parts[::2], parts[1::2]):
        if is_scratch(path) and not CFG.get("scratch_in_trees"):
            continue
        full = os.path.join(ROOT, path)
        if status == "D":
            if path.endswith(".swift") and getattr(build, "count", 0):
                stub(path)
            elif os.path.exists(full):
                os.remove(full)
        else:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            data = git("cat-file", "blob", sha + ":" + path, binary=True)
            with open(full, "wb") as f:
                f.write(data)
        n += 1
    for path in sorted(holes):
        # a test file that did not compile in the step before gets another chance in this tree
        try:
            data = git("cat-file", "blob", sha + ":" + path, binary=True)
        except RuntimeError:
            continue
        with open(os.path.join(ROOT, path), "wb") as f:
            f.write(data)
        n += 1
    holes.clear()
    current = sha
    say("tree is now", name, sha[:10], "files rewritten", n, clock())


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


def build(label, reserve, common=None):
    n = build.count = getattr(build, "count", 0) + 1
    log = os.path.join(OUT, "build-%d-%s.log" % (n, label))
    t = time.time()
    rc = run(["xcodebuild", "build-for-testing", "-IDEBuildingContinueBuildingAfterErrors=YES"] + (common or COMMON), log, left() - reserve)
    errs, other = errors(log)
    compiled = sum(1 for l in open(log, errors="replace") if l.startswith("SwiftCompile normal"))
    say("BUILD", label, "exit", rc, "took %.1fm" % ((time.time() - t) / 60), "swift files compiled", compiled, "at", clock())
    if rc != 0:
        for path, line, col, msg in errs[:80]:
            say("ERR", label, "%s:%s:%s: %s" % (path, line, col, msg[:260]), "| pull", ",".join(CFG["files"].get(path, [])) or "-")
        for o in other[:20]:
            say("ERR", label, o[:300])
        if not errs and not other:
            for l in open(log, errors="replace").read().splitlines()[-25:]:
                say("TAIL", label, l[:300])
    return rc, errs


def resolve():
    t = time.time()
    rc = run(["xcodebuild", "-resolvePackageDependencies"] + COMMON[:4] + ["-derivedDataPath", DERIVED],
             os.path.join(OUT, "resolve.log"), 1200)
    say("PACKAGES exit", rc, "took %.1fm" % ((time.time() - t) / 60), "at", clock())


def wait_boot():
    t = time.time()
    while not os.path.exists(os.path.join(OUT, "booted")) and time.time() - t < 420:
        time.sleep(3)
    if time.time() - t > 5:
        say("waited %.1fm for the simulator" % ((time.time() - t) / 60), "at", clock())


stubbed, dropped, full_tests = set(), [], False


def variant(drop):
    want = set(drop)
    best = None
    for v in CFG["variants"]:
        have = set(v["dropped"])
        if want <= have and (best is None or len(have) < len(best["dropped"])):
            best = v
    return best


def ensure_after(reserve):
    """Build the merged tree. A pull request that does not compile is reported and left out."""
    global dropped, full_tests
    for attempt in range(6):
        rc, errs = build("merged" if not dropped else "merged-without-" + "-".join(dropped), reserve)
        if rc == 0:
            return True
        if rc == "TIMEOUT" or left() < reserve + 300:
            return False
        bad = {e[0] for e in errs}
        moved = False
        for f in sorted(x for x in bad if is_scratch(x)):
            stub(f)
            stubbed.add(f)
            say("stubbed scratch", f)
            moved = True
        blame = sorted({p for f in bad if not is_scratch(f) for p in CFG["files"].get(f, []) if p not in dropped})
        others = [e for e in errs if not is_scratch(e[0]) and not CFG["files"].get(e[0])]
        if blame:
            if len(blame) > 1:
                only = [p for p in blame if any(CFG["files"].get(f) == [p] for f in bad)]
                blame = only or blame
        elif others and not full_tests and CFG.get("full") and all("/BainLuckTests/" in e[0] for e in others):
            say("a test helper is missing from the short list, so every test file goes back in")
            full_tests = True
            sync(CFG["full"], "merged with every test file")
            continue
        elif others:
            rest = [p for p in CFG.get("suspects", []) if p not in dropped]
            blame = rest[:1]
        if blame:
            v = variant(dropped + blame)
            if v is None:
                return False
            dropped = sorted(v["dropped"])
            say("LEFT OUT because it does not compile:", " ".join("#" + p for p in dropped))
            sync(v["sha"], "merged without " + ",".join(dropped))
            continue
        if not moved:
            return False
    return False


CASE = re.compile(r"^Test [Cc]ase '-?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]?' (passed|failed|skipped)(?: on '.*')? \(([0-9.]+) seconds\)")
FAIL = re.compile(r"^(/.+?):(\d+): error: -?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]? : (.*)$")
CRASH = re.compile(r"(Restarting after unexpected exit|Fatal error|crashed|exceeded execution time allowance)")


def test(label, classes, limit, scheme=None, env=None):
    """As `test_once`; with workers set, two simulators share the classes, and a class that fails or gives
    no result is run again by itself, which is the result that counts."""
    workers = CFG.get("workers", 1)
    if workers < 2 or scheme == "mac" or label.endswith("pictures") or len(classes) < 8:
        return test_once(label, classes, limit, scheme, env)
    end = time.time() + limit
    res, msg = test_once(label, classes, limit - 90, scheme, env, workers)
    again = sorted({c for c, _ in failing(res)}) + [c for c in classes if c and c not in res]
    if again and end - time.time() > 60:
        say("AGAIN", label, len(again), "classes, one simulator")
        r2, m2 = test_once(label + "-again", again, end - time.time(), scheme, env)
        for c, tests in r2.items():
            res[c] = tests
        msg.update(m2)
    return res, msg


def test_once(label, classes, limit, scheme=None, env=None, workers=1):
    """Runs the classes; returns {class: {test: state}} and the messages of the failures."""
    classes = [c for c in classes if c]
    if not classes or limit < 60:
        say("TESTS", label, "not run, no time left" if classes else "nothing to run", clock())
        return {}, {}
    log = os.path.join(OUT, "tests-%s.log" % label)
    if scheme != "mac":
        begin = time.time()
        wait_boot()
        limit -= time.time() - begin
    t = time.time()
    rc = run(
        ["xcodebuild", "test-without-building"] + (MAC if scheme == "mac" else COMMON)
        + ["-only-testing:%s/%s" % ("BainLuckMacTests" if scheme == "mac" else "BainLuckTests", c) for c in classes]
        + (["-parallel-testing-enabled", "YES", "-parallel-testing-worker-count", str(workers)] if workers > 1
           else ["-parallel-testing-enabled", "NO"])
        + ["-test-timeouts-enabled", "YES",
           "-maximum-test-execution-time-allowance", "120", "-collect-test-diagnostics", "never"],
        log, limit, env)
    res, msg, crash, secs = {}, {}, [], {}
    for line in open(log, errors="replace"):
        m = CASE.match(line)
        if m:
            res.setdefault(m[1], {})[m[2]] = m[3]
            secs[m[1]] = secs.get(m[1], 0) + float(m[4])
            continue
        m = FAIL.match(line)
        if m:
            msg.setdefault((m[3], m[4]), []).append("%s:%s %s" % (os.path.basename(m[1]), m[2], m[5].strip()))
        elif CRASH.search(line) and len(crash) < 12:
            crash.append(line.strip()[:260])
    n = {s: sum(1 for c in res.values() for x in c.values() if x == s) for s in ("passed", "failed", "skipped")}
    say("TESTS", label, "exit", rc, "classes", len(res), "of", len(classes), "tests", sum(n.values()),
        "passed", n["passed"], "failed", n["failed"], "skipped", n["skipped"], "took %.1fm" % ((time.time() - t) / 60), "at", clock())
    slow = sorted(secs.items(), key=lambda x: -x[1])
    say("SECONDS", label, "sum %d" % sum(secs.values()), " ".join("%s=%d" % (c, n) for c, n in slow if n >= 1))
    gone = [c for c in classes if c not in res]
    if gone:
        say("NO RESULT", label, " ".join(gone))
    row = []
    for c in sorted(res):
        v = list(res[c].values())
        row.append("%s=%d/%d%s" % (c, v.count("passed"), v.count("failed"), "/%ds" % v.count("skipped") if "skipped" in v else ""))
        if len(row) == 5:
            say("CLASS", label, " ".join(row))
            row = []
    if row:
        say("CLASS", label, " ".join(row))
    for c in sorted(res):
        for name, state in sorted(res[c].items()):
            if state == "failed":
                for i, m in enumerate((msg.get((c, name)) or ["(no message)"])[:4]):
                    say("FAILED", label, c + "." + name, "|", m[:700])
    for l in crash:
        say("NOTE", label, l)
    if not res:
        for l in open(log, errors="replace").read().splitlines()[-30:]:
            say("TAIL", label, l[:300])
    return res, msg


def pictures(label):
    if not os.path.isdir(SHOTS):
        say("PICTURES", label, "none")
        return
    names = sorted(os.listdir(SHOTS))
    say("PICTURES", label, len(names), clock())
    for name in names:
        path = os.path.join(SHOTS, name)
        if name.endswith(".txt"):
            for line in open(path, errors="replace"):
                print("SWEEPTXT %s/%s | %s" % (label, name[:-4], line.rstrip()[:900]), flush=True)
            continue
        if os.path.getsize(path) > 250000:
            jpg = os.path.join(OUT, name[:-4] + ".jpg")
            for q in ("88", "75", "60"):
                subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", q, path, "--out", jpg], capture_output=True)
                if os.path.exists(jpg) and os.path.getsize(jpg) <= 250000:
                    break
            if os.path.exists(jpg):
                path, name = jpg, name[:-4] + ".jpg"
        data = base64.b64encode(open(path, "rb").read()).decode()
        size = 150
        total = (len(data) + size - 1) // size
        for i in range(total):
            print("SWEEPPNG %s/%s %d/%d %s" % (label, name, i + 1, total, data[i * size:(i + 1) * size]))
        sys.stdout.flush()
    shutil.rmtree(SHOTS, ignore_errors=True)


def failing(res):
    return {(c, t) for c, r in res.items() for t, s in r.items() if s == "failed"}


def build_step(key, common):
    """One build of a later step. A test file that does not compile there is left out and named."""
    rc = None
    for attempt in range(4):
        rc, errs = build("extra-" + key, 60, common)
        bad = sorted({e[0] for e in errs})
        if rc == 0 or rc == "TIMEOUT" or not bad or left() < 420:
            return rc
        if any(not f.startswith("ios/Bain Luck/BainLuckTests/") for f in bad):
            return rc
        for f in bad:
            stub(f)
            if not is_scratch(f):
                holes.add(f)
            say("STEP LEFT OUT a test file that does not compile in", key, os.path.basename(f))
    return rc


def run_steps(new, _):
    """Later trees in the same job, each with its own build and tests."""
    seen = {}
    for step in CFG.get("extra") or []:
        if left() < step.get("need_minutes", 12) * 60:
            say("SKIPPED, no time left:", step["name"], clock())
            continue
        sync(step["sha"], step["name"])
        mac = step.get("mac")
        rc = build_step(step["key"], MAC if mac else None)
        if rc == 0 and step.get("first") and left() > 150:
            os.makedirs(SHOTS, exist_ok=True)
            r, _ = test("extra-%s-first" % step["key"], step["first"], min(step.get("first_minutes", 7) * 60, left() - 60), env=step.get("env"))
            seen.setdefault(step["key"], {}).update(r)
            for x in sorted(failing(r)):
                say("STEP FAILURE", step["key"], "%s.%s" % x)
            pictures(step.get("shots") or "after")
        if rc == 0 and step.get("pics") and left() > 240:
            test("extra-%s-pictures" % step["key"], step["pics"], min(600, left() - 120), env=PACIFIC)
            pictures(step.get("shots") or "after")
        groups = step.get("groups") or [step.get("classes") or []]
        for n, group in enumerate(groups):
            if rc != 0 or not group or left() < 150:
                continue
            label = "extra-" + step["key"] + ("-%d" % (n + 1) if len(groups) > 1 else "")
            r, _ = test(label, group, left() - 60 - step.get("leave_minutes", 0) * 60, scheme="mac" if mac else None)
            seen.setdefault(step["key"], {}).update(r)
            for x in sorted(failing(r)):
                say("STEP FAILURE", step["key"], "%s.%s" % x)
    say("done", clock())
    return 1 if new or dropped else 0




def main():
    threading.Thread(target=watchdog, daemon=True).start()
    shutil.rmtree("/tmp/sweep1223", ignore_errors=True)
    say("start", clock(), "head", HEAD[:10], "master", CFG["master"], "branches", " ".join("#" + p for p in CFG["pulls"]))
    resolve()
    if CFG.get("only_steps"):
        return run_steps([], 0)
    if not ensure_after(60):
        say("NO MERGED BUILD, stopping", clock())
        return 1
    pics = [c for c in CFG["pics"]]
    later = {c for step in CFG.get("mid") or [] for c in step["pics"]}
    test("merged-pictures", [c for c in pics if c not in later], min(900, left() - 60), env=PACIFIC)
    pictures("after")
    after = {}
    r, _ = test("merged-core", CFG["new"] + CFG["core"], left() - 60)
    after.update(r)
    r, _ = test("merged-wide", CFG["wide"], min(CFG.get("wide_minutes", 14) * 60, left() - CFG.get("baseline_reserve_minutes", 22) * 60))
    after.update(r)
    bad = failing(after)
    extra_classes = []
    for step in CFG.get("mid") or []:
        sync(step["sha"], step["name"])
        rc, _ = build(step["key"], CFG.get("baseline_reserve_minutes", 22) * 60 - 300)
        if rc != 0:
            say("STEP DOES NOT BUILD", step["key"])
            continue
        test("merged-%s-pictures" % step["key"], step["pics"], min(600, left() - 60), env=PACIFIC)
        pictures("after")
        r, _ = test("merged-" + step["key"], step["classes"], left() - 60)
        say("STEP FAILURES", step["key"], len(failing(r)), " ".join(sorted("%s.%s" % x for x in failing(r))) or "none")
        bad |= failing(r)
        extra_classes += [c for c in step["classes"] if c not in CFG["core"]]
    say("MERGED FAILURES", len(bad), " ".join(sorted("%s.%s" % x for x in bad)) or "none")

    before = {}
    if CFG.get("baseline") and left() > 420:
        sync(CFG["baseline"], "plain master")
        for f in CFG.get("after_only", []):
            stub(f)
        ok = False
        for attempt in range(3):
            rc, errs = build("master", 60)
            if rc == 0:
                ok = True
                break
            hit = sorted({e[0] for e in errs if is_scratch(e[0])})
            if not hit or left() < 300:
                break
            for f in hit:
                stub(f)
                say("stubbed scratch", f)
        if ok:
            test("master-pictures", [c for c in pics if c not in CFG.get("after_only_classes", [])], min(600, left() - 60), env=PACIFIC)
            pictures("before")
            first = sorted({c for c, _ in bad} - set(CFG["new"]))
            r, _ = test("master-failing-first", first, left() - 60)
            before.update(r)
            r, _ = test("master-core", [c for c in CFG["core"] + extra_classes if c not in first and c not in CFG["new"]], left() - 60)
            before.update(r)
            r, _ = test("master-wide", [c for c in CFG["wide"] if c not in first], left() - 60)
            before.update(r)
    base = failing(before)
    new = sorted(x for x in bad if x not in base)
    say("MASTER FAILURES", len(base), " ".join(sorted("%s.%s" % x for x in base)) or "none")
    known = {(c, t) for c, r in before.items() for t in r}
    for x in new:
        say("NEW FAILURE", "%s.%s" % x, "passes on master" if x in known else "not on master or not run there")
    say("NEW FAILURES", len(new))

    return run_steps(new, 1)


if __name__ == "__main__":
    sys.exit(main())
SWEEP_PY_END
xcodebuild -version > "$OUT/toolchain.txt"; stamp "xcode $(tr '\n' ' ' < "$OUT/toolchain.txt")"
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
  (
    xcrun simctl boot "$SIM_UDID" > "$OUT/boot.log" 2>&1
    xcrun simctl bootstatus "$SIM_UDID" -b >> "$OUT/boot.log" 2>&1
    stamp "simulator is up"
    touch "$OUT/booted"
  ) &
fi
export SWEEP_ROOT="$ROOT" SWEEP_OUT="$OUT" SWEEP_DERIVED="$DERIVED" SIM_UDID SWEEP_CFG="$OUT/sweep.json"
python3 "$OUT/sweep_run.py"
exit $?
