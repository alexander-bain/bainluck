"""Tests for rage-shake → GitHub Issues pipeline."""

from app.tasks.bug_report_github import (
    build_labels,
    compute_root_cause,
    compute_severity,
    format_issue_body,
    format_issue_title,
)


class TestComputeSeverity:
    def test_data_loss_is_p0(self):
        assert compute_severity("wrong data on Lakers game") == "P0"

    def test_crash_is_p1(self):
        assert compute_severity("app crash on event page") == "P1"

    def test_blank_screen_is_p1(self):
        assert compute_severity("blank screen after tapping") == "P1"

    def test_typo_is_p3(self):
        assert compute_severity("minor typo in header") == "P3"

    def test_generic_is_p2(self):
        assert compute_severity("something looks off") == "P2"

    def test_none_is_p2(self):
        assert compute_severity(None) == "P2"

    def test_empty_is_p2(self):
        assert compute_severity("") == "P2"


class TestComputeRootCause:
    def test_odds_issue(self):
        assert "aggregation" in compute_root_cause("odds show 150%").lower()

    def test_chart_issue(self):
        assert "chart" in compute_root_cause("chart axis is wrong").lower()

    def test_slow_loading(self):
        assert "performance" in compute_root_cause("page loads slowly").lower()

    def test_duplicate(self):
        assert "duplicate" in compute_root_cause("same game appears twice").lower()

    def test_source(self):
        assert "source" in compute_root_cause("kalshi data missing").lower()

    def test_layout(self):
        assert "layout" in compute_root_cause("text is cut off").lower()

    def test_default(self):
        assert "UI" in compute_root_cause("something weird")


class TestFormatIssueTitle:
    def test_non_admin_default_redacts_description_and_shows_metadata(self):
        title = format_issue_title(
            "The odds page is broken",
            category="ui",
            app_state={"current_page": "/futures/42"},
            report_id=12,
        )
        assert "The odds page is broken" not in title
        assert "rage shake (ui)" in title
        assert "on /futures (" in title
        assert "/futures/42" not in title
        assert "report #12" in title

    def test_admin_normal_description(self):
        title = format_issue_title("The odds page is broken", is_admin=True)
        assert title == "[Bug Report] The odds page is broken"

    def test_admin_long_description_truncated(self):
        long_desc = "a" * 100
        title = format_issue_title(long_desc, is_admin=True)
        assert len(title) <= 95
        assert title.endswith("...")
        assert title.startswith("[Bug Report]")

    def test_admin_no_description(self):
        assert "screenshot only" in format_issue_title(None, is_admin=True).lower()

    def test_admin_empty_description(self):
        assert "screenshot only" in format_issue_title("", is_admin=True).lower()

    def test_admin_whitespace_only(self):
        assert "screenshot only" in format_issue_title("   ", is_admin=True).lower()

    def test_admin_newlines_stripped(self):
        title = format_issue_title("line one\nline two", is_admin=True)
        assert "\n" not in title
        assert "line one line two" in title


class TestBuildLabels:
    def test_ios_category(self):
        labels = build_labels("ios", "P1")
        assert "bug-report" in labels
        assert "needs-agent" in labels
        assert "area:native" in labels
        assert "priority:p1" in labels

    def test_data_quality(self):
        labels = build_labels("data_quality", "P0")
        assert "area:data" in labels
        assert "priority:p0" in labels

    def test_performance(self):
        labels = build_labels("performance", "P2")
        assert "area:backend" in labels

    def test_unknown_category(self):
        """Q434 INVERTED THIS ASSERTION DELIBERATELY. It used to require that an
        unmapped category produce NO ``area:*`` label, which is precisely the
        un-routed card BOARD-TAXONOMY invariant 1 forbids and board lint counts. A
        rage shake is a report from a person looking at a screen, so an unmapped
        category routes to the surface rather than to nothing."""
        labels = build_labels("other", "P2")
        assert "bug-report" in labels
        assert "area:frontend" in labels

    def test_none_category(self):
        labels = build_labels(None, "P3")
        assert "bug-report" in labels
        assert "priority:p3" in labels


