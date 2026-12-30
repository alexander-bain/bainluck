"use client";

import type { ComponentType } from "react";
import dynamic from "next/dynamic";

/**
 * What each admin tab opens (#16556), by the name `adminScreenKey` gives it. Each
 * is loaded when its tab is opened, so six light pages did not become two heavy ones.
 *
 * The names in the comments put the built files under `app/admin/`, where a page's
 * own code goes. Without them they get a bare number, and the check that keeps our
 * working words off readers' pages (`shippedCopyBans`) takes them for readers' code.
 */
const loading = () => <p className="text-sm text-text-muted">Loading…</p>;

export const ADMIN_SCREENS: Record<string, ComponentType> = {
  "content/overview": dynamic(() => import(/* webpackChunkName: "app/admin/content-overview" */ "./OverviewView"), { loading }),
  "content/review/cards": dynamic(() => import(/* webpackChunkName: "app/admin/content-review-cards" */ "@/components/admin/discover/ReviewTab"), { loading }),
  "content/review/boost": dynamic(() => import(/* webpackChunkName: "app/admin/content-review-boost" */ "./BoostDemoteView"), { loading }),
  "content/review/pairs": dynamic(() => import(/* webpackChunkName: "app/admin/content-review-pairs" */ "./PairsView"), { loading }),
  "content/review/feature": dynamic(() => import(/* webpackChunkName: "app/admin/content-review-feature" */ "./WorthFeaturingView"), { loading }),
  "content/review/readers": dynamic(() => import(/* webpackChunkName: "app/admin/content-review-readers" */ "@/components/admin/discover/EngagementReviewTab"), { loading }),
  "content/daily-game": dynamic(() => import(/* webpackChunkName: "app/admin/content-daily-game" */ "./DailyGameView"), { loading }),
  "content/proposed": dynamic(() => import(/* webpackChunkName: "app/admin/content-proposed" */ "./ProposedChangesView"), { loading }),
  "content/coverage": dynamic(() => import(/* webpackChunkName: "app/admin/content-coverage" */ "./CoverageView"), { loading }),
  "content/card-preview/samples": dynamic(() => import(/* webpackChunkName: "app/admin/content-card-preview-samples" */ "./SampleCardsView"), { loading }),
  "content/card-preview/real-sets": dynamic(() => import(/* webpackChunkName: "app/admin/content-card-preview-real-sets" */ "./RealSetsView"), { loading }),
  "content/card-preview/containers": dynamic(() => import(/* webpackChunkName: "app/admin/content-card-preview-containers" */ "./ContainersView"), { loading }),
  "content/card-preview/groupings": dynamic(() => import(/* webpackChunkName: "app/admin/content-card-preview-groupings" */ "./GroupingsView"), { loading }),

  "data/matching": dynamic(() => import(/* webpackChunkName: "app/admin/data-matching" */ "./MatchingView"), { loading }),
  "data/sources/compare": dynamic(() => import(/* webpackChunkName: "app/admin/data-sources-compare" */ "./SourcesView"), { loading }),
  "data/sources/groups": dynamic(() => import(/* webpackChunkName: "app/admin/data-sources-groups" */ "./GroupAccuracyView"), { loading }),
  "data/team-duplicates": dynamic(() => import(/* webpackChunkName: "app/admin/data-team-duplicates" */ "./TeamDuplicatesView"), { loading }),
  "data/playoff-fixes": dynamic(() => import(/* webpackChunkName: "app/admin/data-playoff-fixes" */ "./PlayoffFixesView"), { loading }),
  "data/categories": dynamic(() => import(/* webpackChunkName: "app/admin/data-categories" */ "./CategoriesView"), { loading }),
};
