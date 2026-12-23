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
{"master": "ff6911a26f6d2d3549890e6169acb1951ae94ee9", "pulls": ["16441", "16446", "16453", "16454", "16462", "16464", "16467", "16475", "16479", "16490", "16497+16500"], "heads": {"16441": "94e2bbc73d6117ab43075dd57a2d15256ff9a263", "16446": "cc534bdf9e7180d4215a317091e71c4cbdcd3c4e", "16453": "ab28894c7ba4ce72e156499a121f821344b3919c", "16454": "dfd31cb69e04ca50520d7526b45a775822ade084", "16462": "7b224570c1ca129d1f302ae3628bb4c71f8afa72", "16464": "dc5b13c516476c6771b3126058717d6bb72a2337", "16467": "46006b2afadb7e9df88eca186bdd82412c9a5532", "16475": "dda4db4674f528d989bed782262bab2d18122add", "16479": "d480665aab9d5b2cb760faba75ae786c55b25ad7", "16490": "dbe6b0afb3dd5581f5ee0a725f533c1d883bae58", "16497+16500": "8164597cc9a7b951ccdaa54d86ce5ed581883b99"}, "files": {"ios/Bain Luck/Bain Luck/Components/TeamLogoView.swift": ["16441"], "ios/Bain Luck/Bain Luck/Utilities/FirstRunChecklistModels364A.swift": ["16441", "16462"], "ios/Bain Luck/Bain Luck/Utilities/TwoOutcomePairDisplay15205.swift": ["16441"], "ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift": ["16441"], "ios/Bain Luck/Bain Luck/Views/MyStuffLandingView295A.swift": ["16441", "16462", "16479"], "ios/Bain Luck/BainLuckTests/VoiceOverOneStop13724Tests.swift": ["16441"], "ios/Bain Luck/Bain Luck/Components/EvolutionChartView.swift": ["16446", "16462", "16464", "16475"], "ios/Bain Luck/BainLuckTests/ASparseWindowKeepsItsRangeControls7350Tests.swift": ["16446", "16475"], "ios/Bain Luck/Bain Luck/ViewModels/DailyGameViewModel12619.swift": ["16453"], "ios/Bain Luck/BainLuckTests/PlayDoorWelcomeBack15310Tests.swift": ["16453"], "ios/Bain Luck/Bain Luck/Components/FuturesAtlasPresentation11666.swift": ["16454", "16462", "16464", "16475", "16479", "16497+16500"], "ios/Bain Luck/BainLuckTests/FuturesUnpricedInPlayLeads15378Tests.swift": ["16454"], "ios/Bain Luck/Bain Luck/AppClip12307/ClipInvocation12307.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ChartReadoutPhase9483.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/DailyGameGroupBoardCard12619.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlas11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasChartMarks11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasCombatCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasCricketCards11666.swift": ["16462", "16464"], "ios/Bain Luck/Bain Luck/Components/EventAtlasFootballCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasLacrosseDartsSquashCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasMlbCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasNhlCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasRugbyAflCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasSoccerCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasSoccerStoryCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasStoryCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventAtlasTennisCards11666.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/EventCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/GamePlayCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/GroupingMachineryViews12288.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/LiquidityMarkView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/LivePriceChangeFeedback.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/MakeBainLuckYoursCard14536.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/OddsChartView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/PlayerPropsCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/PlayerStatCardView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ProjectedFinalPointsChartView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/RelativeTimeText.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/ResolutionCard.swift": ["16462", "16497+16500"], "ios/Bain Luck/Bain Luck/Components/SourceMarkView12581.swift": ["16462", "16467"], "ios/Bain Luck/Bain Luck/Components/StatusBadge.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/TennisChartReading9483.swift": ["16462"], "ios/Bain Luck/Bain Luck/Components/VisibleLivePriceStatusView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Intents/ProbabilityAnswer10873.swift": ["16462", "16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/CalibrationCorrections.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/CalibrationStaleness.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/DiscoverPullRefreshNotice.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/EventSportHeadlines12472.swift": ["16462", "16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/EvolutionArchiveProvenance683.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/FormattingUtilities.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/LivePregameComparison11296.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/LiveUpdateStream10090.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/PlayerPropsFamily.swift": ["16462"], "ios/Bain Luck/Bain Luck/Utilities/RacingFieldPageAdapter10868.swift": ["16462", "16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/TournamentHubPresentation.swift": ["16462"], "ios/Bain Luck/Bain Luck/ViewModels/CalibrationViewModel.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/BugReportView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/CalibrationView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/DiscoverView.swift": ["16462", "16464", "16497+16500"], "ios/Bain Luck/Bain Luck/Views/EventDetailView.swift": ["16462", "16497+16500"], "ios/Bain Luck/Bain Luck/Views/FriendChallengeView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Views/FuturesDetailView.swift": ["16462", "16479", "16497+16500"], "ios/Bain Luck/Bain Luck/Views/MyStuffView.swift": ["16462", "16479"], "ios/Bain Luck/Bain Luck/Views/PoliticsView.swift": ["16462"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedItemOpenIntent12305.swift": ["16462"], "ios/Bain Luck/BainLuckTests/APullOnDiscoverCompletesAndSaysSo7074Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ARefreshReportsItsOwnOutcome7170Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/AccountPitchCard14536Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/AppClip12307Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CalibrationCensoredSourceRow6211Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CalibrationRowOrderingTests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ChartReadoutNamesPhaseAndTime9483Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ChartSingleClock12628Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/CompactGameCard12616Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/DailyGameLargestText14822A8Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasHeadlineE1_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasMlbCardsE6a_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasNhlCardsE6b_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasSoccerCardsE6c_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasSoccerStoryCards11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EventAtlasTennisCardsE6d_11666Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/EvolutionArchiveProvenance683Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/Fixtures/ruled_out_words_14669.json": ["16462"], "ios/Bain Luck/BainLuckTests/FooterRefreshSaysWhatItIsDoing1472Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/FuturesAgeAndCanonicalHistory12633Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/FuturesAtlasPresentation11666Tests.swift": ["16462", "16479"], "ios/Bain Luck/BainLuckTests/LiveUpdatePopover12938Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/MarketDetailsPlainCopy14194Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/MyStuffPinnedStability14337Tests.swift": ["16462", "16479"], "ios/Bain Luck/BainLuckTests/MyStuffTeamFuturesFailure13552Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/NoRuledWordsAndVoiceOverParity14701Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/ReadableCompactEventMarkets10830Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/SourceMarkAndAge12578Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/SuspendedNoResult563A14432Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TennisRecordedChanceBeforeScheduledStart9483Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TheEventPageEkgBeatsOnlyOnEvidence10090Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TheEventPageGivesTheChartTheRoom10830Tests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/TournamentHubPresentationTests.swift": ["16462"], "ios/Bain Luck/BainLuckTests/WatchFutures846Tests.swift": ["16462"], "ios/Bain Luck/BainLuckUITests/AReaderCanSeeTheFooterRefreshWorking1472Tests.swift": ["16462"], "ios/Bain Luck/BainLuckUITests/AReaderCanSwipeAndRefreshDiscoverTests.swift": ["16462"], "ios/Bain Luck/BainLuckWatch Watch App/WatchFutureDetailView15195.swift": ["16462"], "ios/Bain Luck/Bain Luck/Bain_LuckApp.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/CardContextMenu.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/ChartScaleRule201.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/EventPropsMatrixView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/LadderCardView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Intents/IntentRouteCloser10873.swift": ["16464"], "ios/Bain Luck/Bain Luck/Models/GroupingMachineryModels12288.swift": ["16464"], "ios/Bain Luck/Bain Luck/Models/LiveCollections16165.swift": ["16464"], "ios/Bain Luck/Bain Luck/Services/ContainerHubService.swift": ["16464"], "ios/Bain Luck/Bain Luck/Services/NavigationCoordinator.swift": ["16464"], "ios/Bain Luck/Bain Luck/Spotlight/SpotlightHooks10874.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/DiscoverCardVisuals.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/EventPropsMatrixSelection.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/SetShareSheetPresenter13103.swift": ["16464"], "ios/Bain Luck/Bain Luck/Utilities/ShareURLs.swift": ["16464"], "ios/Bain Luck/Bain Luck/ViewModels/ContainerHubViewModel.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/ContainerHubView.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/SharedLinkArrivalView212A.swift": ["16464"], "ios/Bain Luck/Bain Luck/Views/TeamDetailView.swift": ["16464"], "ios/Bain Luck/BainLuckTests/BadgeLettersResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/ContainerHubNavigationTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/ContainerHubServiceTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DarkTeamInk13764Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverCachedPhotoFlash13670Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverGroupBanner12840Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/DiscoverGroupedCardsSwipeAndActionBar14193Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/EventPropsMatrix10236Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/IntentRouteCloser10873Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/OutgoingShareURLAndAnalytics14758Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/Ruling201ChartScaleAndHeaderTests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/SetShareButton13103Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/TextSitesResolveTeamColourThroughTheFloor7036Tests.swift": ["16464"], "ios/Bain Luck/BainLuckTests/UniversalLinkCollections13103Tests.swift": ["16464"], "ios/Bain Luck/Bain Luck/Components/DistributionCardView.swift": ["16467"], "ios/Bain Luck/Bain Luck/Models/SourceMark12581.swift": ["16467"], "ios/Bain Luck/BainLuckTests/FilmAndDistributionPosters15079Tests.swift": ["16467"], "ios/Bain Luck/BainLuckTests/SourceSheetRecordedTime13263Tests.swift": ["16467"], "ios/Bain Luck/Bain Luck/Models/FuturesModels.swift": ["16475", "16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/EvolutionFullRange683.swift": ["16475"], "ios/Bain Luck/Bain Luck/Utilities/VerifiedTitleHistory10244.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartBackgroundHistory14465Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartCard14887Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/MarketChartOpensOnItsWholeHistory14007Tests.swift": ["16475"], "ios/Bain Luck/BainLuckTests/NoFirstScreenPicker192ATests.swift": ["16475"], "ios/Bain Luck/BainLuckUITests/AReaderCanReachOlderPricesFromASparseChart7350Tests.swift": ["16475"], "ios/Bain Luck/Bain Luck/Models/RodeoAndShowdownModels14919.swift": ["16479"], "ios/Bain Luck/Bain Luck/Services/DailyGameCardRating15018.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/RodeoCopy14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/RodeoRules14919.swift": ["16479"], "ios/Bain Luck/Bain Luck/Utilities/Search840D.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/MyStuffLandingViewModel295A.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/RodeoViewModel14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/ViewModels/SavedPinContentViewModel.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/RodeoView14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/SearchView.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownLinkRoundView15350.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownSharePlayViews15250.swift": ["16479"], "ios/Bain Luck/Bain Luck/Views/ShowdownView14973.swift": ["16479"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedGameHeadlineWidget12616.swift": ["16479"], "ios/Bain Luck/Bain Luck/Widgets10875/SavedWidgetReading10875.swift": ["16479"], "ios/Bain Luck/BainLuckMessages/MessagesShowdownView15351.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Fixtures/rodeo_and_showdown_parity_14919_fixture.json": ["16479"], "ios/Bain Luck/BainLuckTests/Rodeo14973Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/RodeoAndShowdownRules14919Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/RodeoPureLuck15557Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Search840DTests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/Showdown14973Tests.swift": ["16479"], "ios/Bain Luck/BainLuckTests/WidgetFeedDecodeTests.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/BainLuckWidget.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/LiveGamesWidget.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/SavedWidgetLooks12466.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/WidgetAPIClient.swift": ["16479"], "ios/Bain Luck/BainLuckWidget/WidgetFeedDecoding.swift": ["16479"], "ios/Bain Luck/Bain Luck/Services/APIClient.swift": ["16490"], "ios/Bain Luck/Bain Luck/ViewModels/TasteArenaViewModel.swift": ["16490"], "ios/Bain Luck/Bain Luck/Views/TasteArenaView.swift": ["16490"], "ios/Bain Luck/BainLuckTests/TasteArenaDealKey16313Tests.swift": ["16490"], "ios/Bain Luck/BainLuckTests/TasteArenaModeSwitchingTests.swift": ["16490"], "ios/Bain Luck/Bain Luck/Components/EventSportHeadlineCard12472.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Components/PlayableGameLabelCard16316.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Components/PriceAgeMarkView.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Components/UnifiedLabelCard14562.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Models/DailyLabelingModels14562.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Models/FeedModels.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Models/OnboardingModels.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/FuturesDetailRowValue.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/SettledResultDisplay698.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/SourceAge.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Utilities/SportsLeagueVisibility14338.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/ViewModels/DiscoverViewModel.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/ViewModels/OnboardingViewModel.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/ViewModels/PreferencesViewModel.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Views/DailyLabelingView14562.swift": ["16497+16500"], "ios/Bain Luck/Bain Luck/Views/PreferencesView.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/ASettledCoinFlipSaysResultUnknown698Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/ChecklistAdditiveAndPreferencesWording13779Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/CutoffsAndSetNoun13386Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/DailyLabeling14562Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/DiscoverAndPreferencesCutoffs13832Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/GradingInboxBack16314Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/GradingInboxBackKeepsWhatWasSaved16314Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/InterestLevels14346Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/InterestsWording530A14221Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/PlayableGameLabelCard16316Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/PriceAgeMarkTests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/RelatedNextTeamBoard15292Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/SettingsInterestTileNamesAreReadable6681Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/SettingsInterestsShowWhatTheReaderStored6671Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/SportsCollapsibleLeagues14338Tests.swift": ["16497+16500"], "ios/Bain Luck/BainLuckTests/SportsFollowedTeamOpensLeague14514Tests.swift": ["16497+16500"]}, "extra": [{"sha": "b581faa5ea4e85b62b078e5ce1033d580c6411d0", "key": "twelve", "name": "plain master with all twelve app pull requests at their present heads", "classes": [], "need_minutes": 6, "mac": false, "pics": [], "pics_minutes": 6, "shots": "after", "groups": null, "leave_minutes": 0, "first": null, "first_minutes": 7, "env": null, "baseline_of": null, "group_minutes": null, "sets": [{"name": "asked", "each": true, "classes": ["ContainerHubServiceTests", "ContainerHubViewModelTests", "ContainerHubTransientRetry108Tests", "ContainerHubUnavailable15454Tests", "UniversalLinkCollections13103Tests", "SetShareButton13103Tests", "DiscoverCachedPhotoFlash13670Tests", "GradingInboxBackKeepsWhatWasSaved16314Tests", "GradingInboxBack16314Tests", "PlayableGameLabelCard16316Tests", "InterestLevels14346Tests", "LabelReviewInboxTests", "LabelAssignedSetTests", "LabelerDailyReminder14562Tests", "DailyLabeling14562Tests", "TasteArenaDealKey16313Tests", "TasteArenaModeSwitchingTests", "TasteArenaReduceMotionTests", "RelatedNextTeamBoard15292Tests", "PriceAgeMarkTests", "SportsFollowedTeamOpensLeague14514Tests"], "minutes": 10, "env": null}, {"name": "pictures", "each": true, "classes": ["SweepPicNSavedAnswerTests", "SweepPicJArenaTests", "SweepPicKOldChanceTests", "SweepPicLInterestsAndInboxTests", "SweepPicMNotSavedTests"], "minutes": 9, "env": {"TEST_RUNNER_TZ": "America/Los_Angeles"}, "shots": "after"}, {"name": "own1", "classes": ["APullOnDiscoverCompletesAndSaysSo7074Tests", "ARefreshReportsItsOwnOutcome7170Tests", "ASettledCoinFlipSaysResultUnknown698Tests", "ASparseWindowKeepsItsRangeControls7350Tests", "AppClip12307Tests", "BadgeLettersResolveTeamColourThroughTheFloor7036Tests", "CalibrationCensoredSourceRow6211Tests", "CalibrationRowOrderingTests", "ChartReadoutNamesPhaseAndTime9483Tests", "ChecklistAdditiveAndPreferencesWording13779Tests", "CompactGameCard12616Tests", "ContainerHubNavigationTests", "DarkTeamInk13764Tests", "EventAtlasHeadlineE1_11666Tests", "EventAtlasMlbCardsE6a_11666Tests", "EventAtlasNhlCardsE6b_11666Tests", "EventAtlasSoccerCardsE6c_11666Tests", "EventAtlasSoccerStoryCards11666Tests", "EventAtlasTennisCardsE6d_11666Tests", "EventPropsMatrix10236Tests", "EvolutionArchiveProvenance683Tests", "EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests", "FuturesAgeAndCanonicalHistory12633Tests", "FuturesAtlasPresentation11666Tests", "IntentRouteCloser10873Tests", "NoRuledWordsAndVoiceOverParity14701Tests", "OutgoingShareURLAndAnalytics14758Tests", "ProjectedAgeAndOpeningScore12578Tests", "ReadableCompactEventMarkets10830Tests", "SettingsInterestTileNamesAreReadable6681Tests", "SettingsInterestsShowWhatTheReaderStored6671Tests", "SourceMark12581Tests", "SuspendedNoResult563A14432Tests", "TennisRecordedChanceBeforeScheduledStart9483Tests", "TheEventPageEkgBeatsOnlyOnEvidence10090Tests", "TheEventPageGivesTheChartTheRoom10830Tests", "TournamentHubPresentationTests", "AccountPitchCard14536Tests", "ChartSingleClock12628Tests", "CutoffsAndSetNoun13386Tests", "DailyGameLargestText14822A8Tests", "DiscoverAndPreferencesCutoffs13832Tests", "DiscoverGroupBanner12840Tests", "DiscoverGroupedCardsSwipeAndActionBar14193Tests", "InterestsWording530A14221Tests", "LiveUpdatePopover12938Tests", "MyStuffPinnedStability14337Tests", "SportsCollapsibleLeagues14338Tests", "WatchFutures846Tests"], "minutes": 20, "each": true, "env": null}, {"name": "small1", "classes": ["AControlThatChangesNothingIsAbsent9140Tests", "AFightsTwoPercentsAgree6816Tests", "AFuturesChartSaysWhatItObserved7077Tests", "AGolfTournamentCardOpensThatTournament1471Tests", "AHeldSteadyChartSaysUnchanged10141Tests", "ANullChangeIsNotSpokenAsUnchanged7285Tests", "APIClientFeedEditionTransport5105Tests", "APIClientFeedIdentityTests", "APIClientFeedStoreTests", "APIClientPublications4974Tests", "APageAndItsChartShareOneHistoryRead10090Tests", "AReaderCanScrollPastTheChart6705Tests", "ARigsTapsDoNotMintPersonalizationRowsTests", "ASettlementPointIsNotAPrice10955Tests", "ATouchdownOnTheChartShowsTheScoreItMade8565Tests", "AUFCCardOpensThatFightCard6667Tests", "AboutApprovedCopy12672Tests", "AccountDeletionAppleGrant15370Tests", "AccountDeletionIsReachableAndHonest678Tests", "AccountDeletionRotatesSessionIdentity678Tests", "AskBainLuck12417Tests", "BugReportReceiptTests", "CalibrationMathTests", "CalibrationServedSourceLabels3393Tests", "ChartScaleRule12750Tests", "ChartTableSumsTo100_8109Tests", "ContainerDiscoveryServiceTests", "DailyGameAccountSync15290Tests", "DailyGameBoardIdentity555Tests", "DailyGameCall376TypedNamesTests", "DailyGameCardRating15018Tests", "DailyGamePackVersion545Tests", "DailyGameTrack3BoardSyncTests", "DetailReadClockExchange10090Tests", "DifferentiateWithoutColor12317Tests", "DiscoverFeedAvailabilityTests", "DiscoverFuturesCardSumsTo100Tests", "DiscoverPrincipalGateTests", "EventPublicationAdoption4974Tests", "EvolutionChartContinuousLine14238Tests", "EvolutionChartDateLabels108Tests", "EvolutionChartQuietStretchIsAGap11184Tests", "EvolutionControlBarLayoutTests", "EvolutionMaximumTextDatesAndNames4445And8429Tests", "FuturesDetailSumsTo100_8097Tests", "InterruptedPricePairRecovery837Tests", "LargeTextNoCutoffs14200Tests", "LeagueMarketsDecodeAgainstProduction888Tests", "MachineryProposalControls14353Tests", "MetricKitForwarder12309Tests", "NativeAccountIsolationTests", "NativeLabelingDriftGateTests", "PlayDoorStats15594Tests", "PlayDoorWelcomeBack15310Tests", "PoliticsCardMoreCountIsThePagesCount9109Tests", "ProductionNetworkGuard15087Tests", "PublicationJourney4974Tests", "RacingFieldPageAdapter10868Tests", "RateLimitQuietRetry14911Tests", "RenderedPercentContractTests", "RevisionRereadBypassesLocalCache837Tests", "RodeoAndShowdownRules14919Tests", "SearchNumberShortcuts15578Tests", "ServerBuiltFixturesDecodeTests", "SettledSourceMarkSheet15958Tests", "SignOutDeviceDetach12569Tests", "SignalBarsTapAndPopup15082Tests", "SixCPIBlocksAreSixDistinctReleases2564Tests", "SourceSheetRecordedTime13263Tests", "SportsFeedNetworkTraceTests", "SpotlightIndex10874Tests", "TeamChampionshipPathSourceMarks12959Tests", "TeamPageProbabilities6444Tests", "TeamScheduleSourceMarks12926Tests", "TeamSeasonFuturesSourceMarks12957Tests", "TheServedEvidenceContractDecidesWhereTheLineBreaks7878Tests", "TheWidestChartAsksForTheWholeRecoveredHistory683Tests", "VerifiedTitleHistory10244Tests", "VerifiedTitleReconciliation9387Tests", "WelcomeOnboardingPublishesNoStatistic7580Tests", "ChartHistoryRange13606Tests", "DailyGameBackTomorrowPendingE2_15268Tests", "FirstTenMinutes14519Tests", "FullFieldSheetTitle13127Tests", "FuturesDetailLargerText12312Tests", "FuturesUnpricedInPlayLeads15378Tests", "GroupingMachinery12288Tests", "MarketChartBackgroundHistory14465Tests", "MarketChartFastLoad14373Tests", "PairedCardSourceSheet14326Tests", "ReleaseReadinessWalk107Tests", "SearchAndHubSourceMarks12865Tests", "SeveralCanHappenCard14561Tests", "SixItemsA11yAndAX5Sweep108Tests", "SourceMarkRenderedPercent13326Tests", "SportsTabPillsAndLeagueGames13001Tests", "TournamentResultSourceMarks12962Tests", "UnifiedCategoryTemplate498ATests"], "minutes": 36, "env": null}, {"name": "p164791", "classes": ["ACountdownChipKeepsAgeing7019Tests", "AFuturesStartOnOrAfterItsResolveIsNotAStart9107Tests", "AFuturesStartPrintsItsDeclaredDay10246Tests", "AHeroMoveAgreesWithTheTable6931Tests", "APinManagement9875Tests", "AppIcon12314Tests", "BookmarkPinEverywhereTests", "BrowseHidesTheChallengeTile6445Tests", "ChecklistFirstWeekEvents13261Tests", "ContextualTips10876Tests", "ContrastCaption14705Tests", "DailyGameTabAndBadge624A625ATests", "DiscoverFuturesHeroArtTests", "EmptyStates14708Tests", "EveryLinkLandsTests", "FuturesWonRungConsistency15189Tests", "FuturesZeroPercentLabel5899Tests", "GameActivity250ATests", "GameActivityServedResult10864Tests", "GameActivitySnapshotTests", "HeadlineStyleTable199Tests", "IPadTwoColumnLeagueAndMyStuff108Tests", "JourneyCapsuleResolvesTeamColourThroughTheFloor7036Tests", "LaunchRigContractTests", "ListCardMasonryTests", "LiveActivityWholePercents395Tests", "LoneProbabilityNamesItsSideTests", "MacSearchResultActions10878Tests", "MarketDetailsGradedRowsSayWonOrLost10964Tests", "MyStuffLeagueError14655Tests", "NoGamblingPropVerdictWords488Tests", "OneGameCardTeamAndSearch183ATests", "OneTypeTableEverywhere199Tests", "PendingRouteReachabilityTests", "PendingSearchQuerySurvivalTests", "PredictionsExperienceIsGatedEverywhere6501Tests", "PriceAgeIsThePriceClock6018Tests", "ReduceMotionGuard12527Tests", "RodeoPureLuck15557Tests", "RodeoShowdownCardRating15363Tests", "RodeoSpreadDealCall384Tests", "Ruling221DarkTeamContrastTests", "SavedGameWidgetAndWristTileSat5Tests", "SavedItemControl12305Tests", "SavedItemWidget10875Tests", "SavedWidgetArt12466Tests", "Search840DTests", "SearchAnswerGradedLeaderReadsAsResult8640Tests", "SearchCollectionConsumerTests", "SearchCollectionViewModelTests", "SearchDateLadderAnswer9963Tests", "SearchDeclaresDegraded1740Tests", "SearchNoRecentProbability15378Tests", "SearchRowIsDatedAndExplained6444Tests", "SearchTeamRowSportLabelTests", "ShareSentenceParity656ATests", "ShowdownSharePlay15250Tests", "SportCategoryLabelSingleSourceTests", "StartIsTbdPrintsNoClock8841Tests", "TeamLabelSingleSourceAcrossTargetsTests", "TheHeroBackdropIsAFloorNotAHeight7074Tests", "TypeaheadRowHitAreaTests", "Vocabulary644ATests", "VoiceOverExternalSurfaces13662Tests", "WalkRoundTwoMac14341Tests", "WatchSmartStackPill13659Tests", "WidgetAndLiveActivity13392Tests", "WidgetDiscoverLifecycleTests", "WidgetFeedDecodeTests", "WidgetsWatchCalibration214A1Tests", "BrowseHome402AFirstDraftTests", "BrowseNoFinishedEventLinks13662Tests", "FinishedChanceAndMoreSport13168Tests", "FinishedFeedCardAccessibility11325Tests", "GuestDailyReminderOff15394Tests", "ManagePinsRowAX5NoWordBreak13941Tests", "MessagesShowdown15351Tests", "MyStuff320AX5Cutoff13733Tests", "MyStuffLiveUpdates14363Tests", "MyStuffPinsTruth14460Tests", "Rodeo14973Tests", "SavedItemWidgetLockScreen10875Tests", "SearchEmptyStatePills13672Tests", "SearchFamiliesAndSets14657Tests", "SearchHoldStill14341Tests", "SearchPlaceholderAX5Cutoff13735Tests", "Showdown14973Tests", "ShowdownCall284Seeded15478Tests", "ShowdownCardsRule743A15315Tests", "ShowdownLinkRound15350Tests", "ShowdownPureLuckHiddenAndRuleLine15393Tests", "ThreeReaderFaults14772Job8Tests"], "minutes": 37, "env": null}, {"name": "p16500and164971", "classes": ["ACalendarDeadlineKeepsItsDeclaredDay4081Tests", "AControlledChangedRefresh7074Tests", "AFinishedCardPrintsTheNumberItsLineQuotes8622Tests", "AFinishedHeroVerdictLeavesTheCrestsTheirNames8419Tests", "AFixedDiscoverDeckServesThe9648Journey9648Tests", "AFixedRestoredDeckHoldsTheFirstResponse10399Tests", "AGameChartScrubHoldsThePage925Tests", "AGamePageReadsItsHistoryOncePerPayload8651Tests", "ALiveEventPageSaysItsFreshnessOnce8320Tests", "ALiveHeroCarriesTheStoryNotTheContext8320Tests", "ALiveProjectedPointsChartReadsTheClockItsHistoryArrivedOn10478Tests", "APinnedItemShowsInMyStuffOutsideTheTeamFeed10011Tests", "APreKickoffCertaintyIsNotALivePriceTests", "APregameForecastFinalReadsTheLadders9496Tests", "AProvisionalBlendShowsInTheHeldHeadline10090Tests", "AQuietLegOnALiveCardSaysSoTests", "ARefreshDoesNotUndoASwipe5951Tests", "AScrolledFrameDoesNotReachPageState8651Tests", "AScrubDoesNotRebuildTheChartOrThePage8651Tests", "ASettledHalfCardReadsItsResultFromGrades9108Tests", "AStaleLivePropIsNotACurrentChance10236Tests", "AStaleSportsbookRowSaysHowOldItIs7926Tests", "ATileSaysPregameOnlyOverAPregameNumber6290Tests", "AmazingHeadlinesOvernight4Tests", "AnOpenSheetsAgeKeepsCounting10973Tests", "AnOpenedStreamIsNotAPushedPrice8320Tests", "AnOpeningHeroIsNamedAnOpeningLine9470Tests", "CalendarDetail10880Tests", "CalendarICS10880Tests", "Call314SettledMarketTests", "CandidateGroupedCardsSat3Tests", "CardsResolveTeamColourThroughTheFloor7036Tests", "CentralPercentRuleUpperAndLowerTests", "CollegeSchoolNames194ATests", "CrestBadgeNamesAPerson4624Tests", "DailyGame12619Tests", "DiscoverCardDynamicTypeTests", "DiscoverCardPreview10090Tests", "DiscoverCategoryTests", "DiscoverClientFilterFloorTests", "DiscoverColdStartRecoveryTests", "DiscoverCollectionFeed9653Tests", "DiscoverContinuationSectionsTests", "DiscoverCooldownMonoculture5951Tests", "DiscoverEditionSkew108Tests", "DiscoverFeedReconcileTests", "DiscoverFeedSWRTests", "DiscoverGroupedLooks12642Tests", "DiscoverInitialLoadLifetime10094Tests", "DiscoverRightSwipeAndLikeHeart420DTests", "DiscoverScoreRefresh10582Tests", "DiscoverShortPageRefill6444Tests", "DiscoverSingleGameCard190CTests", "DiscoverSpacingTests", "DiscoverSportsNegativesExact9648Tests", "DiscoverStableDeck14228Tests", "DiscoverSwipeTests", "DiscoverThemeCollectionEntry9925Tests", "DiscoverViewModelDeadlineTests", "DiscoverViewModelLoadTests", "DiscoverViewModelPaginationTests", "DiscoverViewModelRebindTests", "EventAtlasGolfTournament11666Tests", "EventAtlasLivePathE5_11666Tests", "EventAtlasRacingCards11666Tests", "EventAtlasStatesE4_11666Tests", "EventBookmakerNamesTests", "EventDetailSuspendedHeroTests", "EventModelsLinkGateTests", "EventNavTitleTests", "EventPageReadableText10796Tests", "EventPageTeamLinks14201Tests", "EventQuestionMatrixMount10238Tests", "EventRefreshTruthTests", "EventSportHeadlines12472Tests", "EverySportsbookIsReachableAndEachCountSaysWhatItCounts10863Tests", "FeedConceptDecodeTests", "FeedViewModelSportsLoadTests", "FinalComparisonSoccerPeriod11296Tests", "FineAndTennisHeadlinesOvernight5Tests", "FirstRunBoostCapAndExpiry405ATests", "FollowUpPolishItem6Tests", "FooterRefreshSaysWhatItIsDoing1472Tests", "FuturesHeroLeadsWithTheMatchWinner8892Tests", "FuturesOpeningOnTheOtherSideIsNotPrinted8313Tests", "GameActivityCrestsTests", "GameChartDarkLabelContrast13759Tests", "GamePageHoldsStill14341Tests", "GamePlayCardTimeDisplayTests", "GameSegmentsFallbackNeverDisagreesWithTheTotal9067Tests", "GameSegmentsIsCompleteOrNotDrawn9067Tests", "GameSegmentsTotalStaysOnScreen4089Tests", "GetProbabilityBothTeams10873Tests", "GolfInProgressNotFinal13391Tests", "GolfLiveHeadlineSat2FTests", "GolfPregameCutoff12740Tests", "GuestSwipeNoSheetCall7114193Tests", "HeaderStyleTitleCaseSat4Tests", "HeroSaysTheCountdownOnce6544Tests", "IPadAndMacPassSat7Tests", "InlineGuessSlotsAreGated7075Tests", "LiveCardColumns204CTests", "LiveCardEarlierForecastA3Tests", "LiveGameToolbarHoldStill14341Tests", "LivePregameComparison11296Tests", "LivePregameLineColours213A214A1Tests", "LiveProjectedFinalOnCardsAndPage2920Tests", "LiveProjectionNeedsAScore5697Tests", "MLBFinalReader11284Tests", "MLBHeadlinesSat2DTests", "MacMainWindow10878Tests", "MacReadingPlace10878Tests", "MarketRefreshHoldStill14341Tests", "MemoizedPresentationTests", "MorningDigestPreferenceTests", "NBAHeadlinesSat2ATests", "NBAStoryStream9483Tests", "NCAABHeadlinesSat2CTests", "NCAAFHeadlinesSat2BTests", "NFLLiveHeadline199Tests", "NFLReaderBuild65Feedback11285Tests", "NativeDiscoverStaleFilterTests", "NativeLifecycleTerminalTests", "NoFakePaused520A14177Tests", "NoFirstScreenPicker192ATests", "NoOpeningAsCurrentChance12824Tests", "NumericSuffixDecodeTests", "NumericSuffixRenderTests", "NumericalMarketScaleOrder228Tests", "OddsChartAxisFitsTheRealGameDomain1833Tests", "OddsChartNoReadingsTests", "OneControlOneWindowReadableClock8481Tests", "PlayedCountAbsenceArbitrationTests", "PlayerAwardsRowLayoutTests", "PregameChartAndProjOvernight2Tests", "ProjectedPointsParity10549Tests", "PropExpectationActual10237Tests", "RacingWinPodiumAdapter10868Tests", "RateLimitAskLess14911Tests", "RealPageCorrections9483Tests", "RecognizableNFLPage9483Tests", "ReviewPromptPolicy12304Tests", "Ruling197TwoTeamSurfacesTests", "SavedItemWidgetParity10875Tests", "ScoreDifferentialChartChipTests", "ScoreDifferentialChartRenderSmokeTests", "ShareInstrumentationTests", "SiriShortcutsAnswerTheDetail10873Tests", "SiriTip12315Tests", "SiriWeekendChance11664Tests", "SportsFinishedAgeOut6440Tests", "Stanford233AHeadlineAndChartTests", "SubsecondHeldDelivery10090Tests", "SuspendedCardPrintsPreMatch6010Tests", "SuspendedProjectionTests", "TeamTextContrastTests", "Telemetry417CAnd424ATests", "TennisFinalHeadlineProbabilityFirst9483Tests", "TennisTiebreakPointsSat6Tests", "TextSitesResolveTeamColourThroughTheFloor7036Tests", "TheChartIsLiveOnlyWhenTheHeadlineIsCurrent9483Tests", "TheChartIsOfferedEveryPagePayload10090Tests", "TheComposedHeroStaysTruthfulAcrossACommitFloor10090Tests", "TheEventHeadlinePrintsTenthsAndConfirmedAt10090Tests", "TheEventPageReadsOneDisplayClock9483Tests", "TheHeadlineLeadsWithTheProbabilities9483Tests"], "minutes": 41, "env": null}], "unless_built": null}], "only_steps": true, "limit_minutes": 84, "workers": 1, "variants": [], "suspects": [], "new": [], "core": [], "wide": [], "pics": [], "scratch_in_trees": true, "boot_first": true, "slim": false}
SWEEP_JSON_END
cat > "$OUT/sweep_run.py" <<'SWEEP_PY_END'
#!/usr/bin/env python3
"""Scratch only (throwaway branch, never merged): build the merged iPhone branches, run the affected
tests, draw the pictures, then do the same on plain master in the same build folder, and print it all."""
import base64, glob, json, os, plistlib, re, shutil, signal, subprocess, sys, threading, time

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
    time.sleep(max(1, LIMIT + 20 - (time.time() - T0)))
    print("SWEEP WATCHDOG out of time, stopping here at %.1fm" % ((time.time() - T0) / 60), flush=True)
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


def rest_simulator():
    """A running simulator beside a build starves a small machine, so it goes to sleep until the next test."""
    if getattr(wait_boot, "done", False) and not CFG.get("boot_first"):
        wait_boot.done = False
        rc = run(["xcrun", "simctl", "shutdown", SIM], os.path.join(OUT, "shutdown.log"), 60)
        say("SIMULATOR asleep, exit", rc, "at", clock())


def build(label, reserve, common=None):
    rest_simulator()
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


def ps():
    """(cpu, memory, pid, name) of every process, the busiest first."""
    rows = []
    for l in subprocess.run(["ps", "-A", "-c", "-r", "-o", "%cpu=", "-o", "%mem=", "-o", "pid=", "-o", "comm="], capture_output=True, text=True).stdout.split("\n"):
        f = l.split(None, 3)
        if len(f) == 4:
            rows.append((float(f[0].replace(",", ".")), f[1], int(f[2]), f[3]))
    return rows


def hogs(when):
    """Names what uses the machine, so a slow job explains itself."""
    s = subprocess.run(["sysctl", "-n", "hw.ncpu", "hw.memsize", "vm.swapusage"], capture_output=True, text=True).stdout.split("\n")
    say("BUSY", when, "|", "; ".join("%d%% cpu %s%% mem %s" % (c, m, n) for c, m, _, n in ps()[:9]),
        "| load %.1f" % os.getloadavg()[0], "| cores", s[0], "memory %d GB" % (int(s[1] or 0) >> 30), "swap", " ".join(s[2].split()), "| at", clock())


CACHE = "update_dyld_sim_shared_cache"
# Work a fresh simulator or a fresh Mac does for later. No test needs it, and it takes the whole small machine.
LATER = {CACHE, "mediaanalysisd", "photoanalysisd", "spotlightknowledged", "spotlightknowledged.updater", "mds_stores",
         "mdworker_shared", "suggestd", "siriinferenced", "siriknowledged", "intelligenceplatformd",
         "intelligencecontextd", "intelligenceplatformcomputed", "duetexpertd", "knowledgeconstructiond", "proactived",
         "geoanalyticsd", "triald", "triald_system", "parsecd", "textunderstandingd"}
asleep = {}


def pause_later_work():
    for cpu, _, pid, name in ps():
        if name in LATER and pid not in asleep and cpu >= 4:
            if subprocess.run(["sudo", "-n", "kill", "-STOP", str(pid)], capture_output=True).returncode == 0:
                asleep[pid] = name
                say("PAUSED", name, "%d%% cpu" % cpu, "at", clock())


def keep_calm():
    while True:
        try:
            pause_later_work()
        except Exception as e:  # never let the helper stop the job
            say("pause helper", repr(e)[:200])
        time.sleep(12)


def calm():
    hogs("after the simulator started")
    if not getattr(calm, "on", False):
        calm.on = True
        threading.Thread(target=keep_calm, daemon=True).start()
    time.sleep(15)
    hogs("after the pause")


def finish_cache(most):
    """Plan B, when no test starts while the library cache is paused: let it finish, alone."""
    LATER.discard(CACHE)
    pids = [pid for pid, name in asleep.items() if name == CACHE]
    for pid in pids:
        subprocess.run(["sudo", "-n", "kill", "-CONT", str(pid)], capture_output=True)
        asleep.pop(pid, None)
    t = time.time()
    while time.time() - t < most and any(name == CACHE for _, _, _, name in ps()):
        time.sleep(5)
    say("LIBRARY CACHE waited %.1fm for" % ((time.time() - t) / 60), len(pids), "paused before, still building:",
        any(name == CACHE for _, _, _, name in ps()), "at", clock())
    hogs("after the library cache")


# Services of a simulator that no test of ours needs. A new one starts them all at once, and on a small Mac
# that takes every core for twenty minutes. Named by program; the simulator's own list gives the job names.
SPARE = set("""chronod geod homed homeeventsd financed rapportd fitcored fitnesscoachingd healthd healthrecordsd healthappd
callservicesd siriinferenced siriknowledged assistantd assistant_service appleaccountd mobileassetd suggestd textunderstandingd
intelligenceplatformd intelligencecontextd intelligenceflowd intelligencetasksd generativeexperiencesd modelmanagerd modelcatalogd
swcd remindd dataaccessd itunescloudd itunesstored appstored amsengagementd amsaccountsd cloudd bird cloudpaird cloudphotod
photoanalysisd mediaanalysisd searchpartyd findmydeviced findmylocateagent fmfd fmflocatord familycircled ScreenTimeAgent
UsageTrackingAgent translationd navd destinationd routined weatherd newsd tipsd sportsd sleepd nanoregistryd nanotimekitcompaniond
companionappd videosubscriptionsd watchlistd askpermissiond ckdiscretionaryd identityservicesd imagent IMDPersistenceAgent maild
peopled contactsdonationagent voicememod bookassetd bookdatastored gamed mapssyncd mapspushd geoanalyticsd transparencyd momentsd
parsecd parsec-fbf triald duetexpertd proactiveeventtrackerd biomesyncd knowledgeconstructiond spotlightknowledged passd nfcd seld
businessservicesd commerced followupd promotedcontentd adprivacyd attributionkitd softwareupdateservicesd feedbackd symptomsd
tailspind spindump signpost_reporter PerfPowerServices linkedcontentd replayd sociallayerd statuskitagent avatarsd
com.apple.MobileAsset.DownloadService.Builtin""".split())


def spare_jobs():
    """The job names behind SPARE, read from the services this simulator's system starts."""
    info = json.loads(subprocess.run(["xcrun", "simctl", "list", "--json"], capture_output=True, text=True).stdout)
    mine = next((k for k, v in info["devices"].items() if any(d["udid"] == SIM for d in v)), None)
    root = next((r.get("runtimeRoot") for r in info["runtimes"] if r["identifier"] == mine), None) or ""
    found, all_jobs = {}, 0
    for folder in ("LaunchDaemons", "LaunchAgents", "NanoLaunchDaemons"):
        for path in glob.glob(os.path.join(root, "System", "Library", folder, "*.plist")):
            try:
                with open(path, "rb") as f:
                    d = plistlib.load(f)
            except Exception:
                continue
            all_jobs += 1
            name = os.path.basename(d.get("Program") or (d.get("ProgramArguments") or [""])[0])
            if name in SPARE and d.get("Label"):
                found[d["Label"]] = name
    say("SERVICES", all_jobs, "in this simulator,", len(found), "not needed; not found there:", " ".join(sorted(SPARE - set(found.values())))[:400] or "none")
    return sorted(found)


def settle(most):
    """Waits until the new simulator has quietened down, at most `most` seconds."""
    t = time.time()
    while time.time() - t < most:
        time.sleep(8)
        if sum(c for c, _, _, _ in ps()) < 90:
            break
    hogs("%.0fs after the simulator's start" % (time.time() - t))


def boot_slim():
    help_text = subprocess.run(["xcrun", "simctl", "help", "boot"], capture_output=True, text=True)
    known = "disabledJob" in help_text.stdout + help_text.stderr
    say("SIMULATOR help:", " ".join((help_text.stdout + help_text.stderr).split())[:500])
    jobs = (spare_jobs() or ["com.apple." + n for n in sorted(SPARE) if not n.startswith("com.")]) if known else []
    say("SIMULATOR help names disabledJob:", known, "| leaves out", len(jobs), "services")
    a = run(["xcrun", "simctl", "boot", SIM] + ["--disabledJob=" + j for j in jobs], os.path.join(OUT, "boot.log"), 240)
    if a != 0:
        say("SIMULATOR slim start failed:", open(os.path.join(OUT, "boot.log"), errors="replace").read()[-300:].replace("\n", " "))
        a = run(["xcrun", "simctl", "boot", SIM], os.path.join(OUT, "boot.log"), 240)
    return a


def boot_early():
    """Starts the simulator at once, beside the packages and the build, so its first work is done when the tests start."""
    t = time.time()
    a = run(["xcrun", "simctl", "boot", SIM], os.path.join(OUT, "boot.log"), 600)
    b = run(["xcrun", "simctl", "bootstatus", SIM, "-b"], os.path.join(OUT, "bootstatus.log"), 900)
    say("SIMULATOR early start exit", a, "status exit", b, "took %.1fm" % ((time.time() - t) / 60), "at", clock())


def wait_boot():
    """Has the simulator ready the first time a test needs it."""
    if getattr(wait_boot, "done", False):
        return
    wait_boot.done = True
    if CFG.get("boot_first"):
        boot_early.thread.join(900)
        hogs("before the first test")
        return
    t = time.time()
    a = boot_slim() if CFG.get("slim") else run(["xcrun", "simctl", "boot", SIM], os.path.join(OUT, "boot.log"), 240)
    b = run(["xcrun", "simctl", "bootstatus", SIM, "-b"], os.path.join(OUT, "bootstatus.log"), 420)
    say("SIMULATOR boot exit", a, "status exit", b, "took %.1fm" % ((time.time() - t) / 60), "at", clock())
    if CFG.get("slim"):
        settle(100)
    else:
        calm()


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
    made = sorted(glob.glob(os.path.join(DERIVED, "Build", "Products", "*.xctestrun")), key=os.path.getmtime)
    how = MAC if scheme == "mac" else COMMON
    if made and scheme != "mac" and not CFG.get("boot_first") and not test_once.by_project:
        # straight from the built tests: no project to open and no packages to look up
        how = ["-xctestrun", made[-1], "-destination", "platform=iOS Simulator,id=" + SIM, "-derivedDataPath", DERIVED]
    rc = run(
        ["xcodebuild", "test-without-building"] + how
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
    if rc == "TIMEOUT":
        hogs("when time ran out")
    gone = [c for c in classes if c.split("/")[0] not in res]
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
    if label.endswith("-first"):
        for c in sorted(res):
            say("EACH", label, c, " ".join("%s=%s" % (t, "ok" if x == "passed" else x) for t, x in sorted(res[c].items())))
    for l in crash:
        say("NOTE", label, l)
    if not res:
        for l in open(log, errors="replace").read().splitlines()[-30:]:
            say("TAIL", label, l[:300])
    return res, msg


test_once.by_project = False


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
    seen, built = {}, {}
    for step in CFG.get("extra") or []:
        if left() < step.get("need_minutes", 12) * 60:
            say("SKIPPED, no time left:", step["name"], clock())
            continue
        if step.get("unless_built") and built.get(step["unless_built"]) == 0:
            continue
        sync(step["sha"], step["name"])
        mac = step.get("mac")
        rc = built[step["key"]] = build_step(step["key"], MAC if mac else None)
        for one in step.get("sets") or []:
            # small sets, each in its own start and printed at once: a set that hangs costs only its own minutes
            if rc != 0:
                break
            if left() < 100:
                say("SET LEFT OUT, no time:", step["key"], one["name"], clock())
                continue
            os.makedirs(SHOTS, exist_ok=True)
            label = "extra-%s-%s%s" % (step["key"], one["name"], "-first" if one.get("each") else "")
            r, _ = test(label, one["classes"], min(one.get("minutes", 6) * 60, left() - 45), env=one.get("env"))
            if not r and not run_steps.retried and left() > 300 and not CFG.get("slim") and not CFG.get("boot_first"):
                run_steps.retried = True
                finish_cache(min(420, left() - 240))
                r, _ = test(label.replace("-first", "") + "-again-first", one["classes"], min(one.get("minutes", 6) * 60, left() - 45), env=one.get("env"))
            if not r and CFG.get("slim") and not test_once.by_project:
                test_once.by_project = True
                say("no test started from the built file, so the next sets start through the project")
            seen.setdefault(step["key"], {}).update(r)
            for x in sorted(failing(r)):
                say("STEP FAILURE", step["key"], "%s.%s" % x)
            if os.listdir(SHOTS):
                pictures(one.get("shots") or step.get("shots") or "after")
        if rc == 0 and step.get("first") and left() > 150:
            os.makedirs(SHOTS, exist_ok=True)
            r, _ = test("extra-%s-first" % step["key"], step["first"], min(step.get("first_minutes", 7) * 60, left() - 60), env=step.get("env"))
            seen.setdefault(step["key"], {}).update(r)
            for x in sorted(failing(r)):
                say("STEP FAILURE", step["key"], "%s.%s" % x)
            pictures(step.get("shots") or "after")
        sets = step.get("pics") or []
        sets = sets if sets and isinstance(sets[0], list) else [sets]
        for n, one in enumerate(sets):
            # each set in its own start, so one that hangs does not take the others with it
            if rc != 0 or not one or left() < 240:
                continue
            os.makedirs(SHOTS, exist_ok=True)
            test("extra-%s-%d-pictures" % (step["key"], n + 1), one, min(step.get("pics_minutes", 6) * 60, left() - 120), env=PACIFIC)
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
            most = (step.get("group_minutes") or [])[n:n + 1]
            room = left() - 45 - step.get("leave_minutes", 0) * 60
            r, _ = test(label, group, min(room, most[0] * 60) if most else room, scheme="mac" if mac else None)
            seen.setdefault(step["key"], {}).update(r)
            for x in sorted(failing(r)):
                say("STEP FAILURE", step["key"], "%s.%s" % x)
    say("done", clock())
    return 1 if new or dropped else 0




run_steps.retried = False


def main():
    threading.Thread(target=watchdog, daemon=True).start()
    shutil.rmtree("/tmp/sweep1223", ignore_errors=True)
    say("start", clock(), "head", HEAD[:10], "master", CFG["master"], "branches", " ".join("#" + p for p in CFG["pulls"]))
    if CFG.get("boot_first"):
        boot_early.thread = threading.Thread(target=boot_early, daemon=True)
        boot_early.thread.start()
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
stamp "installed: $(ls -d /Applications/Xcode*.app | tr '\n' ' ')"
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
python3 "$OUT/sweep_run.py"
SWEEP_EXIT=$?
# Leave a quiet machine to the steps that follow, or the log is lost.
echo "SWEEP BUSY before the end | $(ps -Aceo %cpu,%mem,comm -r | sed -n 2,9p | tr -s ' ' | tr '\n' ';') | swap $(sysctl -n vm.swapusage)"
for name in xcodebuild swift-frontend launchd_sim update_dyld_sim_shared_cache; do sudo -n pkill -9 "$name"; done
sudo -n pkill -9 -f CoreSimulator
sleep 3
echo "SWEEP BUSY after the clean-up | $(ps -Aceo %cpu,%mem,comm -r | sed -n 2,9p | tr -s ' ' | tr '\n' ';')"
echo "SWEEP ended at $(( $(date +%s) - SWEEP_T0 ))s"
exit "$SWEEP_EXIT"