class TestFormatIssueBody:
    def test_body_contains_severity(self):
        body = format_issue_body(
            report_id=42,
            description="wrong data on page",
            category="data_quality",
            app_state={"platform": "iOS", "device_model": "iPhone 15 Pro"},
            has_screenshot=False,
        )
        assert "P0" in body

    def test_body_contains_category(self):
        body = format_issue_body(42, "test", "data_quality", None, False)
        assert "data_quality" in body

    def test_body_withholds_non_admin_description_and_keeps_admin_description(self):
        non_admin_body = format_issue_body(42, "odds are wrong", "ui", None, False)
        assert "odds are wrong" not in non_admin_body
        assert "Typed report words withheld (Ruling 760: A)" in non_admin_body

        admin_body = format_issue_body(42, "odds are wrong", "ui", None, False, is_admin=True)
        assert "odds are wrong" in admin_body

    def test_body_contains_device_context(self):
        body = format_issue_body(
            42, "bug", "ui",
            {"platform": "iOS", "device_model": "iPhone 15 Pro", "os_version": "18.4", "network": "WiFi"},
            False,
        )
        assert "iPhone 15 Pro" in body
        assert "iOS" in body
        assert "WiFi" in body

    def test_body_contains_user(self):
        body = format_issue_body(42, "bug", "ui", {"user_name": "casey"}, False)
        assert "| User | signed in |" in body
        assert "casey" not in body

    def test_body_anonymous_user(self):
        body = format_issue_body(42, "bug", "ui", {"platform": "web"}, False)
        assert "| User | not signed in |" in body
        assert "anonymous" not in body

    def test_body_has_screenshot_link(self):
        body = format_issue_body(42, "bug", "ui", None, True)
        assert "screenshot" in body.lower()
        assert "/admin/bug-reports" in body

    def test_body_no_screenshot_section_when_none(self):
        body = format_issue_body(42, "bug", "ui", None, False)
        assert "### Screenshot" not in body

    def test_body_has_admin_link(self):
        body = format_issue_body(42, "bug", "ui", None, False)
        assert "/admin/bug-reports" in body
        assert "rage shake" in body.lower()

    def test_body_empty_description(self):
        body = format_issue_body(42, None, "ui", None, False, is_admin=True)
        assert "(no description)" in body

    def test_body_empty_app_state(self):
        body = format_issue_body(42, "bug", "ui", None, False)
        assert "unknown" in body

    def test_body_contains_report_id(self):
        body = format_issue_body(99, "bug", "ui", None, False)
        assert "report #99" in body


class TestReporterProvenanceAndRouting:
    """#885: provenance labels + grain-of-salt routing."""

    def test_is_owner_email(self, monkeypatch):
        monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@example.com, owner@x.com")
        from app.tasks import bug_report_github as g
        assert g.is_owner_email("owner@example.com") is True
        assert g.is_owner_email("Owner@Example.com") is True   # case-insensitive
        assert g.is_owner_email("  owner@x.com ") is True       # trimmed
        assert g.is_owner_email("rando@gmail.com") is False
        assert g.is_owner_email(None) is False
        assert g.is_owner_email("") is False

    def test_is_owner_email_empty_config(self, monkeypatch):
        monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)
        from app.tasks import bug_report_github as g
        assert g.is_owner_email("anyone@x.com") is False

    def test_build_labels_provenance(self):
        from app.tasks.bug_report_github import build_labels
        assert "reporter:owner" in build_labels("ui", "P1", is_owner=True)
        assert "reporter:external" in build_labels("ui", "P1", is_owner=False)
        # default is external
        assert "reporter:external" in build_labels("ui", "P1")

    def test_routing_owner_always_files(self):
        from app.tasks.bug_report_github import should_file_individual_issue
        # owner files individual issues regardless of category
        assert should_file_individual_issue("feature_request", is_owner=True) is True
        assert should_file_individual_issue("ui", is_owner=True) is True

    def test_routing_external_bug_files_but_feature_request_does_not(self):
        from app.tasks.bug_report_github import should_file_individual_issue
        # external bugs are taken seriously -> filed
        assert should_file_individual_issue("ui", is_owner=False) is True
        assert should_file_individual_issue("data_quality", is_owner=False) is True
        assert should_file_individual_issue(None, is_owner=False) is True
        # external feature-request / product-misunderstanding -> grain of salt
        assert should_file_individual_issue("feature_request", is_owner=False) is False


