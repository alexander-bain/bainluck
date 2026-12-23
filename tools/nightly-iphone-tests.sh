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
{"master": "654f91b5cee133fbbdd059949dd6e24e6ff05e75", "pulls": ["16441", "16446", "16453", "16454", "16462", "16464", "16467", "16479", "16490", "16475"], "heads": {"16441": "94e2bbc73d6117ab43075dd57a2d15256ff9a263", "16446": "cc534bdf9e7180d4215a317091e71c4cbdcd3c4e", "16453": "ab28894c7ba4ce72e156499a121f821344b3919c", "16454": "dfd31cb69e04ca50520d7526b45a775822ade084", "16462": "7b224570c1ca129d1f302ae3628bb4c71f8afa72", "16464": "4b2c22b317599eec1335b954bd2ab9497e191912", "16467": "46006b2afadb7e9df88eca186bdd82412c9a5532", "16479": "5d633bc316eae29175c93d59bfba3ae9fed88a03", "16490": "ded5d1a3f4c5e0812ab28d76b16fb3441ebc7db4", "16475": "dda4db4674f528d989bed782262bab2d18122add"}, "files": {"ios/Bain Luck/Bain Luck/Components/TeamLogoView.swift": ["16441"], "ios/Bain Luck/Bain Luck/Utilities/FirstRunChecklistModels364A.swift": ["16441", "16462"], "ios/Bain Luck/Bain Luck/Utilities/TwoOutcomePairDisplay15205.swift": ["16441"], "ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift": ["16441"], "ios/Bain Luck/Bain Luck/Views/MyStuffLandingView295A.swift": ["16441", "16462", "16479"], "ios/Bain Luck/BainLuckTests/VoiceOverOneStop13724Tests.swift": ["16441"], "ios/Bain Luck/Bain Luck/Components/EvolutionChartView.swift": ["16446", "16462", "16464", "16475"], "ios/Bain Luck/BainLuckTests/ASparseWindowKeepsItsRangeControls7350Tests.swift": ["16446", "16475"], "ios/Bain Luck/Bain Luck/ViewModels/DailyGameViewModel12619.swift": ["16453"], "ios/Bain Luck/BainLuckTests/PlayDoorWelcomeBack15310Tests.swift": ["16453"], "ios/Bain Luck/Bain Luck/Components/FuturesAtlasPresentation11666.swift": ["16454", "16462", "16464", "16479", "16475"], "ios/Bain Luck/BainLuckTests/FuturesUnpricedInPlayLeads15378Tests.swift": ["16454"], "ios/Bain Luck/Bain Luck/AppClip12307/ClipInvocation12307.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ChartReadoutPhase9483.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/DailyGameGroupBoardCard12619.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlas11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasChartMarks11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasCombatCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasCricketCards11666.swift": ["16462", "16464"], "ios/Bain Luck/Bain Luck/Components/EventAtlasFootballCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasLacrosseDartsSquashCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasMlbCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasNhlCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasRugbyAflCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasSoccerCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasSoccerStoryCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasStoryCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasTennisCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/GamePlayCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/GroupingMachineryViews12288.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/LiquidityMarkView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/LivePriceChangeFeedback.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/MakeBainLuckYoursCard14536.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/OddsChartView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/PlayerPropsCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/PlayerStatCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ProjectedFinalPointsChartView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/RelativeTimeText.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ResolutionCard.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/SourceMarkView12581.swift": ["16462", "16467"], "ios/Bain Luck/Bain Luck/Components/StatusBadge.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/TennisChartReading9483.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/VisibleLivePriceStatusView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Intents/ProbabilityAnswer10873.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/CalibrationCorrections.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/CalibrationStaleness.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/DiscoverPullRefreshNotice.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/EventSportHeadlines12472.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/EvolutionArchiveProvenance683.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/FormattingUtilities.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/LivePregameComparison11296.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/LiveUpdateStream10090.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/PlayerPropsFamily.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/RacingFieldPageAdapter10868.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/TournamentHubPresentation.swift": ["16462"], "ios/Bain Luck/Bain Luck/ViewModels/CalibrationViewModel.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/BugReportView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/CalibrationView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/DiscoverView.swift": ["16462", "16464"], "ios/Bain Luck/Bain Luck/Views/EventDetailView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/FriendChallengeView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/FuturesDetailView.swift": ["16462", "16479"], "ios/Bain Luck/Bain Luck/Views/MyStuffView.swift": ["16462", "16479"], "ios/Bain Luck/Bain Luck/Views/PoliticsView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedItemOpenIntent12305.swift": ["16462"], "ios/Bain Luck/BainLuckTests/APullOnDiscoverCompletesAndSaysSo7074Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ARefreshReportsItsOwnOutcome7170Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/AccountPitchCard14536Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/AppClip12307Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CalibrationCensoredSourceRow6211Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CalibrationRowOrderingTests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ChartReadoutNamesPhaseAndTime9483Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ChartSingleClock12628Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CompactGameCard12616Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/DailyGameLargestText14822A8Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasHeadlineE1_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasMlbCardsE6a_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasNhlCardsE6b_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasSoccerCardsE6c_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasSoccerStoryCards11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasTennisCardsE6d_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EvolutionArchiveProvenance683Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/Fixtures/ruled_out_words_14669.json": ["16462"], "ios/Bain Luck/BainLuckTests/FooterRefreshSaysWhatItIsDoing1472Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/FuturesAgeAndCanonicalHistory12633Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/FuturesAtlasPresentation11666Tests.swift": ["16462", "16479"], "ios/Bain Luck/BainLuckTests/LiveUpdatePopover12938Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/MarketDetailsPlainCopy14194Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/MyStuffPinnedStability14337Tests.swift": ["16462", "16479"], "ios/Bain Luck/BainLuckTests/MyStuffTeamFuturesFailure13552Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/NoRuledWordsAndVoiceOverParity14701Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ReadableCompactEventMarkets10830Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/SourceMarkAndAge12578Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/SuspendedNoResult563A14432Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TennisRecordedChanceBeforeScheduledStart9483Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TheEventPageEkgBeatsOnlyOnEvidence10090Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TheEventPageGivesTheChartTheRoom10830Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TournamentHubPresentationTests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/WatchFutures846Tests.swift": ["16462"], "ios/Bain Luck/BainLuckUITests/AReaderCanSeeTheFooterRefreshWorking1472Tests.swift": ["16462"], "ios/Bain Luck/BainLuckUITests/AReaderCanSwipeAndRefreshDiscoverTests.swift": ["16462"], "ios/Bain Luck/BainLuckWatch Watch App/WatchFutureDetailView15195.swift": ["16462"], "ios/Bain Luck/Bain Luck/Bain_LuckApp.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/CardContextMenu.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/ChartScaleRule201.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/EventPropsMatrixView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/LadderCardView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Intents/IntentRouteCloser10873.swift": ["16464"], "ios/Bain Luck/Bain Luck/Models/GroupingMachineryModels12288.swift": ["16464"], "ios/Bain Luck/Bain Luck/Models/LiveCollections16165.swift": ["16464"], "ios/Bain Luck/Bain Luck/Services/ContainerHubService.swift": ["16464"], "ios/Bain Luck/Bain Luck/Services/NavigationCoordinator.swift": ["16464"], "ios/Bain Luck/Bain Luck/Spotlight/SpotlightHooks10874.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/DiscoverCardVisuals.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/EventPropsMatrixSelection.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/SetShareSheetPresenter13103.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/ShareURLs.swift": ["16464"], "ios/Bain Luck/Bain Luck/ViewModels/ContainerHubViewModel.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/ContainerHubView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/SharedLinkArrivalView212A.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/TeamDetailView.swift": ["16464"], "ios/Bain Luck/BainLuckTests/BadgeLettersResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/ContainerHubNavigationTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/ContainerHubServiceTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DarkTeamInk13764Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverCachedPhotoFlash13670Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverGroupBanner12840Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverGroupedCardsSwipeAndActionBar14193Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/EventPropsMatrix10236Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/IntentRouteCloser10873Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/OutgoingShareURLAndAnalytics14758Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/Ruling201ChartScaleAndHeaderTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/SetShareButton13103Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/TextSitesResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/UniversalLinkCollections13103Tests.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/DistributionCardView.swift": ["16467"], "ios/Bain Luck/Bain Luck/Models/SourceMark12581.swift": ["16467"], "ios/Bain Luck/BainLuckTests/FilmAndDistributionPosters15079Tests.swift": ["16467"], "ios/Bain Luck/BainLuckTests/SourceSheetRecordedTime13263Tests.swift": ["16467"], "ios/Bain Luck/Bain Luck/Models/RodeoAndShowdownModels14919.swift": ["16479"], "ios/Bain Luck/Bain Luck/Services/DailyGameCardRating15018.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/RodeoCopy14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/RodeoRules14919.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/Search840D.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/MyStuffLandingViewModel295A.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/RodeoViewModel14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/SavedPinContentViewModel.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/RodeoView14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/SearchView.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownLinkRoundView15350.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownSharePlayViews15250.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownView14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedGameHeadlineWidget12616.swift": ["16479"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedWidgetReading10875.swift": ["16479"], "ios/Bain Luck/BainLuckMessages/MessagesShowdownView15351.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Fixtures/rodeo_and_showdown_parity_14919_fixture.json": ["16479"], "ios/Bain Luck/BainLuckTests/Rodeo14973Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/RodeoAndShowdownRules14919Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/RodeoPureLuck15557Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Search840DTests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Showdown14973Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/WidgetFeedDecodeTests.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/BainLuckWidget.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/LiveGamesWidget.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/SavedWidgetLooks12466.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/WidgetAPIClient.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/WidgetFeedDecoding.swift": ["16479"], "ios/Bain Luck/Bain Luck/Services/APIClient.swift": ["16490"], "ios/Bain Luck/Bain Luck/ViewModels/TasteArenaViewModel.swift": ["16490"], "ios/Bain Luck/Bain Luck/Views/TasteArenaView.swift": ["16490"], "ios/Bain Luck/BainLuckTests/TasteArenaDealKey16313Tests.swift": ["16490"], "ios/Bain Luck/BainLuckTests/TasteArenaModeSwitchingTests.swift": ["16490"], "ios/Bain Luck/Bain Luck/Models/FuturesModels.swift": ["16475"], "ios/Bain Luck/Bain Luck/Utilities/EvolutionFullRange683.swift": ["16475"], "ios/Bain Luck/Bain Luck/Utilities/VerifiedTitleHistory10244.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartBackgroundHistory14465Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartCard14887Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartOpensOnItsWholeHistory14007Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/NoFirstScreenPicker192ATests.swift": ["16475"], "ios/Bain Luck/BainLuckUITests/AReaderCanReachOlderPricesFromASparseChart7350Tests.swift": ["16475"]}, "extra": [{"sha": "5527867b9056c3758a98e9a7e67231a02034b85a", "key": "joined", "name": "plain master with all ten app pull requests (#16462 at 7b224570c1, #16464 at 4b2c22b317, #16490 at ded5d1a3f4)", "classes": [], "need_minutes": 6, "mac": false, "pics": ["SweepPicHChartRangeTests"], "shots": "after", "groups": [["EventAtlasGolfTournament11666Tests", "FuturesStreamingTests", "GolfInProgressNotFinal13391Tests", "GolfLiveHeadlineSat2FTests", "IPadAndMacPassSat7Tests", "MarketChanceLabel14518Tests", "MarketChartCard14887Tests", "MarketChartFastLoad14373Tests", "MarketChartOpensOnItsWholeHistory14007Tests", "MarketDetailsPlainCopy14194Tests", "MarketRefreshHoldStill14341Tests", "NoFirstScreenPicker192ATests", "NumericSuffixDecodeTests", "NumericSuffixRenderTests", "NumericalMarketScaleOrder228Tests", "RacingFieldPageAdapter10868Tests", "ReviewPromptPolicy12304Tests", "Ruling201ChartScaleAndHeaderTests", "SettlementResultMarks10955Tests", "SubOnePercentEveryNumberedRowTests", "TheEvolutionCardFitsTheScreenAtEveryTypeSize4445Tests", "TheScrubReachesTheRetainedReadings7547Tests", "TheSumLineRefusesAFieldThatIsNotOneQuestion8158Tests", "TheWidestChartAsksForTheWholeRecoveredHistory683Tests", "VerifiedTitleConsumer9387Tests", "VerifiedTitleHistory10244Tests", "WalkRoundTwoStress14341Tests"], ["DailyFinishedGroupHoldStill14341Tests", "DailyGame12619Tests", "DailyGameBackTomorrowPendingE2_15268Tests", "DailyGameBetCheck632Tests", "DailyGameBoardBlock15642Tests", "DailyGameBoardParity858ATests", "DailyGameBoards15024Tests", "DailyGameCall295Tests", "DailyGameCardByCardCall250Tests", "DailyGameChecklistDecision728Tests", "DailyGameDisabledLockInContrastTests", "DailyGameFirstRunCalls240_241_15198Tests", "DailyGameGroupBoard12619Tests", "DailyGameMorningReminder14725Tests", "DailyGameOfflineDotBadgeJob3Tests", "DailyGameRevealCall249Tests", "DailyGameRevealPrompt862BTests", "DailyGameRoastAndStepStrip14803Tests", "DailyGameScoreCurve704ATests", "DailyGameSlice1Postgame12619Tests", "DailyGameSliderStepButtons15315Tests", "DailyGameWinChanceA9Tests", "DailyGameWiringCalls211_213_218Tests", "DailyResultsRebuild15642Slice1Tests", "OpenCardContextCall311Tests", "PlayDoor14973Tests", "PlayDoorReminder15236Tests", "PlayDoorStats15594Tests", "PlayDoorWelcomeBack15310Tests", "PureLuckFace716ATests", "PureLuckFacesHoldStillSweepCall406Tests", "ChecklistPreferencesExit14351Tests", "MyStuffIPadRowWidth13770Tests", "MyStuffLandingStability14107Tests", "MyStuffLogoTruth14350Tests", "MyStuffPullDownLayout13661Tests", "MyStuffTeamFuturesFailure13552Tests", "MyStuffVsSportsCardParity15829Tests", "NHLTeamLogoFallback12730Tests", "ProjectedFinalPendingDash815ATests", "SearchRelatedGameListing10298Tests", "SectionHeaderAX5NoWordBreakTests", "ShareCardAbbrAndDarkCrest13213Tests", "TeamAvatarLadderTests", "TeamLogoBadgeTests", "TextSitesResolveTeamColourThroughTheFloor7036Tests", "TwoOutcomeBothPercents15205Tests", "VoiceOverOneStop13724Tests", "VoiceOverWeekScreensSweep13662Tests", "WelcomeOnboardingPublishesNoStatistic7580Tests"], ["PairedCardSourceSheet14326Tests", "PriceAgeMarkTests", "ProjectedAgeAndOpeningScore12578Tests", "ReleaseReadinessWalk107Tests", "SearchAndHubSourceMarks12865Tests", "SettledSourceMarkSheet15958Tests", "SeveralCanHappenCard14561Tests", "SignalBarsTapAndPopup15082Tests", "SixItemsA11yAndAX5Sweep108Tests", "SourceMark12581Tests", "SourceMarkRenderedPercent13326Tests", "SourceSheetRecordedTime13263Tests", "SportsTabPillsAndLeagueGames13001Tests", "TeamChampionshipPathSourceMarks12959Tests", "TeamScheduleSourceMarks12926Tests", "TeamSeasonFuturesSourceMarks12957Tests", "TournamentResultSourceMarks12962Tests"], ["ACountdownChipKeepsAgeing7019Tests", "AFuturesStartOnOrAfterItsResolveIsNotAStart9107Tests", "AFuturesStartPrintsItsDeclaredDay10246Tests", "AHeroMoveAgreesWithTheTable6931Tests", "APinManagement9875Tests", "ASettledCoinFlipSaysResultUnknown698Tests", "AccountDeletionIsReachableAndHonest678Tests", "AccountDeletionRotatesSessionIdentity678Tests", "AppIcon12314Tests", "BookmarkPinEverywhereTests", "BrowseHidesTheChallengeTile6445Tests", "BrowseHome402AFirstDraftTests", "BrowseNoFinishedEventLinks13662Tests", "ChecklistFirstWeekEvents13261Tests", "ContextualTips10876Tests", "ContrastCaption14705Tests", "DailyGameTabAndBadge624A625ATests", "DailyLabeling14562Tests", "DiscoverFuturesHeroArtTests", "EmptyStates14708Tests", "EveryLinkLandsTests", "FinishedChanceAndMoreSport13168Tests", "FinishedFeedCardAccessibility11325Tests", "FuturesWonRungConsistency15189Tests", "FuturesZeroPercentLabel5899Tests", "GameActivity250ATests", "GameActivityServedResult10864Tests", "GameActivitySnapshotTests", "GuestDailyReminderOff15394Tests", "HeadlineStyleTable199Tests", "IPadTwoColumnLeagueAndMyStuff108Tests", "JourneyCapsuleResolvesTeamColourThroughTheFloor7036Tests", "LaunchRigContractTests", "ListCardMasonryTests", "LiveActivityWholePercents395Tests", "LoneProbabilityNamesItsSideTests", "MacSearchResultActions10878Tests", "ManagePinsRowAX5NoWordBreak13941Tests", "MarketDetailsGradedRowsSayWonOrLost10964Tests", "MessagesShowdown15351Tests", "MyStuff320AX5Cutoff13733Tests", "MyStuffLeagueError14655Tests", "MyStuffLiveUpdates14363Tests", "MyStuffPinnedStability14337Tests", "MyStuffPinsTruth14460Tests", "NoGamblingPropVerdictWords488Tests", "OneGameCardTeamAndSearch183ATests", "OneTypeTableEverywhere199Tests", "PendingRouteReachabilityTests", "PendingSearchQuerySurvivalTests", "PredictionsExperienceIsGatedEverywhere6501Tests", "PriceAgeIsThePriceClock6018Tests", "ReduceMotionGuard12527Tests", "Rodeo14973Tests", "RodeoAndShowdownRules14919Tests", "RodeoPureLuck15557Tests", "RodeoShowdownCardRating15363Tests", "RodeoSpreadDealCall384Tests", "Ruling221DarkTeamContrastTests", "SavedGameWidgetAndWristTileSat5Tests", "SavedItemControl12305Tests", "SavedItemWidget10875Tests", "SavedItemWidgetLockScreen10875Tests", "SavedWidgetArt12466Tests", "Search840DTests", "SearchAnswerGradedLeaderReadsAsResult8640Tests", "SearchCollectionConsumerTests", "SearchCollectionViewModelTests", "SearchDateLadderAnswer9963Tests", "SearchDeclaresDegraded1740Tests", "SearchEmptyStatePills13672Tests", "SearchFamiliesAndSets14657Tests", "SearchHoldStill14341Tests", "SearchNoRecentProbability15378Tests", "SearchNumberShortcuts15578Tests", "SearchPlaceholderAX5Cutoff13735Tests", "SearchRowIsDatedAndExplained6444Tests", "SearchTeamRowSportLabelTests", "ShareSentenceParity656ATests", "Showdown14973Tests", "ShowdownCall284Seeded15478Tests", "ShowdownCardsRule743A15315Tests", "ShowdownLinkRound15350Tests", "ShowdownPureLuckHiddenAndRuleLine15393Tests", "ShowdownSharePlay15250Tests", "SportCategoryLabelSingleSourceTests", "SpotlightIndex10874Tests", "StartIsTbdPrintsNoClock8841Tests", "TeamLabelSingleSourceAcrossTargetsTests", "TheHeroBackdropIsAFloorNotAHeight7074Tests", "ThreeReaderFaults14772Job8Tests", "TypeaheadRowHitAreaTests", "Vocabulary644ATests", "VoiceOverExternalSurfaces13662Tests", "WalkRoundTwoMac14341Tests", "WatchSmartStackPill13659Tests", "WidgetAndLiveActivity13392Tests", "WidgetDiscoverLifecycleTests", "WidgetFeedDecodeTests", "WidgetsWatchCalibration214A1Tests"], ["TasteArenaDealKey16313Tests", "AFightsTwoPercentsAgree6816Tests", "AGolfTournamentCardOpensThatTournament1471Tests", "APIClientFeedEditionTransport5105Tests", "APIClientFeedIdentityTests", "APIClientFeedStoreTests", "APIClientPublications4974Tests", "APageAndItsChartShareOneHistoryRead10090Tests", "ARigsTapsDoNotMintPersonalizationRowsTests", "ATouchdownOnTheChartShowsTheScoreItMade8565Tests", "AUFCCardOpensThatFightCard6667Tests", "AccountDeletionAppleGrant15370Tests", "AskBainLuck12417Tests", "BugReportReceiptTests", "CalibrationMathTests", "CalibrationServedSourceLabels3393Tests", "ChartHistoryRange13606Tests", "ContainerDiscoveryServiceTests", "DailyGameCall376TypedNamesTests", "DetailReadClockExchange10090Tests", "DiscoverFeedAvailabilityTests", "DiscoverFuturesCardSumsTo100Tests", "DiscoverPrincipalGateTests", "EventPublicationAdoption4974Tests", "InterruptedPricePairRecovery837Tests", "LeagueMarketsDecodeAgainstProduction888Tests", "MetricKitForwarder12309Tests", "NativeAccountIsolationTests", "NativeLabelingDriftGateTests", "PoliticsCardMoreCountIsThePagesCount9109Tests", "ProductionNetworkGuard15087Tests", "PublicationJourney4974Tests", "RateLimitQuietRetry14911Tests", "RenderedPercentContractTests", "RevisionRereadBypassesLocalCache837Tests", "ServerBuiltFixturesDecodeTests", "SignOutDeviceDetach12569Tests", "SixCPIBlocksAreSixDistinctReleases2564Tests", "SportsFeedNetworkTraceTests", "TasteArenaModeSwitchingTests", "TasteArenaReduceMotionTests", "TeamPageProbabilities6444Tests", "TheServedEvidenceContractDecidesWhereTheLineBreaks7878Tests", "UnifiedCategoryTemplate498ATests", "VerifiedTitleReconciliation9387Tests"], ["ARefreshDoesNotUndoASwipe5951Tests", "AboutAndBugReportAreLinkableTests", "AboutPictureCredits195ATests", "AboutStartExploringOpensDiscoverTests", "AmazingHeadlinesOvernight4Tests", "AnonymousFunnelCounts608ATests", "AppIconChoice423ATests", "BrowseAX5Cutoff13732Tests", "BrowseHoldStill14341Tests", "CalendarICS10880Tests", "Call314AbsentCardTests", "Call314SettledMarketTests", "CandidateGroupedCardsSat3Tests", "ChartEdgeAwayLabel11548Tests", "DailyDeepLinkGated12601Tests", "DailyGameIPadMacSidebar14822A2Tests", "DailyGameMorningReminderBadge15314Tests", "DatedGroupInvitationTests", "DiscoverAndPreferencesCutoffs13832Tests", "DiscoverAndSportsRetryBannerHoldStill14341Tests", "DiscoverCategoryTests", "DiscoverCleanups13644Tests", "DiscoverClientFilterFloorTests", "DiscoverCollectionFeed9653Tests", "DiscoverContinuationSectionsTests", "DiscoverCooldownMonoculture5951Tests", "DiscoverFeedReconcileTests", "DiscoverGroupedLooks12642Tests", "DiscoverInitialLoadLifetime10094Tests", "DiscoverRoundupVerticalDrag14193Tests", "DiscoverShortPageRefill6444Tests", "DiscoverSingleGameCard190CTests", "DiscoverSpacingTests", "DiscoverSportsNegativesExact9648Tests", "DiscoverSwipeDoesNotOpenCard13668Tests", "DiscoverSwipeTests", "DiscoverThemeCollectionEntry9925Tests", "DiscoverViewModelPaginationTests", "ErrorVsEmptyFollowup14653Tests", "EventDetailStackBudget12278Tests", "EventPageTeamLinks14201Tests", "EventShareButton44pt11177Tests", "EventSportHeadlines12472Tests", "FineAndTennisHeadlinesOvernight5Tests", "FinishedCardPregameColors13667Tests", "FirstRunBoostCapAndExpiry405ATests", "FirstWeekTelemetry13261Tests", "FuturesListHoldStill14341Tests", "GameAlertsPreference13083Tests", "GameContinuationTests", "GamePageRulings492to494Tests", "GuestSwipeNoSheetCall7114193Tests", "HeaderStyleTitleCaseSat4Tests", "KitCardStandInSwitch366BTests", "LabelerDailyReminder14562Tests", "LeagueGridHoldStill14341Tests", "LeaguePageTitle13662Tests", "LeaguePregameRenderedPercent14198Tests", "LeagueTitleAX5Cutoff13734Tests", "LiveActivityPushStart254ATests", "LiveCardColumns15961Tests", "LiveCardColumns204CTests", "LivePregameLineColours213A214A1Tests", "LockScreenProjectedFinal14525Tests", "MLBHeadlinesSat2DTests", "MarketMapVerdictSizeTests", "MatchupSlateCardWidth13501Tests", "MemoizedPresentationTests", "NBAHeadlinesSat2ATests", "NCAABHeadlinesSat2CTests", "NCAAFHeadlinesSat2BTests", "NFLLiveHeadline199Tests", "NativeDiscoverStaleFilterTests", "NativeLifecycleTerminalTests", "NoFakePaused520A14177Tests", "NoRuledWordsAndVoiceOverParity14701Tests", "Now23LiveCollectionsReaderTests", "OscarsHubOrder14227Tests", "OscarsPairedSurfaces12577Tests", "OutgoingShareURLAndAnalytics14758Tests", "PreferencesEditFollow14217Tests", "PreferencesUnifiedTeamsCall277_15323Tests", "PreferencesUniqueTeamCount15323Tests", "PregameChartAndProjOvernight2Tests", "ProjectedFinalPair240ATests", "ProjectedFinalPregameParity12889Tests", "PropVerdictRenderCapture488Tests", "PropsGridSaysPropLine10877Tests", "RelatedFuturesLargerText12312Tests", "RowInitialsFallback387ATests", "Ruling197TwoTeamSurfacesTests", "SavedItemWidgetParity10875Tests", "SayWhatHappened14911Tests", "SearchInBainLuck10873Tests", "SetShareButton13103Tests", "ShareInstrumentationTests", "SiriShortcutsAnswerTheDetail10873Tests", "SiriTeamPhrases208BTests", "SoccerSettledDrawChart11449Tests", "SoccerThreeLineCharts211ATests", "SportCategoryHoldStill14341Tests", "SportsCollapsibleLeagues14338Tests", "SportsDayRow14515Tests", "SportsFinishedAgeOut6440Tests", "SportsFollowedTeamOpensLeague14514Tests", "SportsLeagueHeadings401BTests", "SportsPinStability13669Tests", "SportsReturnPinAndFooterHoldStill14341Tests", "SportsShelfAndPlayoffGridLink14633Tests", "SportsShorterRows13013Tests", "SportsTabAllGames15300Tests", "SportsTabIPadWidth13869Tests", "StoryContinuationTests", "SuspendedNoResult563A14432Tests", "TeamDetailFuturesHonestState13604Tests", "TeamDivisionRaceWebParity9368Tests", "TeamGameRowWebParity6444Tests", "TeamPageFuturesFastCut12823Tests", "TeamPageHoldStill14341Tests", "TeamPageIsReachableByURL6444Tests", "TeamPathDivisionRankAgreesWithTheRace10234Tests", "TelemetryConsentTests", "ThemeCollectionReaderTests", "TournamentCardPresentationTests", "TwoColumnVoiceOverOrderTests", "UnifiedHeadlineContactSheetGuard199Tests", "UniversalLinkCollections13103Tests", "UniversalLinks12028Tests", "UnknownFormFallback13551Tests", "WidgetAndAlertTelemetry13261Tests"], ["AChartBodyReusesItsPayloadWork10090Tests", "AChartGutterNeverCutsANameInHalf8820Tests", "AChartMarkerSitsOnAnObservedTime6718Tests", "AConceptPillCountsTheReadersDay10161Tests", "AControlledChangedRefresh7074Tests", "AFavouritesWinIsNotAnUpset9490Tests", "AFinishedCardPrintsTheNumberItsLineQuotes8622Tests", "AFinishedHeroVerdictLeavesTheCrestsTheirNames8419Tests", "AGameChartScrubHoldsThePage925Tests", "AGameClockKeepsUpWithPushedPrices9268Tests", "AGamePageReadsAgainWhenTheAppReturns1833Tests", "AGamePageReadsItsHistoryOncePerPayload8651Tests", "AHeldChartKeepsTheDipItDrew10090Tests", "ALiveEventPageSaysItsFreshnessOnce8320Tests", "ALiveHeroCarriesTheStoryNotTheContext8320Tests", "ALiveProjectedPointsChartReadsTheClockItsHistoryArrivedOn10478Tests", "APIErrorCopyTests", "APreKickoffCertaintyIsNotALivePriceTests", "APregameForecastFinalReadsTheLadders9496Tests", "AProvisionalBlendShowsInTheHeldHeadline10090Tests", "APushedFrameKeepsTheChartsServedPoints10090Tests", "AScrolledFrameDoesNotReachPageState8651Tests", "AScrubDoesNotRebuildTheChartOrThePage8651Tests", "AServedMinuteMeetsHeldFramesAtItsEnd11105Tests", "ASettledDrawKeepsItsChart5990Tests", "ASettledHalfCardReadsItsResultFromGrades9108Tests", "ASingleSourceLiveChartKeepsItsPushSpeed920Tests", "AStaleSportsbookRowSaysHowOldItIs7926Tests", "AStalledCaptureDrawsAGapNotALine7878Tests", "ASyntheticLiveEdgeIsNotAReading7878Tests", "ATileSaysPregameOnlyOverAPregameNumber6290Tests", "AWithdrawnSourceLeavesTheOpenPage11253Tests", "AX5CardCutOffs13163To13169Tests", "AnOpenedStreamIsNotAPushedPrice8320Tests", "AnOpeningHeroIsNamedAnOpeningLine9470Tests", "BinaryWinBalanceMount10456Tests", "BinaryWinChartBalanceInkTests", "CalendarDetail10880Tests", "CalendarEntry10880Tests", "CalibrationAvailabilityTests", "CalibrationBenchmarkTests", "CalibrationCurveWidthTests", "CalibrationDisplayNameTests", "CalibrationEceColour10982Tests", "CalibrationNicheChipLabelTests", "CalibrationParityTests", "CalibrationParkedPartition10992Tests", "CalibrationProviderRowsTests", "CalibrationPublishedCategoryLabelTests7722", "CalibrationQuarantineTests8476", "CalibrationRenderSmokeTests", "CalibrationSourceTableGeometryTests", "CalibrationSourcesTileNotMarkets8985Tests", "CalibrationStalenessTests8959", "CalibrationSurfaceTests", "CardsResolveTeamColourThroughTheFloor7036Tests", "CategoryBarNamesItsPopulation7515Tests", "CategoryTableDrawsEveryEligibleCategory7533Tests", "ChartGutterCrestTests", "ChartGutterLabelShapeTests", "ChartGutterRunTests", "ChartLegendPrintsTheBoardsNumber5949Tests", "ChartProbabilityAxisNamesEachEdge9483Tests", "ChartSelectionLeavesDataPlotStable8651Tests", "ChartSingleTrajectory11356Tests", "CombatDurationPresentation10868Tests", "CombatMethodPresentation10868Tests", "CombatRoundPresentation10868Tests", "CompactEventMarkets10830Tests", "CompactEventPriceStatusTests", "ComplementDisplayTie9321Tests", "ConnectedChartLines12639Tests", "ContinueWithAppleBlack14822A7Tests", "CorrectionsLogReadsInEnglish7759Tests", "CricketChaseLimitedOvers10868Tests", "CricketChasePresentation10868Tests", "CricketChaseShift10868Tests", "CricketOutlookPresentation10868Tests", "CricketProbabilityHistoryPresentation10868Tests", "CricketSurvivalPresentation10868Tests", "DailyChallengeLayoutTests", "DailyGameBoardReport15010Tests", "DailyGameComeBackAndDiscoverSlice3_15642Tests", "DailyGameWinnerCrownSwitch640ATests", "DecidedBoardNamesTheChampion5917Tests", "DiscoverCardChartsFlatAndDates13773Tests", "DiscoverCardDynamicTypeTests", "DiscoverLiveRefreshTenths13634Tests", "DiscoverStartTimeAndTeamSeat11985Tests", "EvenCardTeamNames13013Tests", "EventAtlasChartMarksE2_11666Tests", "EventAtlasCombatCards11666Tests", "EventAtlasFootballCards11666Tests", "EventAtlasLacrosseDartsSquashCards11666Tests", "EventAtlasLivePathE5_11666Tests", "EventAtlasRacingCards11666Tests", "EventAtlasRugbyAflCards11666Tests", "EventAtlasStatesE4_11666Tests", "EventAtlasStoryCardsE3_11666Tests", "EventBookmakerNamesTests", "EventCardFooterEmptinessTests", "EventCardReasonBadgeName5749Tests", "EventDetailSuspendedHeroTests", "EventHeadlineNoCurrentProbability13799Tests", "EventModelsLinkGateTests", "EventNavTitleTests", "EventPageReadableText10796Tests", "EventPublicationCaller4974Tests", "EventQuestionMatrixMount10238Tests", "EventQuestionMatrixPageRuntime10238Tests", "EventRefreshTruthTests", "EverySportsbookIsReachableAndEachCountSaysWhatItCounts10863Tests", "FeedEventHeroProbabilityFallback13775Tests", "FieldBeforeChanceChoices10868Tests", "FieldChaseCard10868Tests", "FieldContenderChooserPresentation10868Tests", "FieldExpectationsCard10868Tests", "FieldFinishComparison10868Tests", "FieldHistoryWeatherTriangle10868Tests", "FieldMovementCard10868Tests", "FieldOutlookBars10868Tests", "FieldPhaseHeadline10868Tests", "FieldProbabilityHistoryPresentation10868Tests", "FieldRacingFinishReuse10868Tests", "FieldRacingWinPodiumPresentation10868Tests", "FinalComparisonSoccerPeriod11296Tests", "FinalForecastComparison11296Tests", "FinishedPeriodClock12578Tests", "FoldedBlendPreview10090Tests", "FollowUpPolishItem6Tests", "FullscreenChartAlwaysPrintsTheNumbers9185Tests", "GameActivityCrestsTests", "GameCardChanceFullSizeAsk2Tests", "GameChartDarkLabelContrast13759Tests", "GamePageOrderAndNames12578Tests", "GamePlayCardTimeDisplayTests", "GameSegmentsFallbackNeverDisagreesWithTheTotal9067Tests", "GameSegmentsIsCompleteOrNotDrawn9067Tests", "GameSegmentsTotalStaysOnScreen4089Tests", "GetProbabilityBothTeams10873Tests", "GolfFinishExpectationPresentation10868Tests", "GroupingMachineryLargerText12312Tests", "HeaderAndFinalCardFit11285Tests", "HeadlineDisclosure9483Tests", "HeroSaysTheCountdownOnce6544Tests", "HubOtherMarkets11547Tests", "InstalledTimingSeam10090Tests", "KitV1Renderer366BTests", "LargestTextIPadAndMacCardsOvernight8Tests", "LiquidityMarkPresentationTests", "LiveBlendCaptureTests920", "LiveCardDrawsOneSentence5868Tests", "LiveCardEarlierForecastA3Tests", "LiveChartEdgeRenderSmokeTests920", "LiveChartEdgeTests920", "LiveGameToolbarHoldStill14341Tests", "LivePregameComparison11296Tests", "LiveProjectedFinalOnCardsAndPage2920Tests", "LiveProjectionNeedsAScore5697Tests", "LiveSparklineDomainTests", "LiveSportsCardTidy11422Tests", "LiveStatusTextTests", "MarketQuotedUnitTests", "MyStuffChronologicalOrder13122Tests", "NBAStoryStream9483Tests", "NFLEventCards9483Tests", "NFLMilestoneHeadshot11285Tests", "NFLReaderBuild65Feedback11285Tests", "NoOpeningAsCurrentChance12824Tests", "OddsChartAllRangeEndMarkerAndAxis13689Tests", "OddsChartAxisFitTests", "OddsChartAxisFitsTheRealGameDomain1833Tests", "OddsChartAxisTests", "OddsChartEdgeLabelTests", "OddsChartEmptyStateRenderSmokeTests", "OddsChartEmptyStateTests", "OddsChartMomentsTests", "OddsChartNoReadingsTests", "OddsChartPointsTests", "OddsChartSettledCopyTests", "OddsChartXAxisPlanTests", "OneClockPerPage1833Tests", "OneControlOneWindowReadableClock8481Tests", "OpenExtremePercent14703Tests", "PeriodColumnLabelTests", "PeriodLabelAndChartRegex14993Tests", "PeriodLabelSpentClock11220Tests", "PeriodMarkerProvenanceReachesThePhone3348Tests", "PlayedCountAbsenceArbitrationTests", "PlayerAwardsRowLayoutTests", "PlayerDuelGameHistoryReuse10868Tests", "PlayerMilestoneComparison9483Tests", "PlayerMilestoneProfile10868Tests", "PlayerPropAttributionTests", "PlayerPropVerdictTests", "PlayerPropsField5176Tests", "PlayerPropsTeamTests", "PregameQuiet12578Tests", "ProjectedFinalPointsLeagues10549Tests", "ProjectedFinalPointsMount10239Tests", "ProjectedFinalScoreFullScreen14111Tests", "ProjectedFinalScoreOrder14113Tests", "ProjectedPointsParity10549Tests", "PropExpectationActual10237Tests", "PropsBrowseFirst10830Tests", "PropsScriptPregameTickTests", "PropsStatNameIsNeverClipped10076Tests", "PublicationAxisInk4974Tests", "PublicationCheckpointChart4974Tests", "RaceChartTests", "RacingSharedHistoryContract10868Tests", "RacingWinPodiumAdapter10868Tests", "ReadableCompactEventMarkets10830Tests", "RealPageCorrections9483Tests", "RecognizableNFLPage9483Tests", "RedundantHeadingLabelTests", "SavedItemWidgetSettledResult10875Tests", "ScoreDifferentialChartChipTests", "ScoreDifferentialChartRenderSmokeTests", "ScorelessLiveTennis250ATests", "ScrubReadoutDatesCarriedState925Tests", "SearchSuggestionFinalScore10598Tests", "SettledBoardShowsNoMovement5945Tests", "SettledRows14704Tests", "SinceStartHonorsTheKickoffFlag7878Tests", "SiriTip12315Tests", "SiriWeekendChance11664Tests", "SmallNumberCardGuardTests", "SoccerFinishedPregameAway13292Tests", "SoccerWithheldAwayNotice250ATests", "SportsFuturesShelf13013Tests", "Stanford233AHeadlineAndChartTests", "SubsecondHeldDelivery10090Tests", "SuspendedCardPrintsPreMatch6010Tests", "SuspendedCardSaysItOnce6528Tests", "SuspendedProjectionTests", "TeamTextContrastTests", "TennisEnlargedFullSizePlotFloor10796Tests", "TennisFinalHeadlineProbabilityFirst9483Tests", "TennisRecordedChanceBeforeScheduledStart9483Tests", "TennisTiebreakPointsSat6Tests", "TheAccuracyScreenIsCalledAccuracy8517Tests", "TheBucketColumnIsAMeanNotAMaximum7174Tests", "TheBuild93TailCrossesTheHeadlineOnce10090Tests", "TheChartEndsOnTheCommittedHeadlineOverAnOlderPin10090Tests", "TheChartIsLiveOnlyWhenTheHeadlineIsCurrent9483Tests", "TheChartIsOfferedEveryPagePayload10090Tests", "TheChartLineJoinsRoundSoAWiggleKeepsItsHeight10090Tests", "TheChartReadoutPrintsTheHerosPair9015Tests", "TheComposedHeroStaysTruthfulAcrossACommitFloor10090Tests", "TheEkgReplacesTheInfoMark10090Tests", "TheEventHeadlinePrintsTenthsAndConfirmedAt10090Tests", "TheEventPageEkgBeatsOnlyOnEvidence10090Tests", "TheEventPageGivesTheChartTheRoom10830Tests", "TheEventPageReadsOneDisplayClock9483Tests", "TheFreshnessDetailsFollowTheirPage11703Tests", "TheHeadlineLeadsWithTheProbabilities9483Tests", "TheHeldChartEndsOnThePreviewAtItsObservation10090Tests", "TheHeldChartKeepsThePreviewOverACarryForwardMinute10090Tests", "TheInlineChartScrubShowsATooltip8651Tests", "TheLiveChartEndCarriesTheHeroNumber9436Tests", "TheLiveMarginTileReadsTheHeadlinesPair9483Tests", "ThePageRemembersItsChartWindowOpening10090Tests", "TheRestingReadoutPrintsWhereTheLineEnds8652Tests", "TheRunLineIsNotAProjectedMargin8617Tests", "TheServedEvidenceContractRenderSmokeTests7878", "ThinCategoryRowIsNotAHeadline8917Tests", "ThreeWayCardSizing13121Tests", "ThreeWayLiveStreamGuard13509Tests", "TotalPointsSpectrumLadderScopeTests", "TournamentHubPresentationTests", "TournamentHubPropsTests", "TournamentHubRenderSmokeTests", "VenueSettledHero6381Tests", "VisibleLivePriceStatusTests", "VoiceOverSpeaksTheReadoutsGuard9185Tests", "WatchFutures846Tests", "WatchMatchupReading217Tests", "WatchSmallAndLockScreenMatchup13430Tests"]], "leave_minutes": 15, "first": ["CutoffsAndSetNoun13386Tests", "DiscoverCachedPhotoFlash13670Tests", "FirstRunChecklist364ATests", "FooterRefreshSaysWhatItIsDoing1472Tests", "GameCardAX5Layout466ATests", "GroupingMachinery12288Tests"], "first_minutes": 8, "env": {"TEST_RUNNER_BUILDER_C_RENDER_13386_DIR": "/tmp/sweep1223/out"}, "baseline_of": null}, {"sha": "fee28349e96184d149f42cf023bd40cc5cb84e1d", "key": "master", "name": "plain master", "classes": [], "need_minutes": 6, "mac": false, "pics": ["SweepPicHChartRangeTests", "SweepPicJArenaTests"], "shots": "before", "groups": [], "leave_minutes": 0, "first": ["CutoffsAndSetNoun13386Tests", "DiscoverCachedPhotoFlash13670Tests", "FirstRunChecklist364ATests", "FooterRefreshSaysWhatItIsDoing1472Tests", "GameCardAX5Layout466ATests", "GroupingMachinery12288Tests"], "first_minutes": 8, "env": {"TEST_RUNNER_BUILDER_C_RENDER_13386_DIR": "/tmp/sweep1223/out"}, "baseline_of": ["joined"]}], "only_steps": true, "limit_minutes": 85, "workers": 1, "variants": [], "suspects": [], "new": [], "core": [], "wide": [], "pics": [], "scratch_in_trees": true}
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


def flag(kind, *parts):
    """Also as a notice on the job: those stay readable when the log itself is lost."""
    flag.used[kind] = flag.used.get(kind, 0) + 1
    if flag.used[kind] <= 10:
        print("::%s title=SWEEP::%s" % (kind, " ".join(str(x) for x in parts)[:900]), flush=True)


flag.used = {}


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
    flag("notice" if rc == 0 else "error", "BUILD", label, "exit", rc, "took %.1fm" % ((time.time() - t) / 60),
         "errors %d" % len(errs), "; ".join("%s:%s %s" % (os.path.basename(e[0]), e[1], e[3][:160]) for e in errs[:5]))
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
    bad = sorted("%s.%s" % (c, x) for c, v in res.items() for x, state in v.items() if state == "failed")
    flag("notice", "TESTS", label, "classes %d of %d" % (len(res), len(classes)), "passed", n["passed"], "failed", n["failed"],
         "skipped", n["skipped"], "at", clock())
    if bad:
        flag("warning", "FAILED", label, " ".join(bad))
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
        if step.get("baseline_of"):
            red = sorted({c for k in step["baseline_of"] for c, _ in failing(seen.get(k, {}))} - set(step.get("first") or []))
            say("BASELINE for", len(red), "classes that failed before:", " ".join(red) or "none")
            groups = [red] + groups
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
