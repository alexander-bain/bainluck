# Issue #16968 — Paid 5-Card Result Flow Evidence & Call 381 Tables

Measured on `origin/master` (`50119b523b`) using tracked-file `git grep -n -F <symbol> -- <scope>` (`matches / files`).

Zero app runtime code changes were made in this archive. All captures use strictly synthetic examples with personal results and live card copy redacted, and include the 50px privacy bar with the `OK` button visible inside the viewport.

## Measured Call 381 Tables (`50119b523b`)

### `#16920` (`3f7536d9f7`), `#16932`, `#16933`

| Symbol | Scope | Matches / Files | Notes |
| --- | --- | --- | --- |
| `GuessPageClient` | `frontend/` | `77 / 35` | `0` backend / iOS |
| `useDailyGame` | `frontend/` | `18 / 12` | `0` backend / iOS |
| `FiveCardResult` | `frontend/` | `2 / 2` | `0` backend / iOS |
| `FiveCardShare` | `frontend/` | `3 / 2` | `0` backend / iOS |
| `fiveCardInvite` | `frontend/` + `backend/app` | `14 / 9` | `frontend/ 13/8`, `backend/app 1/1` |
| `guess_funnel` | `backend/app` | `18 / 7` | Tracked app files |
| `guess_funnel` | `backend/tests` | `131 / 6` | `4` server tests at `#16920` merge time |

### Comment Follow-Ups (`#16952`, `#16986`, `#16974`, `#16978`, `#16977`, `#16984`)

| PR(s) | Symbol | Scope | Matches / Files | Notes |
| --- | --- | --- | --- | --- |
| `#16952`, `#16986` | `CardOneSplit` | `frontend/` | `5 / 3` | Web only |
| `#16952`, `#16986` | `CardFace` | `frontend/` | `47 / 10` | `ios/ 16/9` separate implementation |
| `#16952`, `#16986` | `DailyCard` | `frontend/` | `13 / 10` | `ios/ 18/7` separate implementation |
| `#16952`, `#16986` | `FirstScreenHero` | `frontend/` | `12 / 7` | `backend/tests 1/1` |
| `#16952`, `#16986` | `hasTwoAnswers` | `frontend/` | `7 / 3` | Web only |
| `#16952`, `#16986` | `CARD_ONE_VERSIONS` | `frontend/` | `19 / 3` | Web only |
| `#16986` | `shortQuestion` | `frontend/` | `3 / 3` | Web only (`0` backend / iOS) |
| `#16974` | `load_daily_lead_questions` | `backend/app` / `backend/tests` | `3 / 2` · `8 / 4` | `0` web / iOS |
| `#16974` | `lead_question_refusal` | `backend/app` / `backend/tests` | `5 / 3` · `2 / 1` | `0` web / iOS |
| `#16974` | `markets_held_for_other_days` | `backend/app` / `backend/tests` | `3 / 2` · `3 / 1` | `0` web / iOS |
| `#16974` | `lead_card_for_writer` | `backend/app` / `backend/tests` | `6 / 3` · `1 / 1` | `0` web / iOS |
| `#16974` | `lead_question_market_ids` | `backend/app` / `backend/tests` | `7 / 3` · `1 / 1` | `0` web / iOS |
| `#16978` | `FiveCardShare` | `frontend/` | `3 / 2` | Two-line invite check |
| `#16977`, `#16984` | `AdOpenerCard` | `frontend/` | `5 / 4` | Web only |
| `#16977`, `#16984` | `adOpenerFrom` | `frontend/` | `5 / 3` | Web only |
| `#16977`, `#16984` | `guess_ad_openers` | `backend/app` / `backend/tests` | `4 / 3` · `2 / 1` | `0` web / iOS |
| `#16977`, `#16984` | `ad_openers` | `backend/app` / `backend/tests` | `8 / 4` · `5 / 1` | `0` web / iOS |

## Synthetic Phone Captures

- Share action, alternate choice, friend flow & consent banner (`#16920`, `#16932`, `#16933`, redacted):
  - [`16920-share-action-375x553.png`](16920-share-action-375x553.png) (`375 × 553`, initial)
  - [`16920-share-action-scrolled-375x553.png`](16920-share-action-scrolled-375x553.png) (`375 × 553`, scrolled)
  - [`16920-share-action-390x844.png`](16920-share-action-390x844.png) (`390 × 844`)
  - [`16932-selection-before-360x540.png`](16932-selection-before-360x540.png) (`360 × 540`, before selection change)
  - [`16932-selection-after-360x540.png`](16932-selection-after-360x540.png) (`360 × 540`, after selection change)
- Paid opening split layout with 50px privacy bar (`#16952`, `#16986`):
  - [`16952-paid-opener-split-375x553.png`](16952-paid-opener-split-375x553.png) (`375 × 553`)
  - [`16952-paid-opener-split-390x844.png`](16952-paid-opener-split-390x844.png) (`390 × 844`)
- Two-line Messages invite bubble (`#16978`):
  - [`16978-two-line-invite-375x553.png`](16978-two-line-invite-375x553.png) (`375 × 553`)
  - [`16978-two-line-invite-390x844.png`](16978-two-line-invite-390x844.png) (`390 × 844`)
- Opaque-ID ad opener card with sticky play button & 50px privacy bar (`#16977`, `#16984`, `#16974`):
  - [`16977-ad-opener-375x553.png`](16977-ad-opener-375x553.png) (`375 × 553`)
  - [`16977-ad-opener-390x844.png`](16977-ad-opener-390x844.png) (`390 × 844`)