class TestFingerprintDedupAndDigest:
    """#975 (#885 follow-up): cross-report fingerprint dedup + weekly digest."""

    def test_same_page_category_diagnosis_same_fingerprint(self):
        from app.tasks.bug_report_github import compute_fingerprint
        a = compute_fingerprint(
            {"current_page": "/discover"}, "ui", "the chart line is broken")
        b = compute_fingerprint(
            {"current_page": "/discover"}, "ui", "chart graph axis wrong")  # same root_cause
        # both map to "Chart rendering issue" on the same page+category
        assert a == b

    def test_different_diagnosis_different_fingerprint(self):
        from app.tasks.bug_report_github import compute_fingerprint
        # same page + category, DIFFERENT diagnosis -> must NOT collapse
        chart = compute_fingerprint({"current_page": "/x"}, "ui", "chart axis broken")
        perf = compute_fingerprint({"current_page": "/x"}, "ui", "page is slow to load")
        assert chart != perf

    def test_different_page_different_fingerprint(self):
        from app.tasks.bug_report_github import compute_fingerprint
        a = compute_fingerprint({"current_page": "/a"}, "ui", "chart broken")
        b = compute_fingerprint({"current_page": "/b"}, "ui", "chart broken")
        assert a != b

    def test_fingerprint_handles_missing_app_state(self):
        from app.tasks.bug_report_github import compute_fingerprint
        # must not throw on None app_state / current_tab fallback
        assert compute_fingerprint(None, None, None)
        assert compute_fingerprint({"current_tab": "feed"}, "ui", "x")

    def test_format_digest_body(self):
        from app.tasks.bug_report_github import format_digest_body
        body = format_digest_body(
            [
                {"id": 1, "page": "/discover", "description": "wish it had dark mode"},
                {"id": 2, "page": "/sports", "description": "add team filters"},
            ],
            "2026-06-24",
        )
        assert "#1" in body and "#2" in body
        assert "2026-06-24" in body
        assert "2 external" in body or "2 " in body
        assert "wish it had dark mode" not in body
        assert "add team filters" not in body

    def test_dedup_wiring_present(self):
        """The submit task must compute a fingerprint and comment-on-existing
        rather than always filing (guards the #975 dedup can't be dropped)."""
        import inspect
        import app.tasks as t
        src = inspect.getsource(t.create_github_issue_for_bug_report_task)
        assert "compute_fingerprint" in src
        assert "same_report_words" in src
        assert "comment_on_issue" in src
        assert "deduped_onto" in src


