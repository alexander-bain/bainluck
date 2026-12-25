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
{
 "master": "5d3e44f398be2c8aef1b88320a8c8d2a1a03420a",
 "heads": {
  "16479": "32d96189917a458748b88800bb29db8b377bbda7",
  "16500": "4fa84100eb504451ffff6494f7cc2992d7ab62c9",
  "16677": "d0cf4d62ef38c266f6fc1f3dad76657b7e5c745f"
 },
 "script": "tools/nightly-iphone-tests.sh",
 "limit_minutes": 84,
 "not_after": 1798192800.0,
 "known_on_master": [
  "AHubMoreOnGameOpensTheGameAndComesBack10146Tests.testMoreOnThisGameOpensTheGameAndBackReturnsToIt",
  "APinTapShowsWhatHappened9495Tests.testUnderTheLimitEachTapSaysPinnedThenRemoved",
  "APregameForecastFinalReadsTheLadders9496Tests.testThereIsNoPregameScoreDifferentialChart",
  "AReaderCanOpenAGolfTournamentAndComeBack1471Tests.testOpeningAGolfTournamentShowsTheFieldAndBackReturns",
  "AReaderCanReachTheLeagueMarketSections888Tests.testTheMarketSectionsBelowTheLadderAreReachedAndDrawn",
  "AReaderCanScrollPastTheChartTests.testASwipeStartingOnTheChartScrollsThePage",
  "AfterPropsReadableAtLargestText10528Tests.testHomeRunsStayWholeThroughDetailAndClose",
  "DailyGame12619Tests.testDailyGameSwitchFollowsBuildSettingAndIsolatesLegacyQuizViews",
  "DailyGameCardRating15018Tests.testCardRatingBarRendersUnmarkedAndLockedStatesAt390ptDefaultAndAX5",
  "DailyGameIPadMacSidebar14822A2Tests.testMacSidebarWindowShowsPlayAndBrowseTogether",
  "FirstRunChecklist364ATests.testMajorLeaguesLeadRow1AndRow2AheadOfWoffordCollegeGame",
  "FirstTapPinAndFollowNote13774Tests.testFollowButtonProductionFirstTapShowsAboveTabBarDefaultAndAX5WithoutCoveringContent",
  "FirstTapPinAndFollowNote13774Tests.testPinButtonFirstTapRendersCleanlyAtAX5WithoutCoveringCardOrOverflow",
  "FirstTapPinAndFollowNote13774Tests.testPinButtonFirstTapShowsNoteAboveTabBarWithoutCoveringCardOrShiftingLayout",
  "GameCardAX5Layout466ATests.testCaptureFourSurfacesAtAX5TodayOrAfter",
  "GroupingMachinery12288Tests.testLiveFourGroupingsCardsPagesDiversityCountsAnd390PxRenders",
  "LeagueGridHoldStill14341Tests.testSlowLeagueMarketsWaitsForAtomicFirstFrameHoldStillDefault",
  "MacMainWindow10878Tests.testEveryDeepLinkLandsOnAPlaceTheSidebarHighlights",
  "MacMainWindow10878Tests.testThisIOSHostIsNotTreatedAsAMac",
  "MarketRefreshHoldStill14341Tests.testLoadingStateExposesLoadingLabelAtAX5Walk14341",
  "MyStuffPinnedStability14337Tests.testTeamFeedViewHoldsAboutRowStationaryWhenTeamFuturesArrivesLate14341",
  "MyStuffTeamFuturesFailure13552Tests.testFailedTeamFuturesRendersPlainErrorAndTryAgainAt390LightAndDark",
  "PeriodLabelAndChartRegex14993Tests.testPerformanceOfTenThousandNormalizeCalls",
  "PeriodLabelAndChartRegex14993Tests.testTwentyHistoriesOfTwoThousandDistinctClockPeriodsNeverEvictCache",
  "PlayDoorReminder15236Tests.testDailyGameTabHostStartsEditionLoadBeforeNotificationAuthStatusResolves",
  "ProjectedFinalScoreOrder14113Tests.testProjectedFinalSitsDirectlyUnderWinProbabilityAndOmitsRedundantSegmentStrip",
  "ProjectedPointsParity10549Tests.testThePageAsksOnceAndGatesBothCardsAndTheAbsenceNoteOnIt",
  "SearchFamiliesAndSets14657Tests.testSearchRendersFamilyCardsAndDetailWithStandardMarketRows",
  "SubsecondHeldDelivery10090Tests.testHostedPageDrainsThePhonesNineFrameBurstToTheLatestHeadlineAndChart",
  "SubsecondHeldDelivery10090Tests.testHostedPageDrawsTheBurstsChangedLastFrameInTheHeroAndAtTheChartEnd",
  "TeamDivisionRaceWebParity9368Tests.testTheGridSlugTableMatchesWebEntryForEntry",
  "ThePageRemembersItsChartWindowOpening10090Tests.testUnrelatedPageUpdatesReadTheOpeningWithoutRebuildingIt",
  "VoiceOverWeekScreensSweep13662Tests.testUsageStatsPromptChecklistAndPreferencesVoiceOver",
  "WalkRoundTwoStress14341Tests.testRoundTwoStressWalkReportsTable14341"
 ],
 "pictures": [
  "rodeo-guess-default-390.png"
 ],
 "steps": [
  {
   "key": "alone16479",
   "sha": "32d96189917a458748b88800bb29db8b377bbda7",
   "name": "#16479 at 32d9618991, current master inside",
   "need_minutes": 8,
   "reserve": 44,
   "expect": {
    "MyStuffLandingStability14107Tests": 1,
    "SavedGameWidgetAndWristTileSat5Tests": 1,
    "EmptyStates14708Tests": 1,
    "AccountDeletionRotatesSessionIdentity678Tests": 1,
    "GameActivity250ATests": 1,
    "DailyGameTabAndBadge624A625ATests": 1,
    "MyStuffPinnedStability14337Tests": 1,
    "ContextualTips10876Tests": 1,
    "CategoryFollowAndSingleBubble14244Tests": 1,
    "MyStuffIPadRowWidth13770Tests": 1,
    "SavedWidgetArt12466Tests": 1,
    "WidgetAndLiveActivity13392Tests": 1,
    "Rodeo14973Tests": 1,
    "TwoOutcomeBothPercents15205Tests": 1,
    "LiveActivityWholePercents395Tests": 1,
    "WidgetDiscoverLifecycleTests": 1,
    "AFuturesStartPrintsItsDeclaredDay10246Tests": 1,
    "AppClip12307Tests": 1,
    "SearchRowIsDatedAndExplained6444Tests": 1,
    "SearchTeamRowSportLabelTests": 1,
    "SpotlightIndex10874Tests": 1,
    "RodeoShowdownCardRating15363Tests": 1,
    "WidgetFeedDecodeTests": 1,
    "SearchFamiliesAndSets14657Tests": 1,
    "FollowAndMyStuff295ATests": 1,
    "SearchCollectionConsumerTests": 1,
    "MyStuffTeamFuturesFailure13552Tests": 1,
    "MyStuffLiveUpdates14363Tests": 1,
    "ACalendarDeadlineKeepsItsDeclaredDay4081Tests": 1,
    "MarketRefreshHoldStill14341Tests": 1,
    "ShowdownCardsRule743A15315Tests": 1,
    "SearchDateLadderAnswer9963Tests": 1,
    "RodeoPureLuck15557Tests": 1,
    "ShowdownLinkRound15350Tests": 1,
    "ExternalSurfaceProbabilityRuleTests": 1,
    "AFuturesStartOnOrAfterItsResolveIsNotAStart9107Tests": 1,
    "JourneyCapsuleResolvesTeamColourThroughTheFloor7036Tests": 1,
    "ThreeReaderFaults14772Job8Tests": 1,
    "SearchAnswerGradedLeaderReadsAsResult8640Tests": 1,
    "ACountdownChipKeepsAgeing7019Tests": 1,
    "FuturesZeroPercentLabel5899Tests": 1,
    "FuturesWonRungConsistency15189Tests": 1,
    "ChecklistFirstWeekEvents13261Tests": 1,
    "AReaderCanScrollPastTheChart6705Tests": 1,
    "MyStuffVsSportsCardParity15829Tests": 1,
    "WatchSmartStackPill13659Tests": 1,
    "FirstRunSetShowsOnMyStuff14488Tests": 1,
    "GuestDailyReminderOff15394Tests": 1,
    "VoiceOverExternalSurfaces13662Tests": 1,
    "PlayDoor14973Tests": 1,
    "TextSitesResolveTeamColourThroughTheFloor7036Tests": 1,
    "SavedItemWidgetLockScreen10875Tests": 1,
    "RodeoSpreadDealCall384Tests": 1,
    "VoiceOverOneStop13724Tests": 1,
    "MacMainWindow10878Tests": 1,
    "ContrastCaption14705Tests": 1,
    "NumericalMarketScaleOrder228Tests": 1,
    "AHeroMoveAgreesWithTheTable6931Tests": 1,
    "PureLuckFace716ATests": 1,
    "GameActivitySnapshotTests": 1,
    "SavedItemWidget10875Tests": 1,
    "RodeoAndShowdownRules14919Tests": 1,
    "Ruling221DarkTeamContrastTests": 1,
    "TeamSeasonFuturesSourceMarks12957Tests": 1,
    "BookmarkPinEverywhereTests": 1,
    "FuturesAgeAndCanonicalHistory12633Tests": 1,
    "DiscoverFuturesHeroArtTests": 1,
    "SearchDeclaresDegraded1740Tests": 1,
    "BadgeLettersResolveTeamColourThroughTheFloor7036Tests": 1,
    "OneGameCardTeamAndSearch183ATests": 1,
    "OpenCardContextCall311Tests": 1,
    "ReduceMotionGuard12527Tests": 1,
    "MyStuffLogoTruth14350Tests": 1,
    "PendingSearchQuerySurvivalTests": 1,
    "MyStuffPullDownLayout13661Tests": 1,
    "ListCardMasonryTests": 1,
    "PendingRouteReachabilityTests": 1,
    "SportCategoryLabelSingleSourceTests": 1,
    "SearchNumberShortcuts15578Tests": 1,
    "MyStuffPinsTruth14460Tests": 1,
    "RelatedNextTeamBoard15292Tests": 1,
    "AppIcon12314Tests": 1,
    "ShowdownSharePlay15250Tests": 1,
    "TypeaheadRowHitAreaTests": 1,
    "DailyGameFirstRun14966Tests": 1,
    "PriceAgeIsThePriceClock6018Tests": 1,
    "Contrast12317Tests": 1,
    "SearchNoRecentProbability15378Tests": 1,
    "MacSearchResultActions10878Tests": 1,
    "Search840DTests": 1,
    "LoneProbabilityNamesItsSideTests": 1,
    "EveryLinkLandsTests": 1,
    "AboutApprovedCopy12672Tests": 1,
    "NoFirstScreenPicker192ATests": 1,
    "SearchCollectionViewModelTests": 1,
    "MyStuff320AX5Cutoff13733Tests": 1,
    "SavedItemControl12305Tests": 1,
    "MarketDetailsGradedRowsSayWonOrLost10964Tests": 1,
    "StartIsTbdPrintsNoClock8841Tests": 1,
    "FuturesDetailSumsTo100_8097Tests": 1,
    "MyStuffLeagueError14655Tests": 1,
    "PureLuckFacesHoldStillSweepCall406Tests": 1,
    "ASettledCoinFlipSaysResultUnknown698Tests": 1,
    "APinManagement9875Tests": 1,
    "TeamLabelSingleSourceAcrossTargetsTests": 1,
    "MacReadingPlace10878Tests": 1,
    "OneTypeTableEverywhere199Tests": 1,
    "WidgetsWatchCalibration214A1Tests": 1,
    "APinnedItemShowsInMyStuffOutsideTheTeamFeed10011Tests": 1,
    "GameActivityServedResult10864Tests": 1,
    "ShowdownPureLuckHiddenAndRuleLine15393Tests": 1,
    "FuturesAtlasPresentation11666Tests": 1,
    "TheHeroBackdropIsAFloorNotAHeight7074Tests": 1,
    "AccountDeletionIsReachableAndHonest678Tests": 1,
    "HeadlineStyleTable199Tests": 1,
    "ReviewPromptPolicy12304Tests": 1,
    "ShowdownCall284Seeded15478Tests": 1,
    "LaunchRigContractTests": 1,
    "Showdown14973Tests": 1,
    "FuturesUnpricedInPlayLeads15378Tests": 1,
    "MessagesShowdown15351Tests": 1,
    "FuturesOpeningOnTheOtherSideIsNotPrinted8313Tests": 1,
    "SearchAndHubSourceMarks12865Tests": 1,
    "Vocabulary644ATests": 1,
    "LargeTextNoCutoffs14200Tests": 1,
    "SearchRelatedGameListing10298Tests": 1,
    "MacKeyboardSelection10878Tests": 1,
    "IPadTwoColumnLeagueAndMyStuff108Tests": 1,
    "PredictionsExperienceIsGatedEverywhere6501Tests": 1
   },
   "sets": [
    {
     "name": "own",
     "classes": [
      "FuturesAtlasPresentation11666Tests",
      "MyStuffPinnedStability14337Tests",
      "Rodeo14973Tests",
      "RodeoAndShowdownRules14919Tests",
      "RodeoPureLuck15557Tests",
      "Search840DTests",
      "Showdown14973Tests",
      "WidgetFeedDecodeTests"
     ],
     "minutes": 9,
     "allow": 300
    },
    {
     "name": "near",
     "classes": [
      "AppIcon12314Tests",
      "DiscoverFuturesHeroArtTests",
      "PendingRouteReachabilityTests",
      "RelatedNextTeamBoard15292Tests",
      "WidgetsWatchCalibration214A1Tests",
      "ACalendarDeadlineKeepsItsDeclaredDay4081Tests",
      "AFuturesStartOnOrAfterItsResolveIsNotAStart9107Tests",
      "AFuturesStartPrintsItsDeclaredDay10246Tests",
      "AHeroMoveAgreesWithTheTable6931Tests",
      "APinManagement9875Tests",
      "APinnedItemShowsInMyStuffOutsideTheTeamFeed10011Tests",
      "ASettledCoinFlipSaysResultUnknown698Tests",
      "AccountDeletionIsReachableAndHonest678Tests",
      "AccountDeletionRotatesSessionIdentity678Tests",
      "AppClip12307Tests",
      "BadgeLettersResolveTeamColourThroughTheFloor7036Tests",
      "CategoryFollowAndSingleBubble14244Tests",
      "ContextualTips10876Tests",
      "Contrast12317Tests",
      "ContrastCaption14705Tests",
      "DailyGameFirstRun14966Tests",
      "DailyGameTabAndBadge624A625ATests",
      "EmptyStates14708Tests",
      "ExternalSurfaceProbabilityRuleTests",
      "FirstRunSetShowsOnMyStuff14488Tests",
      "FuturesAgeAndCanonicalHistory12633Tests",
      "FuturesDetailSumsTo100_8097Tests",
      "FuturesOpeningOnTheOtherSideIsNotPrinted8313Tests",
      "FuturesZeroPercentLabel5899Tests",
      "GameActivity250ATests",
      "GameActivityServedResult10864Tests",
      "GameActivitySnapshotTests",
      "HeadlineStyleTable199Tests",
      "JourneyCapsuleResolvesTeamColourThroughTheFloor7036Tests",
      "LaunchRigContractTests",
      "PendingSearchQuerySurvivalTests",
      "ListCardMasonryTests",
      "LiveActivityWholePercents395Tests",
      "LoneProbabilityNamesItsSideTests",
      "MacKeyboardSelection10878Tests",
      "MacMainWindow10878Tests",
      "MacSearchResultActions10878Tests",
      "MarketDetailsGradedRowsSayWonOrLost10964Tests",
      "MyStuffIPadRowWidth13770Tests",
      "MyStuffLandingStability14107Tests",
      "MyStuffLeagueError14655Tests",
      "MyStuffLogoTruth14350Tests",
      "NoFirstScreenPicker192ATests",
      "NumericalMarketScaleOrder228Tests",
      "PlayDoor14973Tests",
      "PredictionsExperienceIsGatedEverywhere6501Tests",
      "PriceAgeIsThePriceClock6018Tests",
      "PureLuckFace716ATests",
      "PureLuckFacesHoldStillSweepCall406Tests",
      "ReviewPromptPolicy12304Tests",
      "RodeoSpreadDealCall384Tests",
      "Ruling221DarkTeamContrastTests",
      "SavedGameWidgetAndWristTileSat5Tests",
      "SavedItemControl12305Tests",
      "SavedItemWidget10875Tests",
      "SavedWidgetArt12466Tests",
      "SearchAndHubSourceMarks12865Tests",
      "SearchAnswerGradedLeaderReadsAsResult8640Tests",
      "SearchCollectionConsumerTests",
      "SearchCollectionViewModelTests",
      "SearchDateLadderAnswer9963Tests",
      "SearchDeclaresDegraded1740Tests",
      "SearchNoRecentProbability15378Tests",
      "SearchRelatedGameListing10298Tests",
      "SearchRowIsDatedAndExplained6444Tests",
      "SpotlightIndex10874Tests",
      "StartIsTbdPrintsNoClock8841Tests",
      "TeamSeasonFuturesSourceMarks12957Tests",
      "TextSitesResolveTeamColourThroughTheFloor7036Tests",
      "TheHeroBackdropIsAFloorNotAHeight7074Tests",
      "TwoOutcomeBothPercents15205Tests",
      "TypeaheadRowHitAreaTests",
      "Vocabulary644ATests",
      "VoiceOverExternalSurfaces13662Tests",
      "VoiceOverOneStop13724Tests",
      "WatchSmartStackPill13659Tests",
      "WidgetAndLiveActivity13392Tests",
      "WidgetDiscoverLifecycleTests",
      "ACountdownChipKeepsAgeing7019Tests",
      "AReaderCanScrollPastTheChart6705Tests",
      "BookmarkPinEverywhereTests",
      "ChecklistFirstWeekEvents13261Tests",
      "EveryLinkLandsTests",
      "IPadTwoColumnLeagueAndMyStuff108Tests",
      "OneGameCardTeamAndSearch183ATests",
      "OneTypeTableEverywhere199Tests",
      "SearchTeamRowSportLabelTests",
      "ThreeReaderFaults14772Job8Tests",
      "AboutApprovedCopy12672Tests",
      "FuturesUnpricedInPlayLeads15378Tests",
      "FuturesWonRungConsistency15189Tests",
      "GuestDailyReminderOff15394Tests",
      "LargeTextNoCutoffs14200Tests",
      "MarketRefreshHoldStill14341Tests",
      "ReduceMotionGuard12527Tests",
      "TeamLabelSingleSourceAcrossTargetsTests",
      "MacReadingPlace10878Tests",
      "MyStuffPullDownLayout13661Tests",
      "ShowdownPureLuckHiddenAndRuleLine15393Tests",
      "MyStuffVsSportsCardParity15829Tests",
      "OpenCardContextCall311Tests",
      "SportCategoryLabelSingleSourceTests",
      "RodeoShowdownCardRating15363Tests",
      "SavedItemWidgetLockScreen10875Tests",
      "MessagesShowdown15351Tests",
      "MyStuff320AX5Cutoff13733Tests",
      "MyStuffLiveUpdates14363Tests",
      "SearchNumberShortcuts15578Tests",
      "MyStuffPinsTruth14460Tests",
      "SearchFamiliesAndSets14657Tests",
      "ShowdownCall284Seeded15478Tests",
      "ShowdownLinkRound15350Tests",
      "ShowdownSharePlay15250Tests",
      "FollowAndMyStuff295ATests",
      "ShowdownCardsRule743A15315Tests",
      "MyStuffTeamFuturesFailure13552Tests"
     ],
     "minutes": 13,
     "allow": 300
    }
   ]
  },
  {
   "key": "alone16500",
   "sha": "4fa84100eb504451ffff6494f7cc2992d7ab62c9",
   "name": "#16500 at 4fa84100eb, current master inside",
   "need_minutes": 8,
   "reserve": 13,
   "expect": {
    "NoOpeningAsCurrentChance12824Tests": 1,
    "DiscoverSportsNegativesExact9648Tests": 1,
    "PreferencesHoldStill14341Tests": 1,
    "DiscoverFeedSWRTests": 1,
    "ShareInstrumentationTests": 1,
    "AccountDeletionRotatesSessionIdentity678Tests": 1,
    "FeedViewModelSportsLoadTests": 1,
    "CandidateGroupedCardsSat3Tests": 1,
    "SiriTip12315Tests": 1,
    "MorningDigestPreferenceTests": 1,
    "SavedItemWidgetParity10875Tests": 1,
    "ContextualTips10876Tests": 1,
    "MemoizedPresentationTests": 1,
    "NativeAccountIsolationTests": 1,
    "WidgetDiscoverLifecycleTests": 1,
    "AFuturesStartPrintsItsDeclaredDay10246Tests": 1,
    "LabelerDailyReminder14562Tests": 1,
    "DiscoverAndPreferencesCutoffs13832Tests": 1,
    "FirstRunBoostCapAndExpiry405ATests": 1,
    "SpotlightIndex10874Tests": 1,
    "DiscoverViewModelPaginationTests": 1,
    "GradingInboxBackKeepsWhatWasSaved16314Tests": 1,
    "DiscoverPrincipalGateTests": 1,
    "InterestLevels14346Tests": 1,
    "ACalendarDeadlineKeepsItsDeclaredDay4081Tests": 1,
    "DiscoverSpacingTests": 1,
    "DailyLabeling14562Tests": 1,
    "DiscoverStableDeck14228Tests": 1,
    "MarketRefreshHoldStill14341Tests": 1,
    "NativeLifecycleTerminalTests": 1,
    "GuestSwipeNoSheetCall7114193Tests": 1,
    "AFuturesStartOnOrAfterItsResolveIsNotAStart9107Tests": 1,
    "DiscoverCardDynamicTypeTests": 1,
    "DiscoverShortPageRefill6444Tests": 1,
    "ThreeReaderFaults14772Job8Tests": 1,
    "Call314SettledMarketTests": 1,
    "FuturesZeroPercentLabel5899Tests": 1,
    "FuturesWonRungConsistency15189Tests": 1,
    "DiscoverContinuationSectionsTests": 1,
    "AReaderCanScrollPastTheChart6705Tests": 1,
    "ChecklistFirstWeekEvents13261Tests": 1,
    "ChecklistPreferencesExit14351Tests": 1,
    "PreferencesUniqueTeamCount15323Tests": 1,
    "DiscoverEditionSkew108Tests": 1,
    "GuestDailyReminderOff15394Tests": 1,
    "InlineGuessSlotsAreGated7075Tests": 1,
    "DiscoverFeedReconcileTests": 1,
    "InterestsWording530A14221Tests": 1,
    "SportsFinishedAgeOut6440Tests": 1,
    "DiscoverViewModelRebindTests": 1,
    "DiscoverViewModelDeadlineTests": 1,
    "TextSitesResolveTeamColourThroughTheFloor7036Tests": 1,
    "SiriWeekendChance11664Tests": 1,
    "RateLimitAskLess14911Tests": 1,
    "MacMainWindow10878Tests": 1,
    "FooterRefreshSaysWhatItIsDoing1472Tests": 1,
    "NumericalMarketScaleOrder228Tests": 1,
    "AHeroMoveAgreesWithTheTable6931Tests": 1,
    "PriceAgeMarkTests": 1,
    "ARefreshDoesNotUndoASwipe5951Tests": 1,
    "PreferencesEditFollow14217Tests": 1,
    "DiscoverFeedAvailabilityTests": 1,
    "BookmarkPinEverywhereTests": 1,
    "FuturesAgeAndCanonicalHistory12633Tests": 1,
    "DiscoverInitialLoadLifetime10094Tests": 1,
    "DiscoverFuturesHeroArtTests": 1,
    "DiscoverScoreRefresh10582Tests": 1,
    "CutoffsAndSetNoun13386Tests": 1,
    "BadgeLettersResolveTeamColourThroughTheFloor7036Tests": 1,
    "AnOpeningHeroIsNamedAnOpeningLine9470Tests": 1,
    "WelcomeOnboardingPublishesNoStatistic7580Tests": 1,
    "NativeDiscoverStaleFilterTests": 1,
    "DiscoverCardPreview10090Tests": 1,
    "PreferencesUnifiedTeamsCall277_15323Tests": 1,
    "DiscoverGroupedCardsSwipeAndActionBar14193Tests": 1,
    "DiscoverRightSwipeAndLikeHeart420DTests": 1,
    "DiscoverCollectionFeed9653Tests": 1,
    "PreferencesSignedOutInterestsCall130Tests": 1,
    "RelatedNextTeamBoard15292Tests": 1,
    "DiscoverCooldownMonoculture5951Tests": 1,
    "DiscoverClientFilterFloorTests": 1,
    "DiscoverViewModelLoadTests": 1,
    "DiscoverGroupedLooks12642Tests": 1,
    "PriceAgeIsThePriceClock6018Tests": 1,
    "GetProbabilityBothTeams10873Tests": 1,
    "AFixedRestoredDeckHoldsTheFirstResponse10399Tests": 1,
    "AboutApprovedCopy12672Tests": 1,
    "SiriShortcutsAnswerTheDetail10873Tests": 1,
    "NoFirstScreenPicker192ATests": 1,
    "Telemetry417CAnd424ATests": 1,
    "GradingInboxBack16314Tests": 1,
    "MarketDetailsGradedRowsSayWonOrLost10964Tests": 1,
    "ChecklistAdditiveAndPreferencesWording13779Tests": 1,
    "DiscoverCategoryTests": 1,
    "FuturesDetailSumsTo100_8097Tests": 1,
    "PlayableGameLabelCard16316Tests": 1,
    "ASettledCoinFlipSaysResultUnknown698Tests": 1,
    "MacReadingPlace10878Tests": 1,
    "SetShareButton13103Tests": 1,
    "TournamentCardPresentationTests": 1,
    "DiscoverRoundupVerticalDrag14193Tests": 1,
    "SettingsInterestsShowWhatTheReaderStored6671Tests": 1,
    "DiscoverSwipeTests": 1,
    "FuturesAtlasPresentation11666Tests": 1,
    "EventAtlasRacingCards11666Tests": 1,
    "DiscoverSwipeDoesNotOpenCard13668Tests": 1,
    "TheHeroBackdropIsAFloorNotAHeight7074Tests": 1,
    "AccountDeletionIsReachableAndHonest678Tests": 1,
    "ReviewPromptPolicy12304Tests": 1,
    "AFixedDiscoverDeckServesThe9648Journey9648Tests": 1,
    "SportsFollowedTeamOpensLeague14514Tests": 1,
    "AControlledChangedRefresh7074Tests": 1,
    "RacingFieldPageAdapter10868Tests": 1,
    "AccountDeletionAppleGrant15370Tests": 1,
    "SettingsInterestTileNamesAreReadable6681Tests": 1,
    "FuturesUnpricedInPlayLeads15378Tests": 1,
    "FuturesOpeningOnTheOtherSideIsNotPrinted8313Tests": 1,
    "DailyGameMorningReminderBadge15314Tests": 1,
    "SportsCollapsibleLeagues14338Tests": 1,
    "DiscoverColdStartRecoveryTests": 1,
    "DiscoverThemeCollectionEntry9925Tests": 1,
    "FeedConceptDecodeTests": 1,
    "LargeTextNoCutoffs14200Tests": 1,
    "PredictionsExperienceIsGatedEverywhere6501Tests": 1,
    "RacingWinPodiumAdapter10868Tests": 1
   },
   "sets": [
    {
     "name": "own",
     "classes": [
      "ASettledCoinFlipSaysResultUnknown698Tests",
      "ChecklistAdditiveAndPreferencesWording13779Tests",
      "CutoffsAndSetNoun13386Tests",
      "DailyLabeling14562Tests",
      "DiscoverAndPreferencesCutoffs13832Tests",
      "GradingInboxBack16314Tests",
      "GradingInboxBackKeepsWhatWasSaved16314Tests",
      "InterestLevels14346Tests",
      "InterestsWording530A14221Tests",
      "PlayableGameLabelCard16316Tests",
      "SettingsInterestTileNamesAreReadable6681Tests",
      "SettingsInterestsShowWhatTheReaderStored6671Tests",
      "SportsCollapsibleLeagues14338Tests"
     ],
     "minutes": 15,
     "allow": 300
    },
    {
     "name": "near",
     "classes": [
      "Call314SettledMarketTests",
      "DiscoverCardPreview10090Tests",
      "DiscoverFuturesHeroArtTests",
      "DiscoverViewModelDeadlineTests",
      "EventAtlasRacingCards11666Tests",
      "PriceAgeMarkTests",
      "RelatedNextTeamBoard15292Tests",
      "ACalendarDeadlineKeepsItsDeclaredDay4081Tests",
      "AControlledChangedRefresh7074Tests",
      "AFixedDiscoverDeckServesThe9648Journey9648Tests",
      "AFixedRestoredDeckHoldsTheFirstResponse10399Tests",
      "AFuturesStartOnOrAfterItsResolveIsNotAStart9107Tests",
      "AFuturesStartPrintsItsDeclaredDay10246Tests",
      "AHeroMoveAgreesWithTheTable6931Tests",
      "ARefreshDoesNotUndoASwipe5951Tests",
      "AccountDeletionAppleGrant15370Tests",
      "AccountDeletionIsReachableAndHonest678Tests",
      "AccountDeletionRotatesSessionIdentity678Tests",
      "AnOpeningHeroIsNamedAnOpeningLine9470Tests",
      "BadgeLettersResolveTeamColourThroughTheFloor7036Tests",
      "CandidateGroupedCardsSat3Tests",
      "ContextualTips10876Tests",
      "DiscoverCardDynamicTypeTests",
      "DiscoverCategoryTests",
      "DiscoverClientFilterFloorTests",
      "DiscoverCollectionFeed9653Tests",
      "DiscoverCooldownMonoculture5951Tests",
      "DiscoverEditionSkew108Tests",
      "DiscoverFeedAvailabilityTests",
      "DiscoverFeedReconcileTests",
      "DiscoverFeedSWRTests",
      "DiscoverGroupedLooks12642Tests",
      "DiscoverInitialLoadLifetime10094Tests",
      "DiscoverSpacingTests",
      "MemoizedPresentationTests",
      "DiscoverContinuationSectionsTests",
      "DiscoverPrincipalGateTests",
      "DiscoverRightSwipeAndLikeHeart420DTests",
      "DiscoverScoreRefresh10582Tests",
      "DiscoverShortPageRefill6444Tests",
      "DiscoverSportsNegativesExact9648Tests",
      "DiscoverStableDeck14228Tests",
      "DiscoverSwipeTests",
      "DiscoverThemeCollectionEntry9925Tests",
      "DiscoverViewModelLoadTests",
      "DiscoverViewModelPaginationTests",
      "DiscoverViewModelRebindTests",
      "FeedConceptDecodeTests",
      "FeedViewModelSportsLoadTests",
      "FirstRunBoostCapAndExpiry405ATests",
      "FooterRefreshSaysWhatItIsDoing1472Tests",
      "FuturesAgeAndCanonicalHistory12633Tests",
      "FuturesAtlasPresentation11666Tests",
      "FuturesDetailSumsTo100_8097Tests",
      "FuturesOpeningOnTheOtherSideIsNotPrinted8313Tests",
      "FuturesZeroPercentLabel5899Tests",
      "GetProbabilityBothTeams10873Tests",
      "GuestSwipeNoSheetCall7114193Tests",
      "InlineGuessSlotsAreGated7075Tests",
      "LabelerDailyReminder14562Tests",
      "MacMainWindow10878Tests",
      "MarketDetailsGradedRowsSayWonOrLost10964Tests",
      "MorningDigestPreferenceTests",
      "NativeAccountIsolationTests",
      "NativeDiscoverStaleFilterTests",
      "NativeLifecycleTerminalTests",
      "NoFirstScreenPicker192ATests",
      "NoOpeningAsCurrentChance12824Tests",
      "NumericalMarketScaleOrder228Tests",
      "PredictionsExperienceIsGatedEverywhere6501Tests",
      "PriceAgeIsThePriceClock6018Tests",
      "RacingFieldPageAdapter10868Tests",
      "RacingWinPodiumAdapter10868Tests",
      "RateLimitAskLess14911Tests",
      "ReviewPromptPolicy12304Tests",
      "SavedItemWidgetParity10875Tests",
      "SetShareButton13103Tests",
      "ShareInstrumentationTests",
      "SiriTip12315Tests",
      "SiriWeekendChance11664Tests",
      "SportsFinishedAgeOut6440Tests",
      "SpotlightIndex10874Tests",
      "TextSitesResolveTeamColourThroughTheFloor7036Tests",
      "TheHeroBackdropIsAFloorNotAHeight7074Tests",
      "TournamentCardPresentationTests",
      "WelcomeOnboardingPublishesNoStatistic7580Tests",
      "WidgetDiscoverLifecycleTests",
      "AReaderCanScrollPastTheChart6705Tests",
      "BookmarkPinEverywhereTests",
      "ChecklistFirstWeekEvents13261Tests",
      "DailyGameMorningReminderBadge15314Tests",
      "DiscoverColdStartRecoveryTests",
      "ThreeReaderFaults14772Job8Tests",
      "AboutApprovedCopy12672Tests",
      "DiscoverRoundupVerticalDrag14193Tests",
      "FuturesUnpricedInPlayLeads15378Tests",
      "FuturesWonRungConsistency15189Tests",
      "GuestDailyReminderOff15394Tests",
      "PreferencesUniqueTeamCount15323Tests",
      "SiriShortcutsAnswerTheDetail10873Tests",
      "Telemetry417CAnd424ATests",
      "DiscoverGroupedCardsSwipeAndActionBar14193Tests",
      "DiscoverSwipeDoesNotOpenCard13668Tests",
      "LargeTextNoCutoffs14200Tests",
      "MarketRefreshHoldStill14341Tests",
      "PreferencesSignedOutInterestsCall130Tests",
      "MacReadingPlace10878Tests",
      "PreferencesEditFollow14217Tests",
      "PreferencesUnifiedTeamsCall277_15323Tests",
      "SportsFollowedTeamOpensLeague14514Tests",
      "ChecklistPreferencesExit14351Tests",
      "PreferencesHoldStill14341Tests"
     ],
     "minutes": 8,
     "allow": 300
    }
   ]
  },
  {
   "key": "master",
   "sha": "5d3e44f398be2c8aef1b88320a8c8d2a1a03420a",
   "name": "plain master, every test that failed",
   "need_minutes": 4,
   "reserve": 0,
   "expect": {
    "DailyGameWinnerCrownSwitch640ATests": 1,
    "LiveStatusTextTests": 1,
    "PreferencesHoldStill14341Tests": 1,
    "MyStuffLandingStability14107Tests": 1,
    "NativeLabelingDriftGateTests": 1,
    "EmptyStates14708Tests": 1,
    "FeedViewModelSportsLifecycleTests": 1,
    "GamePageRulings492to494Tests": 1,
    "OddsChartAxisTests": 1,
    "GameActivity250ATests": 1,
    "ContainerHubNavigationTests": 1,
    "LiveSourceBars8767Tests": 1,
    "PolymarketSpreadLineInMarketName8739Tests": 1,
    "SoccerFinishedPregameAway13292Tests": 1,
    "SportsTabAllGames15300Tests": 1,
    "EventAtlasStoryCardsE3_11666Tests": 1,
    "DiscoverPairedMetricCardLargerText12312Tests": 1,
    "DifferentiateWithoutColor12317Tests": 1,
    "TheFreshnessDetailsFollowTheirPage11703Tests": 1,
    "AScrolledFrameDoesNotReachPageState8651Tests": 1,
    "CategoryFollowAndSingleBubble14244Tests": 1,
    "EventAtlasLacrosseDartsSquashCards11666Tests": 1,
    "MemoizedPresentationTests": 1,
    "AMapSideNameKeepsItsLine8793Tests": 1,
    "AScoringPlayPullsTheScoreForward9056Tests": 1,
    "SubOnePercentEveryNumberedRowTests": 1,
    "PeriodLabelSpentClock11220Tests": 1,
    "FieldContenderChooserPresentation10868Tests": 1,
    "UnknownFormFallback13551Tests": 1,
    "ContainerHubTwoColumnIPad13417Tests": 1,
    "EventAtlasNhlCardsE6b_11666Tests": 1,
    "Rodeo14973Tests": 1,
    "AboutIsOneCoherentPage5914Tests": 1,
    "DailyChallengeQuestionTests": 1,
    "ShareSentenceParity656ATests": 1,
    "AStaleLivePropIsNotACurrentChance10236Tests": 1,
    "TasteArenaModeSwitchingTests": 1,
    "EventModelsLinkGateTests": 1,
    "AFinishedCardPrintsTheNumberItsLineQuotes8622Tests": 1,
    "DiscoverFirstRenderTests": 1,
    "ALiveLadderRungDoesNotSayPreGame7655Tests": 1,
    "LargestTextUncappedChecklistAndDivision13662Tests": 1,
    "OddsChartAxisFitsTheRealGameDomain1833Tests": 1,
    "LiveStreamControllerTests": 1,
    "CalendarDetail10880Tests": 1,
    "AFuturesStartPrintsItsDeclaredDay10246Tests": 1,
    "AReconcileControlPaysAWithdrawnSourceFloor10090Tests": 1,
    "TheAccuracyScreenIsCalledAccuracy8517Tests": 1,
    "SearchGroupingTests": 1,
    "DailyGameRevealCall249Tests": 1,
    "ThemeCollectionReaderTests": 1,
    "WatchPins12640Tests": 1,
    "NBAScoringPresentation9483Tests": 1,
    "AV3OpenNamesTheDomainAndItsSession10090Tests": 1,
    "GameMarketsProjectionEdgeTests": 1,
    "WidgetFeedDecodeTests": 1,
    "WidgetRelevanceRule254ATests": 1,
    "StreamDropResume10090Tests": 1,
    "ProjectedFinalPointsSeries10239Tests": 1,
    "FollowAndMyStuff295ATests": 1,
    "FeaturedTournamentSubtitleTests": 1,
    "SeriesProbabilityContract13182Tests": 1,
    "TennisEnlargedFullSizePlotFloor10796Tests": 1,
    "FieldMovementCard10868Tests": 1,
    "SportsLeagueHeadings401BTests": 1,
    "TeamTextContrastTests": 1,
    "CombatDurationPresentation10868Tests": 1,
    "WalkRoundTwoMac14341Tests": 1,
    "AFinishedGamesMarginMapPrintsNoLivePrice9336Tests": 1,
    "PlayerPropVerdictTests": 1,
    "SixCPIBlocksAreSixDistinctReleases2564Tests": 1,
    "TheEventHeadlinePrintsTenthsAndConfirmedAt10090Tests": 1,
    "CalibrationServedSourceLabels3393Tests": 1,
    "UnpinEndsLiveActivity14357Tests": 1,
    "AboutFoldPercentageMeans14343Tests": 1,
    "SettledBoardShowsNoMovement5945Tests": 1,
    "ACalendarDeadlineKeepsItsDeclaredDay4081Tests": 1,
    "DiscoverSpacingTests": 1,
    "DiscoverStableDeck14228Tests": 1,
    "ALoneFinalScoreIsDrawnNotJustNamed8997Tests": 1,
    "DiscoverStartTimeAndTeamSeat11985Tests": 1,
    "GoogleFirstSignIn13516Tests": 1,
    "GameSegmentTeamBadgeWidthTests": 1,
    "NativeLifecycleTerminalTests": 1,
    "GameCardAX5Layout466ATests": 1,
    "GridCellStateReachesTheRung7557Tests": 1,
    "BrowseCollectionsViewStartsItsFirstRead9989Tests": 1,
    "TotalPointsSpectrumTenseTests": 1,
    "APullOnDiscoverCompletesAndSaysSo7074Tests": 1,
    "TasteArenaDealKey16313Tests": 1,
    "AFinishedGamesChipsAreTheSameOnEveryOpen8509Tests": 1,
    "FinishedChanceAndMoreSport13168Tests": 1,
    "AFinishedScoringCardStatesTheFinalOnce9483Tests": 1,
    "TheInlineChartScrubShowsATooltip8651Tests": 1,
    "TeamPathDivisionRankAgreesWithTheRace10234Tests": 1,
    "WalkRoundTwoStress14341Tests": 1,
    "FirstWeekSurfaceAndWatchEvents13261Tests": 1,
    "GridRelegationPolarity7780Tests": 1,
    "ALatestOpeningFrameSurvivesAnInflightPair10090Tests": 1,
    "SportsFuturesShelf13013Tests": 1,
    "TasteArenaReduceMotionTests": 1,
    "EventAtlasFootballCards11666Tests": 1,
    "MyStuffVsSportsCardParity15829Tests": 1,
    "EventAtlasCricketCards11666Tests": 1,
    "CalibrationMathTests": 1,
    "AServedMinuteMeetsHeldFramesAtItsEnd11105Tests": 1,
    "VerifiedTitleReconciliation9387Tests": 1,
    "DailyGameLargestText14822A8Tests": 1,
    "ProjectedFinalScoreOrder14113Tests": 1,
    "FieldBeforeChanceChoices10868Tests": 1,
    "BrowseLeagueTileLabelTests": 1,
    "ProjectedFinalPointsMount10239Tests": 1,
    "HeaderAndFinalCardFit11285Tests": 1,
    "AStampParsesAsTheFormatterDid8651Tests": 1,
    "SiriWeekendChance11664Tests": 1,
    "RelatedFuturesLargerText12312Tests": 1,
    "PlayDoor14973Tests": 1,
    "CalibrationExactGapTests9000": 1,
    "DailyGameBoardParity858ATests": 1,
    "SportsShelfAndPlayoffGridLink14633Tests": 1,
    "RateLimitAskLess14911Tests": 1,
    "TheRunLineIsNotAMarginMapProjection8721Tests": 1,
    "SportsShorterRows13013Tests": 1,
    "UnifiedHeadlineContactSheetGuard199Tests": 1,
    "MacMainWindow10878Tests": 1,
    "TheServedEvidenceContractDecidesWhereTheLineBreaks7878Tests": 1,
    "ContrastCaption14705Tests": 1,
    "NumericalMarketScaleOrder228Tests": 1,
    "TextFormattingTests": 1,
    "TournamentHubRenderSmokeTests": 1,
    "AHeroMoveAgreesWithTheTable6931Tests": 1,
    "LeagueMarketsDecodeAgainstProduction888Tests": 1,
    "ServerBuiltFixturesDecodeTests": 1,
    "AnExtraInningsPaceProjectsNothing9930Tests": 1,
    "DiscoverLiveRefreshTenths13634Tests": 1,
    "GameActivitySnapshotTests": 1,
    "PublicationCheckpointChart4974Tests": 1,
    "RodeoAndShowdownRules14919Tests": 1,
    "GroupedCardsQuietFillOvernight7Tests": 1,
    "LiveSportsCardTidy11422Tests": 1,
    "PushEntitlement10543Tests": 1,
    "MarginAxisEndsTests": 1,
    "AMembershipChangeReopensTheFoldedPreview10090Tests": 1,
    "FuturesAgeAndCanonicalHistory12633Tests": 1,
    "TheEventPageEkgBeatsOnlyOnEvidence10090Tests": 1,
    "DiscoverScoreRefresh10582Tests": 1,
    "CricketProbabilityHistoryPresentation10868Tests": 1,
    "VerifiedTitleHistory10244Tests": 1,
    "MachineryProposalControls14353Tests": 1,
    "SportCategoryHoldStill14341Tests": 1,
    "MLBTotalTargetsPresentation11284Tests": 1,
    "GameMarketsDuplicateNames9585Tests": 1,
    "TennisTiebreakPointsSat6Tests": 1,
    "TeamScheduleSourceMarks12926Tests": 1,
    "GameAlertsDeviceSync13082Tests": 1,
    "OneGameCardTeamAndSearch183ATests": 1,
    "EventPublicationAdoption4974Tests": 1,
    "WatchFuturesRectangle14339Tests": 1,
    "DiscoverCardPreview10090Tests": 1,
    "PreferencesUnifiedTeamsCall277_15323Tests": 1,
    "CompactEventMarkets10830Tests": 1,
    "RedundantHeadingLabelTests": 1,
    "WatchSmallAndLockScreenMatchup13430Tests": 1,
    "GameActivityControlPresentationTests": 1,
    "TotalPointsSpectrumSettledTests": 1,
    "DailyGameCardRating15018Tests": 1,
    "MatrixPageReadingAnchor10236Tests": 1,
    "FuturesHeroLeadsWithTheMatchWinner8892Tests": 1,
    "HalfSpreadLineIsInTheOutcome9121Tests": 1,
    "SinceStartHonorsTheKickoffFlag7878Tests": 1,
    "PregameChartAndProjOvernight2Tests": 1,
    "SeasonOutlookNamesThePlayer8902Tests": 1,
    "LiveSparklineDirectionTests": 1,
    "DailyChallengeLayoutTests": 1,
    "DailyGameBoardAutoSenderCall211Tests": 1,
    "SportFilterChipsTennisTests": 1,
    "FuturesStreamingTests": 1,
    "GameContinuationTests": 1,
    "CalibrationSourceTableGeometryTests": 1,
    "TheSignalBarsRideTheCaptionRow10373Tests": 1,
    "LiveCardColumns15961Tests": 1,
    "DailyGameFirstRun14966Tests": 1,
    "ADateBoardListsItsDrawnRowsByDate10374Tests": 1,
    "TeamGameRowWebParity6444Tests": 1,
    "ChartTableSumsTo100_8109Tests": 1,
    "SearchNoRecentProbability15378Tests": 1,
    "SportsPinStability13669Tests": 1,
    "MachineryCardHeroImage13304Tests": 1,
    "VoiceOverWeekScreensSweep13662Tests": 1,
    "Now23LiveCollectionsReaderTests": 1,
    "AHubGameOpensItsQuestionsThroughTheGamePage10146Tests": 1,
    "AUFCCardOpensThatFightCard6667Tests": 1,
    "FieldOutlookBars10868Tests": 1,
    "GameActivityCrestsTests": 1,
    "DailyGameDisabledLockInContrastTests": 1,
    "RecognizableNFLPage9483Tests": 1,
    "AboutApprovedCopy12672Tests": 1,
    "SportsTabIPadWidth13869Tests": 1,
    "TeamFutureRowWebParity9091Tests": 1,
    "TeamShortNameTwoWordNickname5634Tests": 1,
    "WidgetAndAlertTelemetry13261Tests": 1,
    "NHLTeamLogoFallback12730Tests": 1,
    "OddsChartMomentsTests": 1,
    "FirstRunChecklist364ATests": 1,
    "MatrixPageReadingAnchorPlan10236Tests": 1,
    "ComplementDisplayTie9321Tests": 1,
    "IPadAndMacPassSat7Tests": 1,
    "GameActivityRegistrationHTTPTests": 1,
    "SuspendedStoppageWord9208Tests": 1,
    "MarketDetailsGradedRowsSayWonOrLost10964Tests": 1,
    "StartIsTbdPrintsNoClock8841Tests": 1,
    "DiscoverCategoryTests": 1,
    "MyStuffLeagueError14655Tests": 1,
    "AScoringRaceStaysVisible5133Tests": 1,
    "DiscoverGroupsSelectedA9642Tests": 1,
    "DailyGameWinChanceA9Tests": 1,
    "OddsChartNoReadingsTests": 1,
    "TeamShortNameSportWordClub5634Tests": 1,
    "APinManagement9875Tests": 1,
    "TeamLabelSingleSourceAcrossTargetsTests": 1,
    "DiscoverChartLoadingAndUpset13091Tests": 1,
    "AdoptedPriceDelivery8320Tests": 1,
    "AFightsTwoPercentsAgree6816Tests": 1,
    "PersonalizedDiscoverDecode1221Tests": 1,
    "ChartEdgeAwayLabel11548Tests": 1,
    "DailyGameFirstRunCalls240_241_15198Tests": 1,
    "OddsChartEmptyStateRenderSmokeTests": 1,
    "DrawPricedWinnerTests": 1,
    "APaceComparisonReadsWhole10796Tests": 1,
    "DiscoverCardsKeepWholeWordsAtAccessibilitySizes10313Tests": 1,
    "FinalGameWinnerQuoteCompactContext9484Tests": 1,
    "SearchInBainLuck10873Tests": 1,
    "DiscoverSwipeDoesNotOpenCard13668Tests": 1,
    "DarkTeamInk13764Tests": 1,
    "CalibrationSourcesTileNotMarkets8985Tests": 1,
    "MLBHeadlinesSat2DTests": 1,
    "HeadlineStyleTable199Tests": 1,
    "RaceChartTests": 1,
    "NoRuledWordsAndVoiceOverParity14701Tests": 1,
    "TheRestingReadoutPrintsWhereTheLineEnds8652Tests": 1,
    "DailyGameBoardBlock15642Tests": 1,
    "DiscoverSingleGameCard190CTests": 1,
    "FeedConfidenceTests": 1,
    "NoGamblingPropVerdictWords488Tests": 1,
    "GameSegmentsReadsTheStoredLineScore9067Tests": 1,
    "DiscoverColdStartRecoveryTests": 1,
    "DiscoverThemeCollectionEntry9925Tests": 1,
    "PlayerPropsStatLabelTests": 1,
    "CollegeSchoolNames194ATests": 1,
    "LargeTextNoCutoffs14200Tests": 1,
    "SearchAnswerGradedLeaderReadsAsResult8640Tests": 1,
    "AnonymousFunnelCounts608ATests": 1,
    "DiscoverAndSportsRetryBannerHoldStill14341Tests": 1,
    "PredictionsExperienceIsGatedEverywhere6501Tests": 1,
    "LabelEarningsTests": 1,
    "Vocabulary644ATests": 1,
    "AnUnchangedMarketsRereadRebuildsNothing8651Tests": 1,
    "DiscoverSportsNegativesExact9648Tests": 1,
    "AForecastFigureIsReadWhole9483Tests": 1,
    "EventAtlasSoccerCardsE6c_11666Tests": 1,
    "EventQuestionMatrixAdapterScope10238Tests": 1,
    "LiveChartEdgeRenderSmokeTests920": 1,
    "AppleSignInButtonRow10_14822Tests": 1,
    "CricketChaseShift10868Tests": 1,
    "LiveProjectedFinalOnCardsAndPage2920Tests": 1,
    "PeriodLabelBareDigitTests": 1,
    "AskBainLuck12417Tests": 1,
    "OpenExtremePercent14703Tests": 1,
    "EventAtlasRugbyAflCards11666Tests": 1,
    "MarketMapRailTests": 1,
    "TournamentCardRenderSmokeTests": 1,
    "SiriTeamPhrases208BTests": 1,
    "CalibrationProviderRowsTests": 1,
    "CandidateGroupedCardsSat3Tests": 1,
    "HalfInningFallbackPlacesRunsInTheirInning4961Tests": 1,
    "KitV1AccessibilityAuditTests": 1,
    "LeagueGridHoldStill14341Tests": 1,
    "NCAABHeadlinesSat2CTests": 1,
    "PublicationAxisInk4974Tests": 1,
    "SiriTip12315Tests": 1,
    "EventPropsMatrixFocusReturn10236Tests": 1,
    "TodayLabelingRowNextSet14562Tests": 1,
    "ACanceledGamesScoringCardIsNotProjected10272Tests": 1,
    "WinProbabilityLabelTakesItsOwnLine8258Tests": 1,
    "DailyGameSliderStepButtons15315Tests": 1,
    "FeedParticipantAvatarTests": 1,
    "AGameClockKeepsUpWithPushedPrices9268Tests": 1,
    "SportsDayRow14515Tests": 1,
    "WatchAX5Sweep12641Tests": 1,
    "LiveActivityWholePercents395Tests": 1,
    "OscarsPairedSurfaces12577Tests": 1,
    "ProjectTreeScanIsSymlinkSafeTests": 1,
    "ChartReadoutNamesPhaseAndTime9483Tests": 1,
    "ProjectedFinalPointsLeagues10549Tests": 1,
    "APIClientFeedEditionTransport5105Tests": 1,
    "WidgetDiscoverLifecycleTests": 1,
    "SmallNumberCardGuardTests": 1,
    "EventCardFooterEmptinessTests": 1,
    "EventAtlasTennisCardsE6d_11666Tests": 1,
    "FieldFinishComparison10868Tests": 1,
    "PlayerMilestoneProfile10868Tests": 1,
    "TheEkgReplacesTheInfoMark10090Tests": 1,
    "SearchRowIsDatedAndExplained6444Tests": 1,
    "FirstWeekTelemetry13261Tests": 1,
    "PublicationJourney4974Tests": 1,
    "EventDetailSuspendedHeroTests": 1,
    "DailyGameIPadMacSidebar14822A2Tests": 1,
    "AChartBodyReusesItsPayloadWork10090Tests": 1,
    "TheBucketColumnIsAMeanNotAMaximum7174Tests": 1,
    "ConceptFieldQualifierTests": 1,
    "CompactGameCard12616Tests": 1,
    "DiscoverCachedPhotoFlash13670Tests": 1,
    "RodeoShowdownCardRating15363Tests": 1,
    "BrowseHidesTheChallengeTile6445Tests": 1,
    "LargestTextIPadAndMacCardsOvernight8Tests": 1,
    "AScrubDoesNotRebuildTheChartOrThePage8651Tests": 1,
    "APregameForecastFinalReadsTheLadders9496Tests": 1,
    "ContinueWithAppleBlack14822A7Tests": 1,
    "BrowseHome402AFirstDraftTests": 1,
    "CricketSurvivalPresentation10868Tests": 1,
    "BugReportReceiptTests": 1,
    "OneClockPerPage1833Tests": 1,
    "WinProbSourceCatalogTests": 1,
    "FollowUpPolishItem6Tests": 1,
    "EventStateCopyTests": 1,
    "TotalsSaidOnce4782Tests": 1,
    "ASettledDrawKeepsItsChart5990Tests": 1,
    "EventAtlasChartMarksE2_11666Tests": 1,
    "GameSegmentsIsCompleteOrNotDrawn9067Tests": 1,
    "AFoldedQuoteProvesTheReconcileRail10090Tests": 1,
    "SearchCollectionConsumerTests": 1,
    "GolfFinishExpectationPresentation10868Tests": 1,
    "DiscoverPrincipalGateTests": 1,
    "GameActivityControlRender12827Tests": 1,
    "SettledQuoteTests": 1,
    "TheEventPageGivesTheChartTheRoom10830Tests": 1,
    "MyStuffLiveUpdates14363Tests": 1,
    "EventAtlasHeadlineE1_11666Tests": 1,
    "EventPropsMatrixMounted10236Tests": 1,
    "FuturesRowSaysNothingAboutAbsence5872Tests": 1,
    "DailyGameComeBackAndDiscoverSlice3_15642Tests": 1,
    "PlayerPropsOrderTests": 1,
    "SearchDateLadderAnswer9963Tests": 1,
    "TheHeldChartEndsOnThePreviewAtItsObservation10090Tests": 1,
    "ASyntheticLiveEdgeIsNotAReading7878Tests": 1,
    "CombatRoundPresentation10868Tests": 1,
    "FieldRacingWinPodiumPresentation10868Tests": 1,
    "TheBuild93TailCrossesTheHeadlineOnce10090Tests": 1,
    "ExternalSurfaceProbabilityRuleTests": 1,
    "AFuturesStartOnOrAfterItsResolveIsNotAStart9107Tests": 1,
    "FormattingNumbers13266Tests": 1,
    "ReleaseBuildArchivabilityTests": 1,
    "GolfChooserLayout13330Tests": 1,
    "EventShareButton44pt11177Tests": 1,
    "JourneyCapsuleResolvesTeamColourThroughTheFloor7036Tests": 1,
    "AControlThatChangesNothingIsAbsent9140Tests": 1,
    "LiveSparklineDomainTests": 1,
    "TheKitsClockExchangeRunsOnlyWhenAsked10090Tests": 1,
    "AboutStartExploringOpensDiscoverTests": 1,
    "ShareCardAbbrAndDarkCrest13213Tests": 1,
    "AChartMarkerSitsOnAnObservedTime6718Tests": 1,
    "LabelAssignedSetTests": 1,
    "FilmAndDistributionPosters15079Tests": 1,
    "ChecklistFirstWeekEvents13261Tests": 1,
    "AFinishedHeroVerdictLeavesTheCrestsTheirNames8419Tests": 1,
    "AReaderCanScrollPastTheChart6705Tests": 1,
    "ChecklistPreferencesExit14351Tests": 1,
    "DiscoverContinuationSectionsTests": 1,
    "EvolutionLeaderboardWidthTests": 1,
    "PeriodChipWidthTests": 1,
    "ReleaseReadinessWalk107Tests": 1,
    "ThreeWayLiveStreamGuard13509Tests": 1,
    "PropsScriptPregameTickTests": 1,
    "AuthSignInFailed13516TelemetryTests": 1,
    "SearchAnswerPlan12417Tests": 1,
    "AConceptPillCountsTheReadersDay10161Tests": 1,
    "SayWhatHappened14911Tests": 1,
    "DiscoverViewModelRebindTests": 1,
    "ContainerHubUnavailable15454Tests": 1,
    "DiscoverIPadPortraitTwoColumns13914Tests": 1,
    "DiscoverViewModelDeadlineTests": 1,
    "AGameChartScrubHoldsThePage925Tests": 1,
    "DailyGameGroupBoard12619Tests": 1,
    "DistributionCardSubOnePercent108Tests": 1,
    "LiveBlendCaptureTests920": 1,
    "NoveltyCardNamesTeamsOnce9170Tests": 1,
    "ARemovedSourceStaysOutOfTheLiveHeadline9051Tests": 1,
    "DiscoverCleanups13644Tests": 1,
    "FooterRefreshSaysWhatItIsDoing1472Tests": 1,
    "GameActivityDemo10864Tests": 1,
    "PlayerMilestoneComparison9483Tests": 1,
    "FoldedQuoteStream10090Tests": 1,
    "AProvisionalBlendShowsInTheHeldHeadline10090Tests": 1,
    "EmptyRailWithheld4671Tests": 1,
    "ALivePaceAgreesWithTheHeader9708Tests": 1,
    "PropVerdictRenderCapture488Tests": 1,
    "TeamPageFuturesFastCut12823Tests": 1,
    "PureLuckFace716ATests": 1,
    "SportCategoryBlankDestination1471Tests": 1,
    "TeamShortNameEsportsWholeOrg5634Tests": 1,
    "NCAAFHeadlinesSat2BTests": 1,
    "GameAlertsPreference13083Tests": 1,
    "LockScreenProjectedFinal14525Tests": 1,
    "SavedItemWidget10875Tests": 1,
    "MatchupSlateCardWidth13501Tests": 1,
    "DailyGameCardByCardCall250Tests": 1,
    "GameChartDarkLabelContrast13759Tests": 1,
    "NFLEventCards9483Tests": 1,
    "NFLMilestoneHeadshot11285Tests": 1,
    "PreferencesEditFollow14217Tests": 1,
    "SearchEmptyStatePills13672Tests": 1,
    "SourceMark12581Tests": 1,
    "VisibleLivePriceStatusTests": 1,
    "ChampionshipPathBadgeRenderTests": 1,
    "DiscoverInitialLoadLifetime10094Tests": 1,
    "DiscoverFuturesHeroArtTests": 1,
    "EventQuestionMatrixAdapter10238Tests": 1,
    "OneControlOneWindowReadableClock8481Tests": 1,
    "ProjectedPointsParity10549Tests": 1,
    "MarketChartCard14887Tests": 1,
    "ThePageRemembersItsChartWindowOpening10090Tests": 1,
    "LeaguePageTitle13662Tests": 1,
    "BadgeLettersResolveTeamColourThroughTheFloor7036Tests": 1,
    "EventSourceLabelColumnTests": 1,
    "AnOpeningHeroIsNamedAnOpeningLine9470Tests": 1,
    "GolfPregameCutoff12740Tests": 1,
    "PairedCardSourceSheet14326Tests": 1,
    "ProjectedFinalScoreFullScreen14111Tests": 1,
    "MachinerySingleSectionLabel13234Tests": 1,
    "EventHistoryAdoption10090Tests": 1,
    "OpenCardContextCall311Tests": 1,
    "TheChartIsLiveOnlyWhenTheHeadlineIsCurrent9483Tests": 1,
    "SoccerWithheldAwayNotice250ATests": 1,
    "CorrectionsLogReadsInEnglish7759Tests": 1,
    "EventBookmakerNamesTests": 1,
    "LiveStreamReconcileControlTests": 1,
    "UniversalLinkCollections13103Tests": 1,
    "DatedGroupInvitationTests": 1,
    "FirstRunFollowAX5NoWordBreak13517Tests": 1,
    "PinManagementHoldStill14341Tests": 1,
    "GameActivityControllerTests": 1,
    "LabelingNudgeContractTests": 1,
    "ASlowOptionalSectionDoesNotHoldTheGameState10833Tests": 1,
    "PendingSearchQuerySurvivalTests": 1,
    "ListCardMasonryTests": 1,
    "EntertainmentSectionCountsMatchTheirRows7512Tests": 1,
    "ClosedHalfGradesAtHalftime10850Tests": 1,
    "TheChartReadoutPrintsTheHerosPair9015Tests": 1,
    "ChartSelectionLeavesDataPlotStable8651Tests": 1,
    "NativeScoringRaceOverflowIsReachable5133Tests": 1,
    "EventQuestionMatrixPageRuntime10238Tests": 1,
    "ProjectedFinalPendingDash815ATests": 1,
    "RelatedNextTeamBoard15292Tests": 1,
    "MyStuffBannerAX5Cutoff13731Tests": 1,
    "ContainerHubViewModelTests": 1,
    "RevisionRereadBypassesLocalCache837Tests": 1,
    "DiscoverViewModelLoadTests": 1,
    "TypeaheadRowHitAreaTests": 1,
    "TeamChampionshipPathSourceMarks12959Tests": 1,
    "EventCardReasonBadgeName5749Tests": 1,
    "SectionHeaderAX5NoWordBreakTests": 1,
    "SettledSourceMarkSheet15958Tests": 1,
    "SubsecondHeldDelivery10090Tests": 1,
    "SuspendedProjectionTests": 1,
    "PlayDoorWelcomeBack15310Tests": 1,
    "Search840DTests": 1,
    "SinceStartOpensAtObservedPlay6158Tests": 1,
    "AnEarlyPaceIsAnchoredToThePregameTotal9944Tests": 1,
    "LoneProbabilityNamesItsSideTests": 1,
    "DailyGameSendNameAskSlice4_15642Tests": 1,
    "ContainerDiscoveryServiceTests": 1,
    "EveryLinkLandsTests": 1,
    "CalibrationQuarantineTests8476": 1,
    "SignOutDeviceDetach12569Tests": 1,
    "DailyGameOfflineDotBadgeJob3Tests": 1,
    "OutgoingShareURLAndAnalytics14758Tests": 1,
    "EventAtlasCombatCards11666Tests": 1,
    "FieldHistoryWeatherTriangle10868Tests": 1,
    "AWithdrawnSeriesStopsHoldingTheChartEdge10090Tests": 1,
    "MyStuff320AX5Cutoff13733Tests": 1,
    "SearchCollectionViewModelTests": 1,
    "DailyGameResultGraphsCall213Tests": 1,
    "ChartSingleTrajectory11356Tests": 1,
    "ChartScaleRule12750Tests": 1,
    "EvolutionPaletteLeadingHuesAreDistinct9380Tests": 1,
    "TheSumLineRefusesAFieldThatIsNotOneQuestion8158Tests": 1,
    "ADecidedSideQuestionSaysWonOnALivePage9917Tests": 1,
    "FuturesDetailSumsTo100_8097Tests": 1,
    "PropsStatNameIsNeverClipped10076Tests": 1,
    "TheChartEndsOnTheCommittedHeadlineOverAnOlderPin10090Tests": 1,
    "PeriodColumnLabelTests": 1,
    "APIClientFeedIdentityTests": 1,
    "CrestTileNeverSpellsAResult10714Tests": 1,
    "AfterPropsQuoteEligibility10237Tests": 1,
    "EvolutionArchiveProvenance683Tests": 1,
    "EventAtlasLivePathE5_11666Tests": 1,
    "APinnedItemShowsInMyStuffOutsideTheTeamFeed10011Tests": 1,
    "OscarsHubOrder14227Tests": 1,
    "TheEvolutionCardFitsTheScreenAtEveryTypeSize4445Tests": 1,
    "GameCardChanceFullSizeAsk2Tests": 1,
    "BinaryWinChartBalanceInkTests": 1,
    "CatalogAvailabilityReasons10877Tests": 1,
    "DiscoverRoundupVerticalDrag14193Tests": 1,
    "GameActivityServedResult10864Tests": 1,
    "WatchTelemetryConsentTests": 1,
    "HalvesFromGapTests": 1,
    "LeagueTitleAX5Cutoff13734Tests": 1,
    "SearchSuggestionFinalScore10598Tests": 1,
    "SettingsInterestsShowWhatTheReaderStored6671Tests": 1,
    "PropExpectationActual10237Tests": 1,
    "SmallGroupsAreDrawnWhole7074Tests": 1,
    "GroupBoardDayChangeTests": 1,
    "TelemetryConsentTests": 1,
    "PinnedMarketWholeCard13771Tests": 1,
    "LargerTextMainScreens12312Tests": 1,
    "GameMarketsStreamingTests": 1,
    "MorningDigestOwnerOnly14224Tests": 1,
    "AV3DomainIsNamedCanonicallyOrRefused10090Tests": 1,
    "SearchHoldStill14341Tests": 1,
    "TheObservedHistoryFloor9483Tests": 1,
    "ShowdownCall284Seeded15478Tests": 1,
    "AGamePageReadsItsHistoryOncePerPayload8651Tests": 1,
    "NoFakePaused520A14177Tests": 1,
    "DailyResultsRebuild15642Slice1Tests": 1,
    "TheFuturesPercentColumnIsMeasured8213Tests": 1,
    "APageAndItsChartShareOneHistoryRead10090Tests": 1,
    "MissingProbabilityRenderTests": 1,
    "CenteredPageContentTests": 1,
    "LaunchRigContractTests": 1,
    "SportsFollowedTeamOpensLeague14514Tests": 1,
    "Stanford233AHeadlineAndChartTests": 1,
    "CalibrationCurveWidthTests": 1,
    "FeedCardSubPercentLabel5837Tests": 1,
    "BiggerPictureAndFeedGameMarksTests": 1,
    "LiquidityMarkPresentationTests": 1,
    "SettingsInterestTileNamesAreReadable6681Tests": 1,
    "MessagesShowdown15351Tests": 1,
    "FinishedCardPregameColors13667Tests": 1,
    "DailyGameMorningReminderBadge15314Tests": 1,
    "DateLadderCompactRowParity13760Tests": 1,
    "FirstTapPinAndFollowNote13774Tests": 1,
    "GameActivityRegistrationTests": 1,
    "AX5CardCutOffs13163To13169Tests": 1,
    "SearchRelatedGameListing10298Tests": 1,
    "PlayedCountAbsenceArbitrationTests": 1,
    "MarginQuotedUnitTests": 1,
    "MarketMapAxisLabelFrames10830Tests": 1,
    "DiscoverFeedSWRTests": 1,
    "DailyGameAccountSync15290Tests": 1,
    "CalibrationParkedPartition10992Tests": 1,
    "CombatMethodPresentation10868Tests": 1,
    "FirstRunChecklistHoldStill14341Tests": 1,
    "CategoryBarNamesItsPopulation7515Tests": 1,
    "MarketMapLadderTests": 1,
    "AboutAndBugReportAreLinkableTests": 1,
    "APIErrorCopyTests": 1,
    "WatchComplicationDiagnosis13339Tests": 1,
    "GameActivityScoreObservationTests": 1,
    "FeedViewModelSportsLoadTests": 1,
    "MarketMapMidAxisLabelTests": 1,
    "RateLimitQuietRetry14911Tests": 1,
    "RealPageCorrections9483Tests": 1,
    "ThreeWayCardSizing13121Tests": 1,
    "CategoryTableDrawsEveryEligibleCategory7533Tests": 1,
    "MorningDigestPreferenceTests": 1,
    "ContextualTips10876Tests": 1,
    "ASettledHalfCardReadsItsResultFromGrades9108Tests": 1,
    "ErrorVsEmptyFollowup14653Tests": 1,
    "DailyGameBoardReport15010Tests": 1,
    "TheChartLineJoinsRoundSoAWiggleKeepsItsHeight10090Tests": 1,
    "WatchWristTileThreeDigitScore14266Tests": 1,
    "EventAtlasGolfTournament11666Tests": 1,
    "ScreenTimingTests": 1,
    "WidgetAndLiveActivity13392Tests": 1,
    "ALiveHeroCarriesTheStoryNotTheContext8320Tests": 1,
    "SavedItemWidgetSettledResult10875Tests": 1,
    "GolfTournamentPointsToday13181Tests": 1,
    "TwoOutcomeBothPercents15205Tests": 1,
    "LiveChartEdgeTests920": 1,
    "AnOpenedStreamIsNotAPushedPrice8320Tests": 1,
    "HeadlineNeverTruncates12822Tests": 1,
    "FeedEventHeroProbabilityFallback13775Tests": 1,
    "ChampionshipPathWordsStayWhole4395Tests": 1,
    "CompactEventPriceStatusTests": 1,
    "VenueClosedNoWinner5811Tests": 1,
    "DiscoverAndPreferencesCutoffs13832Tests": 1,
    "AppClip12307Tests": 1,
    "MarketMapPregameMarkerTests": 1,
    "ASourceSnapshotAdoption10090Tests": 1,
    "ATouchdownOnTheChartShowsTheScoreItMade8565Tests": 1,
    "HeldEventScoreObservation10866Tests": 1,
    "OddsChartEdgeLabelTests": 1,
    "GolfSettledTournament13535Tests": 1,
    "ProjectedFinalPregameParity12889Tests": 1,
    "SignalBarsTapAndPopup15082Tests": 1,
    "SpotlightIndex10874Tests": 1,
    "TheInningColumnIsMeasuredNotPinned8144Tests": 1,
    "DiscoverViewModelPaginationTests": 1,
    "TennisFinalHeadlineProbabilityFirst9483Tests": 1,
    "CalendarICS10880Tests": 1,
    "ARigsTapsDoNotMintPersonalizationRowsTests": 1,
    "ChartProbabilityAxisNamesEachEdge9483Tests": 1,
    "EvolutionChartDateLabels108Tests": 1,
    "TotalsRungPrintsTheHerosClamp9392Tests": 1,
    "WatchMarqueeTests": 1,
    "SpotlightAbbreviations12315Tests": 1,
    "DailyGameBoards15024Tests": 1,
    "TournamentHubPresentationTests": 1,
    "FuturesDetailLargerText12312Tests": 1,
    "NFLLiveHeadline199Tests": 1,
    "SoccerThreeLineCharts211ATests": 1,
    "TabBadgeLiveCount9777Tests": 1,
    "DecidedBoardNamesTheChampion5917Tests": 1,
    "EventAtlasMlbCardsE6a_11666Tests": 1,
    "ALiveProjectedPointsChartReadsTheClockItsHistoryArrivedOn10478Tests": 1,
    "CalibrationDisplayNameTests": 1,
    "GamePageHoldsStill14341Tests": 1,
    "LiveGameToolbarHoldStill14341Tests": 1,
    "MarketRefreshHoldStill14341Tests": 1,
    "MyStuffLoadTests": 1,
    "EvolutionMaximumTextDatesAndNames4445And8429Tests": 1,
    "GuestSwipeNoSheetCall7114193Tests": 1,
    "GamePageOrderAndNames12578Tests": 1,
    "ShowdownCardsRule743A15315Tests": 1,
    "HeroSaysTheCountdownOnce6544Tests": 1,
    "SeveralCanHappenCard14561Tests": 1,
    "DiscoverCardDynamicTypeTests": 1,
    "CalendarFeedCard10880Tests": 1,
    "TheHeadlineLeadsWithTheProbabilities9483Tests": 1,
    "DiscoverShortPageRefill6444Tests": 1,
    "LiveCardColumns204CTests": 1,
    "ThreeReaderFaults14772Job8Tests": 1,
    "VoiceOverOneStop13724Tests": 1,
    "CalibrationCensoredSourceRow6211Tests": 1,
    "GamePlayCardTimeDisplayTests": 1,
    "SportsReturnPinAndFooterHoldStill14341Tests": 1,
    "Call314SettledMarketTests": 1,
    "EvolutionControlBarLayoutTests": 1,
    "PlayerPropsTeamTests": 1,
    "WatchMatchupReading217Tests": 1,
    "ThreeWayServedPercent14707Tests": 1,
    "ARefreshReportsItsOwnOutcome7170Tests": 1,
    "SiriTeamGames208ATests": 1,
    "FineAndTennisHeadlinesOvernight5Tests": 1,
    "GolfPlayoffDeadlineSourceMarksTests": 1,
    "IPadUsageStatsAndChecklistLayoutTests": 1,
    "LiveCardEarlierForecastA3Tests": 1,
    "TheRunLineIsNotAProjectedMargin8617Tests": 1,
    "PublicBoardDayChangeTests": 1,
    "AChartsLateOwnReadFailure10090Tests": 1,
    "DiscoverCardChartsFlatAndDates13773Tests": 1,
    "OddsChartAllRangeEndMarkerAndAxis13689Tests": 1,
    "PeriodMarkerProvenanceReachesThePhone3348Tests": 1,
    "PercentageExplainerAndEntertainmentFooter14225Tests": 1,
    "PlayDoorStats15594Tests": 1,
    "DailyDeepLinkGated12601Tests": 1,
    "ShareImageMatchesItsCard_7998Tests": 1,
    "WatchSmartStackPill13659Tests": 1,
    "ANullChangeIsNotSpokenAsUnchanged7285Tests": 1,
    "DailyGamePackVersion545Tests": 1,
    "FirstRunSetShowsOnMyStuff14488Tests": 1,
    "DiscoverGroupBanner12840Tests": 1,
    "FinishedLadderNoPregame501ATests": 1,
    "DiscoverFeedReconcileTests": 1,
    "InterestsWording530A14221Tests": 1,
    "SportsFinishedAgeOut6440Tests": 1,
    "VoiceOverExternalSurfaces13662Tests": 1,
    "MarketDetailsPlainCopy14194Tests": 1,
    "ContainerHubContractTests": 1,
    "EventAtlasSoccerStoryCards11666Tests": 1,
    "TextSitesResolveTeamColourThroughTheFloor7036Tests": 1,
    "PlayTabIcon675BTests": 1,
    "NotificationPromptSuppressionTests": 1,
    "DailyGameStatsSlotSlice5_15642Tests": 1,
    "ManagePinsRowAX5NoWordBreak13941Tests": 1,
    "IntentRouteCloser10873Tests": 1,
    "BrowseFeaturedHubOrder6444Tests": 1,
    "CalibrationParityTests": 1,
    "DetailReadClockExchange10090Tests": 1,
    "ReadableCompactEventMarkets10830Tests": 1,
    "TheWidestChartAsksForTheWholeRecoveredHistory683Tests": 1,
    "RenderedPercentContractTests": 1,
    "SportsTabPillOrder13013Tests": 1,
    "PropsGridSaysPropLine10877Tests": 1,
    "PriceAgeMarkTests": 1,
    "DailyGameCall376TypedNamesTests": 1,
    "FieldPhaseHeadline10868Tests": 1,
    "TheLiveMarginTileReadsTheHeadlinesPair9483Tests": 1,
    "TeamShortNameCountry5634Tests": 1,
    "ScoreDifferentialChartChipTests": 1,
    "LiveCardDrawsOneSentence5868Tests": 1,
    "SSEFrameAssemblyOverTheRealTransport10090Tests": 1,
    "PlayerPropsPricingTests": 1,
    "HalfMapsStateTheHalfsResult7943Tests": 1,
    "ATileSaysPregameOnlyOverAPregameNumber6290Tests": 1,
    "AboutPictureCredits195ATests": 1,
    "DiscoverFeedAvailabilityTests": 1,
    "ASingleSourceLiveChartKeepsItsPushSpeed920Tests": 1,
    "TeamPageProbabilities6444Tests": 1,
    "AFoldedHeroKeepsItsPreviewAcrossTheCommitFloor10090Tests": 1,
    "APIClientPublications4974Tests": 1,
    "TeamSeasonFuturesSourceMarks12957Tests": 1,
    "AmazingHeadlinesOvernight4Tests": 1,
    "CutoffsAndSetNoun13386Tests": 1,
    "NumericSuffixDecodeTests": 1,
    "WatchFutures846Tests": 1,
    "SoccerSettledDrawChart11449Tests": 1,
    "SearchDeclaresDegraded1740Tests": 1,
    "NBAHeadlinesSat2ATests": 1,
    "FirstTenMinutes14519Tests": 1,
    "HeatMapDateLadderPassedDateTests": 1,
    "AGamePageReadsAgainWhenTheAppReturns1833Tests": 1,
    "CrestBadgeInitialsTests": 1,
    "AnOpenSheetsAgeKeepsCounting10973Tests": 1,
    "ASparseWindowKeepsItsRangeControls7350Tests": 1,
    "SportsLoadLocalTrace1459Tests": 1,
    "DiscoverGroupedCardsSwipeAndActionBar14193Tests": 1,
    "ALadderDeltaTagNamesTheRung4838Tests": 1,
    "DiscoverTilesAndContrast14561Tests": 1,
    "CalibrationSurfaceTests": 1,
    "DiscoverRightSwipeAndLikeHeart420DTests": 1,
    "TeamShortNamePairTests": 1,
    "MyStuffLogoTruth14350Tests": 1,
    "RacingSharedHistoryContract10868Tests": 1,
    "TeamLogoBadgeTests": 1,
    "TeamShortNameTests": 1,
    "MyStuffPullDownLayout13661Tests": 1,
    "TwoColumnVoiceOverOrderTests": 1,
    "CalibrationRowOrderingTests": 1,
    "SportCategoryLabelSingleSourceTests": 1,
    "AConceptCardNamesItsOwnSport5603Tests": 1,
    "DiscoverCaptionParityTests": 1,
    "PreferencesSignedOutInterestsCall130Tests": 1,
    "ScoreStepsAtTheReadingThatSawIt9175Tests": 1,
    "ProjectedFinalPair240ATests": 1,
    "AppIconChoice423ATests": 1,
    "ALeftPageStaysStopped10834Tests": 1,
    "RowInitialsFallback387ATests": 1,
    "DiscoverCooldownMonoculture5951Tests": 1,
    "AppIcon12314Tests": 1,
    "TournamentResultSourceMarks12962Tests": 1,
    "VoiceOverSpeaksTheReadoutsGuard9185Tests": 1,
    "ContainerHubServiceTests": 1,
    "PriceAgeIsThePriceClock6018Tests": 1,
    "ChartGutterCrestTests": 1,
    "ScoreDifferentialChartRenderSmokeTests": 1,
    "AllMarketsCatalog9483Tests": 1,
    "TeamPageReadsTheGridOutVerdict11493Tests": 1,
    "AMembershipChangeReopensTheV1FoldedPreview10090Tests": 1,
    "NBAEventCards9483Tests": 1,
    "WatchGuessViewModelTests": 1,
    "CalendarEntry10880Tests": 1,
    "TeamDivisionRaceWebParity9368Tests": 1,
    "FieldRacingFinishReuse10868Tests": 1,
    "VenueSettledHero6381Tests": 1,
    "AFixedRestoredDeckHoldsTheFirstResponse10399Tests": 1,
    "TeamDetailFuturesHonestState13604Tests": 1,
    "Call314AbsentCardTests": 1,
    "FullFieldSheetTitle13127Tests": 1,
    "ContainerHubTransientRetry108Tests": 1,
    "MacSceneCommands10878Tests": 1,
    "DailyGamePublicBoard12619Tests": 1,
    "BrowseNoFinishedEventLinks13662Tests": 1,
    "Telemetry417CAnd424ATests": 1,
    "StoryContinuationTests": 1,
    "DailyGameTrack3BoardSyncTests": 1,
    "TournamentHubPropsTests": 1,
    "DailyGameSlice1Postgame12619Tests": 1,
    "PureLuckFacesHoldStillSweepCall406Tests": 1,
    "Ruling201ChartScaleAndHeaderTests": 1,
    "DiscoverGroupedCardContainerTap13094Tests": 1,
    "EvenCardTeamNames13013Tests": 1,
    "CrestBadgeNamesAPerson4624Tests": 1,
    "DoublesPairNamesTheFirstPlayer4626Tests": 1,
    "MLBFinalReader11284Tests": 1,
    "FuturesListHoldStill14341Tests": 1,
    "FinalForecastComparison11296Tests": 1,
    "DiscoverStreamingPriceTests": 1,
    "MacReadingPlace10878Tests": 1,
    "EventAtlasStatesE4_11666Tests": 1,
    "TournamentCardPresentationTests": 1,
    "APinRuntimeSeam9875Tests": 1,
    "WidgetsWatchCalibration214A1Tests": 1,
    "EventQuestionMatrix10238Tests": 1,
    "ParticledSurname7163Tests": 1,
    "EventHeadlineNoCurrentProbability13799Tests": 1,
    "MarketChartOpensOnItsWholeHistory14007Tests": 1,
    "DailyGameRestoredGraphName548Tests": 1,
    "MarketMapColumnHeaders5656Tests": 1,
    "DailyGameScoreCurve704ATests": 1,
    "MarketQuotedUnitTests": 1,
    "NumericSuffixRenderTests": 1,
    "GridLadderRankIsStable6286Tests": 1,
    "FuturesRowCategoryFits5872Tests": 1,
    "LiveSparklineRenderSmokeTests": 1,
    "SportsTabPillsAndLeagueGames13001Tests": 1,
    "ChartHistoryRange13606Tests": 1,
    "AControlledChangedRefresh7074Tests": 1,
    "AFavouritesWinIsNotAnUpset9490Tests": 1,
    "RacingFieldPageAdapter10868Tests": 1,
    "ChartSingleClock12628Tests": 1,
    "AWithdrawnSourceLeavesTheOpenPage11253Tests": 1,
    "CricketChaseLimitedOvers10868Tests": 1,
    "AccountDeletionAppleGrant15370Tests": 1,
    "EventNavTitleTests": 1,
    "FieldChaseCard10868Tests": 1,
    "FuturesUnpricedInPlayLeads15378Tests": 1,
    "ASettlementPointIsNotAPrice10955Tests": 1,
    "FinalGameWinnerQuoteTests": 1,
    "FullscreenChartAlwaysPrintsTheNumbers9185Tests": 1,
    "InterruptedPricePairRecovery837Tests": 1,
    "SSEFrameParserTests": 1,
    "FinishedFeedCardAccessibility11325Tests": 1,
    "EventAtlasEsportsCards11666Tests": 1,
    "MacNotificationDelivery10878Tests": 1,
    "SearchHeroPercentTests": 1,
    "FeedConceptDecodeTests": 1,
    "SportsCollapsibleLeagues14338Tests": 1,
    "IPadTwoColumnLeagueAndMyStuff108Tests": 1,
    "FinalGameWinnerStreamingTests": 1,
    "OwnerDiscoverSheetNavigationCrash16040Tests": 1,
    "FilmBoxOfficeCard14555Tests": 1,
    "RacingWinPodiumAdapter10868Tests": 1,
    "SpreadRungTests": 1,
    "NoOpeningAsCurrentChance12824Tests": 1,
    "EventPropsMatrix10236Tests": 1,
    "SourceMarkRenderedPercent13326Tests": 1,
    "SavedGameWidgetAndWristTileSat5Tests": 1,
    "ShareInstrumentationTests": 1,
    "UniversalLinks12028Tests": 1,
    "FinishedPeriodClock12578Tests": 1,
    "LivePregameLineColours213A214A1Tests": 1,
    "DivisionRaceFourTeams441A13777Tests": 1,
    "ScorelessLiveTennis250ATests": 1,
    "SourceLabelsTests": 1,
    "ALiveRungTheScoreClearedReadsAsHit4907Tests": 1,
    "GroupingMachinery12288Tests": 1,
    "LiveCardSourceMarkSheetTenthsTests": 1,
    "AccountDeletionRotatesSessionIdentity678Tests": 1,
    "MarketMapVerdictSizeTests": 1,
    "SportsFeedNetworkTraceTests": 1,
    "WatchMatchupGamePage297ATests": 1,
    "DailyGameTabAndBadge624A625ATests": 1,
    "CalibrationNicheChipLabelTests": 1,
    "NativeDiscoverCardConfidenceTests": 1,
    "MyStuffPinnedStability14337Tests": 1,
    "APIClientFeedStoreTests": 1,
    "SavedItemWidgetParity10875Tests": 1,
    "BrowseHoldStill14341Tests": 1,
    "FuturesShareImageMatchesItsCard_2874Tests": 1,
    "MyStuffIPadRowWidth13770Tests": 1,
    "SavedWidgetArt12466Tests": 1,
    "BrowseGridWidth5655Tests": 1,
    "EventSportHeadlines12472Tests": 1,
    "AwardsGroupedBySide8684Tests": 1,
    "BrowseAX5Cutoff13732Tests": 1,
    "NativeAccountIsolationTests": 1,
    "GolfTournamentHoldStill14341Tests": 1,
    "AHeldChartKeepsTheDipItDrew10090Tests": 1,
    "DailyGameBoardIdentity555Tests": 1,
    "TheScrubReachesTheRetainedReadings7547Tests": 1,
    "LiveProjectedFinalAdmission2920Tests": 1,
    "LabelerDailyReminder14562Tests": 1,
    "SettlementResultMarks10955Tests": 1,
    "ConnectedChartLines12639Tests": 1,
    "Ruling197TwoTeamSurfacesTests": 1,
    "AccountPitchCard14536Tests": 1,
    "FirstRunBoostCapAndExpiry405ATests": 1,
    "NoveltyCardNamesItsOutcome9022Tests": 1,
    "SearchTeamRowSportLabelTests": 1,
    "ChartGutterLabelShapeTests": 1,
    "CalibrationStalenessTests8959": 1,
    "FieldExpectationsCard10868Tests": 1,
    "LiveProjectionNeedsAScore5697Tests": 1,
    "CalibrationBenchmarkTests": 1,
    "DailyGameBackTomorrowPendingE2_15268Tests": 1,
    "CalibrationEceColour10982Tests": 1,
    "GameActivityEventProjectionTests": 1,
    "SearchFamiliesAndSets14657Tests": 1,
    "SettledRows14704Tests": 1,
    "DailyGameCall295Tests": 1,
    "ProjectedAgeAndOpeningScore12578Tests": 1,
    "TeamAvatarLadderTests": 1,
    "ThinCategoryRowIsNotAHeadline8917Tests": 1,
    "EventScreenLayoutTests": 1,
    "WatchGuessPoolTests": 1,
    "WatchDiscoveryHTTPTests": 1,
    "DailyGameMorningReminder14725Tests": 1,
    "KitV1Renderer366BTests": 1,
    "ChartLegendPrintsTheBoardsNumber5949Tests": 1,
    "CardSumContractTests": 1,
    "MyStuffTeamFuturesFailure13552Tests": 1,
    "GameSegmentsFallbackNeverDisagreesWithTheTotal9067Tests": 1,
    "GameAlertsPinPrompt13084Tests": 1,
    "SinceOpenCaptionTests": 1,
    "DiscoverGuestFeedbackGateTests": 1,
    "TeamShortNameEuroleagueWholeClub5634Tests": 1,
    "DailyGameRevealPrompt862BTests": 1,
    "APinTapAlwaysSaysWhatHappened9495Tests": 1,
    "AHeldSteadyChartSaysUnchanged10141Tests": 1,
    "ChampionshipPathUnpricedStage8691Tests": 1,
    "DailyLabeling14562Tests": 1,
    "FoldedBlendPreview10090Tests": 1,
    "SourceRowsSumTo100_7984Tests": 1,
    "TotalPointsSpectrumLadderScopeTests": 1,
    "KitCardStandInSwitch366BTests": 1,
    "TeamShortNameSoccerWholeClub5634Tests": 1,
    "SuspendedNoResult563A14432Tests": 1,
    "AQuietLegOnALiveCardSaysSoTests": 1,
    "ShowdownLinkRound15350Tests": 1,
    "BinaryWinBalanceMount10456Tests": 1,
    "NoEmDashJob2Tests": 1,
    "VerifiedTitleConsumer9387Tests": 1,
    "CollectionCardSourceMark11920Tests": 1,
    "ShareCardEyebrowTests": 1,
    "LeaguePregameRenderedPercent14198Tests": 1,
    "InstalledTimingSeam10090Tests": 1,
    "EventPageTeamLinks14201Tests": 1,
    "DailyGameChecklistDecision728Tests": 1,
    "ACountdownChipKeepsAgeing7019Tests": 1,
    "FuturesZeroPercentLabel5899Tests": 1,
    "PropsBrowseFirst10830Tests": 1,
    "EvolutionChartQuietStretchIsAGap11184Tests": 1,
    "FuturesWonRungConsistency15189Tests": 1,
    "SuspendedCardPrintsPreMatch6010Tests": 1,
    "EventPropsMatrixFinalSheet10486Tests": 1,
    "FieldProbabilityHistoryPresentation10868Tests": 1,
    "WatchFeedOpening12824Tests": 1,
    "ChartGutterRunTests": 1,
    "AHeatMapCardDrawsTheRungItsCaptionNames8713Tests": 1,
    "ChampionshipRowLayoutTests": 1,
    "MarketChanceLabel14518Tests": 1,
    "PreferencesUniqueTeamCount15323Tests": 1,
    "GameSegmentsTotalStaysOnScreen4089Tests": 1,
    "TotalRailReadsItsDrawnHeights4692Tests": 1,
    "LargestTextWeekSweepAX5Tests": 1,
    "DiscoverEditionSkew108Tests": 1,
    "LivePregameComparison11296Tests": 1,
    "GuestDailyReminderOff15394Tests": 1,
    "InlineGuessSlotsAreGated7075Tests": 1,
    "SourceSheetRecordedTime13263Tests": 1,
    "EventQuestionMatrixMount10238Tests": 1,
    "FinalComparisonSoccerPeriod11296Tests": 1,
    "ADateLadderHeaderRunsPastResolution8836Tests": 1,
    "PoliticsCardMoreCountIsThePagesCount9109Tests": 1,
    "ADateLadderNamesTheEarliestRungOverEven8647Tests": 1,
    "SavedItemWidgetLockScreen10875Tests": 1,
    "EventRefreshLifecycleTests": 1,
    "RodeoSpreadDealCall384Tests": 1,
    "UnifiedCategoryTemplate498ATests": 1,
    "DailyGameWiringCalls211_213_218Tests": 1,
    "SixItemsA11yAndAX5Sweep108Tests": 1,
    "ThemedPageTypography5908Tests": 1,
    "ARefreshDoesNotUndoASwipe5951Tests": 1,
    "ASingleWordCategoryPrintsItsWords7894Tests": 1,
    "TotalPointsSpectrumRungCaptionTests": 1,
    "TeamPageIsReachableByURL6444Tests": 1,
    "WidgetLiveGamesNoOpening12824Tests": 1,
    "LivePriceActivityTests": 1,
    "CalibrationPublishedCategoryLabelTests7722": 1,
    "HeaderStyleTitleCaseSat4Tests": 1,
    "DiscoverMasonryTests": 1,
    "DailyGameBetCheck632Tests": 1,
    "Ruling221DarkTeamContrastTests": 1,
    "PushOpenedBoundaryTests": 1,
    "BookmarkPinEverywhereTests": 1,
    "AdaptiveDarkMode108Tests": 1,
    "PeriodLabelAndChartRegex14993Tests": 1,
    "PlayerAwardsRowLayoutTests": 1,
    "SearchViewModelRaceTests": 1,
    "CricketChasePresentation10868Tests": 1,
    "OddsChartPointsTests": 1,
    "EventPublicationCaller4974Tests": 1,
    "MyStuffChronologicalOrder13122Tests": 1,
    "DiscoverEventCardTitleTests": 1,
    "EvolutionChartMarksResolveTeamColourThroughTheFloor7036Tests": 1,
    "LeagueGridSectionKeysMatchTheAPI888Tests": 1,
    "OddsChartAxisFitTests": 1,
    "NoSignInUnlocksRodeoShowdownCall281Tests": 1,
    "TheServedEvidenceContractRenderSmokeTests7878": 1,
    "WatchDiscoveryTests": 1,
    "WelcomeOnboardingPublishesNoStatistic7580Tests": 1,
    "HubOtherMarkets11547Tests": 1,
    "AGolfTournamentKeepsItsDeclaredDays6666Tests": 1,
    "NBAStoryStream9483Tests": 1,
    "NativeDiscoverStaleFilterTests": 1,
    "ScrubReadoutDatesCarriedState925Tests": 1,
    "ReduceMotionGuard12527Tests": 1,
    "HeadlineDisclosure9483Tests": 1,
    "AGolfTournamentCardOpensThatTournament1471Tests": 1,
    "PropSubjectTests": 1,
    "DailyFinishedGroupHoldStill14341Tests": 1,
    "DiscoverCollectionFeed9653Tests": 1,
    "TheChartIsOfferedEveryPagePayload10090Tests": 1,
    "PendingRouteReachabilityTests": 1,
    "WatchFuturesLifecycleTests": 1,
    "DiscoverFuturesCardSumsTo100Tests": 1,
    "CalibrationRenderSmokeTests": 1,
    "SearchNumberShortcuts15578Tests": 1,
    "MyStuffPinsTruth14460Tests": 1,
    "AStaleSportsbookRowSaysHowOldItIs7926Tests": 1,
    "DailyGameRoastTable14803Tests": 1,
    "DiscoverClientFilterFloorTests": 1,
    "ShowdownSharePlay15250Tests": 1,
    "CalibrationAvailabilityTests": 1,
    "DiscoverGroupedLooks12642Tests": 1,
    "Contrast12317Tests": 1,
    "OddsChartEmptyStateTests": 1,
    "StreamRefusalRecovery9419Tests": 1,
    "ContainerDiscoveryViewModelTests": 1,
    "TeamPageHoldStill14341Tests": 1,
    "AnalyticsPrivacyTests": 1,
    "ChecklistAutoTick14325Tests": 1,
    "ProductionNetworkGuard15087Tests": 1,
    "MacSearchResultActions10878Tests": 1,
    "DiscoverFeedProdDecodeTests": 1,
    "PlayerPropAttributionTests": 1,
    "ProbabilityBarPaletteTests": 1,
    "APushedFrameKeepsTheChartsServedPoints10090Tests": 1,
    "DiscoverFeedCacheTests": 1,
    "ContextualTipsPinStore10876Tests": 1,
    "CompactTotalsLadder10830Tests": 1,
    "EvolutionChartContinuousLine14238Tests": 1,
    "GetProbabilityBothTeams10873Tests": 1,
    "DailyGame12619Tests": 1,
    "EventDetailStackBudget12278Tests": 1,
    "GroupingMachineryLargerText12312Tests": 1,
    "TheEventPageReadsOneDisplayClock9483Tests": 1,
    "EventRefreshTruthTests": 1,
    "NFLReaderBuild65Feedback11285Tests": 1,
    "SiriShortcutsAnswerTheDetail10873Tests": 1,
    "PlayerPropsField5176Tests": 1,
    "AReleaseDoesNotEndPushForTheMatch920Tests": 1,
    "OddsChartXAxisPlanTests": 1,
    "NoFirstScreenPicker192ATests": 1,
    "FeedProbabilityScaleTests": 1,
    "GolfInProgressNotFinal13391Tests": 1,
    "ALivePollDoesNotUndoANewerPush920Tests": 1,
    "ALiveEventPageSaysItsFreshnessOnce8320Tests": 1,
    "ErrorVsEmpty14653Tests": 1,
    "CardsResolveTeamColourThroughTheFloor7036Tests": 1,
    "PolymarketHalfSpreadTitle10830Tests": 1,
    "SavedItemControl12305Tests": 1,
    "AFuturesChartSaysWhatItObserved7077Tests": 1,
    "LabelReviewInboxTests": 1,
    "ChecklistAdditiveAndPreferencesWording13779Tests": 1,
    "ContainerDiscoveryContractTests": 1,
    "OddsChartSettledCopyTests": 1,
    "AStalledCaptureDrawsAGapNotALine7878Tests": 1,
    "SuspendedCardSaysItOnce6528Tests": 1,
    "ASettledCoinFlipSaysResultUnknown698Tests": 1,
    "CricketOutlookPresentation10868Tests": 1,
    "DailyGameYourCardsSlice2_15642Tests": 1,
    "SearchPlaceholderAX5Cutoff13735Tests": 1,
    "SportsTabLoadingAndEmpty11288Tests": 1,
    "TennisRecordedChanceBeforeScheduledStart9483Tests": 1,
    "SetShareButton13103Tests": 1,
    "OneTypeTableEverywhere199Tests": 1,
    "TheHeldChartKeepsThePreviewOverACarryForwardMinute10090Tests": 1,
    "LiveUpdatePopover12938Tests": 1,
    "DailyGameRoastAndStepStrip14803Tests": 1,
    "MarketChartFastLoad14373Tests": 1,
    "AChartGutterNeverCutsANameInHalf8820Tests": 1,
    "TheLiveChartEndCarriesTheHeroNumber9436Tests": 1,
    "DailyGameChallengeLink639ATests": 1,
    "PublicationCheckpointLayer4974Tests": 1,
    "SearchSportFilterTests": 1,
    "DiscoverSwipeTests": 1,
    "EventOutcomeTests": 1,
    "FuturesAtlasPresentation11666Tests": 1,
    "ShowdownPureLuckHiddenAndRuleLine15393Tests": 1,
    "EventAtlasRacingCards11666Tests": 1,
    "CentralPercentRuleUpperAndLowerTests": 1,
    "OwnerDiscoverReviewTests": 1,
    "APreKickoffCertaintyIsNotALivePriceTests": 1,
    "TheHeroBackdropIsAFloorNotAHeight7074Tests": 1,
    "AccountDeletionIsReachableAndHonest678Tests": 1,
    "ReviewPromptPolicy12304Tests": 1,
    "TheComposedHeroStaysTruthfulAcrossACommitFloor10090Tests": 1,
    "AFixedDiscoverDeckServesThe9648Journey9648Tests": 1,
    "ALiveCardDecodesItsMarkedProjectedFinal2920Tests": 1,
    "Showdown14973Tests": 1,
    "ACoveredSportsListPausesItsLiveRefresh10090Tests": 1,
    "MetricKitForwarder12309Tests": 1,
    "AMarginIsNotABettingLine7905Tests": 1,
    "EventPageReadableText10796Tests": 1,
    "EverySportsbookIsReachableAndEachCountSaysWhatItCounts10863Tests": 1,
    "OCRTestComparisonHelperTests": 1,
    "PlayerDuelGameHistoryReuse10868Tests": 1,
    "DuelBarDiscoverCard13551Tests": 1,
    "FuturesOpeningOnTheOtherSideIsNotPrinted8313Tests": 1,
    "GolfLiveHeadlineSat2FTests": 1,
    "LivePriceFeedbackPresentationTests": 1,
    "PlayDoorReminder15236Tests": 1,
    "SearchAndHubSourceMarks12865Tests": 1,
    "AFailedPricePairRetriesPromptly9657Tests": 1,
    "SportVocabTests": 1,
    "PregameQuiet12578Tests": 1,
    "MacKeyboardSelection10878Tests": 1,
    "LiveActivityPushStart254ATests": 1,
    "FeaturedTournamentMatchTests": 1
   },
   "sets": [],
   "baseline_of": [
    "alone16479",
    "alone16500"
   ]
  }
 ]
}
SWEEP_JSON_END
cat > "$OUT/mac_run.py" <<'SWEEP_PY_END'
#!/usr/bin/env python3
"""Scratch only (throwaway branch, never merged). Builds one tree after the other on this disposable Mac,
runs the named test classes in it and prints what happened. A tree is current master joined with one pull
request and with nothing else, or plain master. No app file and no test is changed here; test files that
this job does not need are left out of the build."""
import base64, calendar, glob, json, os, re, shutil, signal, subprocess, sys, threading, time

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
ENV = {"TEST_RUNNER_BL_SAVE_RODEO_RENDERS_DIR": SHOTS} if CFG.get("pictures") else {}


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
    """Sends what a test has drawn through the log, in pieces: the only way out of this machine that can be read back."""
    if not os.path.isdir(SHOTS):
        return
    want = CFG.get("pictures") or []
    for name in sorted(os.listdir(SHOTS)):
        key = (label.split("-")[0], name)
        if not (name.endswith((".png", ".txt")) if want == "all" else name in want) or key in pictures.sent:
            continue
        pictures.sent.add(key)
        path = os.path.join(SHOTS, name)
        if name.endswith(".png") and os.path.getsize(path) >= 900000:
            small = path[:-4] + ".jpg"
            subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", path, "--out", small], capture_output=True)
            if os.path.exists(small):
                path, name = small, name[:-4] + ".jpg"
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


STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|\+00:00)$")


def shift_times(folder):
    """The made-up answers are some hours old. Their times of the last two days move, so that five minutes have gone by
    since they were given; what is older, a date alone and everything else stay as they are."""
    def move(v):
        if isinstance(v, dict):
            return {k: move(x) for k, x in v.items()}
        if isinstance(v, list):
            return [move(x) for x in v]
        if isinstance(v, str):
            m = STAMP.match(v)
            t = calendar.timegm(time.strptime(m[1], "%Y-%m-%dT%H:%M:%S")) if m else None
            if t is not None and abs(t - given) < 172800:
                count[0] += 1
                return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t + ahead)) + (m[2] or "") + m[3]
        elif isinstance(v, float) and abs(v - given) < 172800:
            count[0] += 1
            return v + ahead
        return v
    count = [0]
    for path in sorted(glob.glob(os.path.join(ROOT, folder, "*.json"))):
        doc = json.load(open(path))
        if "now" not in doc:
            say("TIMES of", os.path.basename(path), "stay: it does not say when it was given")
            continue
        given = calendar.timegm(time.strptime(doc["now"][:19], "%Y-%m-%dT%H:%M:%S"))
        ahead = int(time.time()) - 300 - given
        with open(path, "w") as f:
            json.dump(move(doc), f)
    say("TIMES moved in the made-up answers:", count[0], "at", clock())


def test_once(label, step, classes, limit, allow=300, times=1, env=None):
    log = os.path.join(OUT, "tests-%s.log" % label)
    t = time.time()
    if not step.get("mac"):
        wait_boot()
        switch_off(label)
        limit -= time.time() - t
    if step.get("shift"):
        shift_times(step["shift"])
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