class TestOnlyTheSameReportSharesAnIssue15863:
    """Two different reports from one screen each open their own issue."""

    # Same screen, same category, and both get the default diagnosis, so the
    # fingerprint alone cannot tell them apart.
    _FIRST = "The wave button does nothing after a long press"
    _DIFFERENT = "Please move the settings gear to the top corner"
    _SAME_AGAIN = "Wave button does nothing after a long press!"

    def _file_after(self, monkeypatch, *, prior_text, prior_status, new_text):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        import app.tasks as tasks_mod
        from app.tasks import base as tasks_base
        from app.tasks import bug_report_github as gh

        def _row(report_id, text, status, ref):
            return SimpleNamespace(
                id=report_id,
                user_id=None,
                user_email=None,
                session_id=None,
                description=text,
                screenshot_base64=None,
                app_state={"current_page": "Made Up Tab", "platform": "iOS"},
                category="ios",
                status=status,
                backlog_ref=ref,
            )

        prior = _row(701, prior_text, prior_status, "#4001")
        report = _row(702, new_text, "new", None)

        class _FakeDB:
            async def get(self, _model, report_id):
                return report if report_id == 702 else None

            async def execute(self, stmt):
                rows = [prior] if stmt.is_select else []
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

        @asynccontextmanager
        async def _fake_session():
            yield _FakeDB()

        async def _no_mail(*_a, **_k):
            return False

        created, comments = [], []
        monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
        monkeypatch.setattr(
            gh, "create_github_issue", lambda *a, **k: created.append(a) or (4002, "I_node")
        )
        monkeypatch.setattr(gh, "add_to_project_board", lambda _node: None)
        monkeypatch.setattr(
            gh, "comment_on_issue", lambda number, body: comments.append((number, body))
        )
        monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", _no_mail)
        monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)
        # The two reports really do share the old fingerprint.
        assert gh.compute_fingerprint(
            prior.app_state, prior.category, prior.description
        ) == gh.compute_fingerprint(report.app_state, report.category, report.description)
        result = tasks_mod.create_github_issue_for_bug_report_task.run(702)
        return result, created, comments

    def test_different_words_file_their_own_issue(self, monkeypatch):
        result, created, comments = self._file_after(
            monkeypatch, prior_text=self._FIRST, prior_status="new", new_text=self._DIFFERENT
        )
        assert result == {"issue_number": 4002, "report_id": 702}
        assert len(created) == 1
        assert comments == []

    def test_one_changed_word_that_names_another_thing_files_its_own_issue(self, monkeypatch):
        result, created, comments = self._file_after(
            monkeypatch,
            prior_text="The save button does nothing when I tap it",
            prior_status="new",
            new_text="The share button does nothing when I tap it",
        )
        assert result == {"issue_number": 4002, "report_id": 702}
        assert len(created) == 1
        assert comments == []

    def test_nearly_the_same_words_share_one_issue(self, monkeypatch):
        result, created, comments = self._file_after(
            monkeypatch, prior_text=self._FIRST, prior_status="new", new_text=self._SAME_AGAIN
        )
        assert result["deduped_onto"] == "#4001"
        assert created == []
        assert [number for number, _body in comments] == [4001]
        # The issue is public: neither report's words are copied into the comment.
        assert "button" not in comments[0][1].lower()

    def test_a_fault_that_comes_back_opens_a_new_issue(self, monkeypatch):
        for finished in ("fixed", "actioned"):
            with monkeypatch.context() as patch:
                result, created, comments = self._file_after(
                    patch, prior_text=self._FIRST, prior_status=finished, new_text=self._SAME_AGAIN
                )
            assert result == {"issue_number": 4002, "report_id": 702}
            assert len(created) == 1
            assert comments == []

    def test_same_report_words(self):
        from app.tasks.bug_report_github import same_report_words

        assert same_report_words(self._FIRST, self._SAME_AGAIN)
        assert same_report_words(self._SAME_AGAIN, self._FIRST)
        assert not same_report_words(self._FIRST, self._DIFFERENT)
        # Sharing the screen's own words is not enough.
        assert not same_report_words("chart wrong colours on tab", "chart missing labels on tab")
        # The same words in another order, or with one more detail, are one report.
        assert same_report_words(self._FIRST, "After a long press the wave button does nothing")
        assert same_report_words(self._FIRST, self._FIRST + " on the home page")
        # Each says something the other does not: another thing, number, moment or answer.
        for one, other in (
            ("The save button does nothing when I tap it", "The share button does nothing when I tap it"),
            ("Question 3 shows the wrong answer", "Question 4 shows the wrong answer"),
            ("The app closes before the final score", "The app closes after the final score"),
            ("The chart loads on the game page", "The chart never loads on the game page"),
            ("The save button works", "The save button doesn't work"),
        ):
            assert not same_report_words(one, other), (one, other)
            assert not same_report_words(other, one), (other, one)
        # Too short to compare, or no words at all: never folded together.
        assert not same_report_words("Broken", "Broken")
        assert not same_report_words(None, None)
        assert not same_report_words("", self._FIRST)


class TestAddToProjectBoard:
    """#13274: GitHub GraphQL HTTP 200 null-data responses must not raise AttributeError."""

    def test_null_add_mutation_and_errors_logs_graphql_message_without_raising(self, monkeypatch, caplog):
        import logging
        from app.tasks import bug_report_github as gh

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "data": {"addProjectV2ItemById": None},
                    "errors": [{"message": "Resource not accessible by personal access token"}],
                }

        status_calls = []
        monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
        monkeypatch.setattr(gh.httpx, "post", lambda *a, **k: _Resp())
        monkeypatch.setattr(gh, "_set_project_status", lambda item_id: status_calls.append(item_id))

        with caplog.at_level(logging.WARNING, logger="app.tasks.bug_report_github"):
            gh.add_to_project_board("I_node_238")

        assert status_calls == []
        assert any(
            "Resource not accessible by personal access token" in r.getMessage()
            for r in caplog.records
        )

    def test_null_data_root_does_not_raise_attribute_error(self, monkeypatch, caplog):
        import logging
        from app.tasks import bug_report_github as gh

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"data": None, "errors": [{"message": "Could not resolve to a ProjectV2"}]}

        status_calls = []
        monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
        monkeypatch.setattr(gh.httpx, "post", lambda *a, **k: _Resp())
        monkeypatch.setattr(gh, "_set_project_status", lambda item_id: status_calls.append(item_id))

        with caplog.at_level(logging.WARNING, logger="app.tasks.bug_report_github"):
            gh.add_to_project_board("I_node_238")

        assert status_calls == []
        assert any("Could not resolve to a ProjectV2" in r.getMessage() for r in caplog.records)

    def test_valid_item_id_sets_inbox_status(self, monkeypatch):
        from app.tasks import bug_report_github as gh

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"data": {"addProjectV2ItemById": {"item": {"id": "PVTI_abc"}}}}

        status_calls = []
        monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
        monkeypatch.setattr(gh.httpx, "post", lambda *a, **k: _Resp())
        monkeypatch.setattr(gh, "_set_project_status", lambda item_id: status_calls.append(item_id))

        gh.add_to_project_board("I_node_238")
        assert status_calls == ["PVTI_abc"]

    def test_set_project_status_logs_graphql_errors(self, monkeypatch, caplog):
        import logging
        from app.tasks import bug_report_github as gh

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"data": {"updateProjectV2ItemFieldValue": None}, "errors": [{"message": "Field option invalid"}]}

        monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
        monkeypatch.setattr(gh.httpx, "post", lambda *a, **k: _Resp())

        with caplog.at_level(logging.WARNING, logger="app.tasks.bug_report_github"):
            gh._set_project_status("PVTI_abc")

        assert any("Field option invalid" in r.getMessage() for r in caplog.records)


class TestPrivateOnlyBoardNameReports15010:
    def test_is_private_only_bug_report_predicate(self):
        from app.utils.bug_report_privacy import is_private_only_bug_report

        assert is_private_only_bug_report({"kind": "guess_board_name_report"}) is True
        assert is_private_only_bug_report({"kind": " guess_board_name_report "}) is True
        assert is_private_only_bug_report({"kind": "other"}) is False
        assert is_private_only_bug_report({}) is False
        assert is_private_only_bug_report(None) is False

    def test_create_github_issue_task_skips_board_name_report_even_for_owner(
        self, monkeypatch
    ):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        import app.tasks as tasks_mod
        from app.tasks import base as tasks_base
        from app.tasks import bug_report_github as gh

        report = SimpleNamespace(
            id=901,
            backlog_ref=None,
            description="Reported board name",
            screenshot_base64=None,
            user_email="owner@example.com",
            category="other",
            app_state={
                "kind": "guess_board_name_report",
                "day": "2025-01-15",
                "board": "group",
                "group_code": "SECRET12",
                "entry_id": 42,
            },
        )

        class _FakeDB:
            async def get(self, _model, report_id):
                return report if report_id == 901 else None

        @asynccontextmanager
        async def _fake_session():
            yield _FakeDB()

        created = []
        commented = []
        monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
        monkeypatch.setattr(gh, "is_owner_email", lambda _email: True)
        monkeypatch.setattr(
            gh,
            "create_github_issue",
            lambda *a, **k: created.append((a, k)) or (99999, "I_node"),
        )
        monkeypatch.setattr(
            gh, "comment_on_issue", lambda *a, **k: commented.append((a, k))
        )
        monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

        result = tasks_mod.create_github_issue_for_bug_report_task.run(901)

        assert result == {
            "skipped_private_only": True,
            "report_id": 901,
            "kind": "guess_board_name_report",
        }
        assert created == []
        assert commented == []

    def test_digest_task_skips_private_board_name_report(self, monkeypatch):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        import app.tasks as tasks_mod
        from app.tasks import base as tasks_base
        from app.tasks import bug_report_github as gh

        private_row = SimpleNamespace(
            id=902,
            description="Reported board name",
            user_email=None,
            category="feature_request",
            app_state={
                "kind": "guess_board_name_report",
                "day": "2025-01-15",
                "board": "group",
                "group_code": "SECRET12",
                "entry_id": 43,
            },
        )

        class _FakeScalars:
            def all(self):
                return [private_row]

        class _FakeResult:
            def scalars(self):
                return _FakeScalars()

        class _FakeDB:
            async def execute(self, _stmt):
                return _FakeResult()

        @asynccontextmanager
        async def _fake_session():
            yield _FakeDB()

        created = []
        monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
        monkeypatch.setattr(gh, "is_owner_email", lambda _email: False)
        monkeypatch.setattr(
            gh,
            "create_github_issue",
            lambda *a, **k: created.append((a, k)) or (99999, "I_node"),
        )
        monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

        result = tasks_mod.digest_external_feature_requests_task.run()

        assert result == {"digested": 0}
        assert created == []
