"""Exercise the actual end-of-file guard in a separate pytest process."""

import os
import site
from pathlib import Path

import pytest

pytest_plugins = ("pytester",)


@pytest.fixture
def guard_suite(pytester, monkeypatch):
    backend = Path(__file__).resolve().parents[1]
    imports = [str(backend)]
    # Pytester uses an isolated home. Preserve Python's user-installed packages
    # when this interpreter is running the suite outside a virtual environment.
    if site.ENABLE_USER_SITE:
        imports.append(site.getusersitepackages())
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(imports))
    pytester.makeconftest(Path(__file__).with_name("conftest.py").read_text())
    return pytester


@pytest.mark.parametrize(
    ("leak", "message"),
    [
        (
            "asyncio.set_event_loop(asyncio.new_event_loop())",
            "an installed event loop still open",
        ),
        (
            "base._test_engine = base._get_task_engine()",
            "app.tasks.base._test_engine still holds a task engine",
        ),
        (
            "base._get_task_engine = cache(base._get_task_engine)\n"
            "    base._get_task_engine()",
            "app.tasks.base._get_task_engine still has cached engines",
        ),
    ],
)
def test_leak_fails_the_file_that_left_it(guard_suite, leak, message):
    guard_suite.makepyfile(
        test_a_leak=f"""
import asyncio
from functools import cache
import pytest
from app.tasks import base

@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    {leak}

def test_runs():
    pass
""",
        test_b_inherits_state="def test_unrelated(): pass",
    )

    result = guard_suite.runpytest_subprocess("-q")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(
        [f"*Shared async state leaked by test_a_leak.py: {message}*"]
    )


def test_module_fixture_can_clean_up_before_the_check(guard_suite):
    guard_suite.makepyfile(test_clean="""
import asyncio
import pytest
from app.tasks import base

@pytest.fixture(scope="module", autouse=True)
def cleanup():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    base._test_engine = base._get_task_engine()
    yield
    loop.run_until_complete(base._test_engine.dispose())
    del base._test_engine
    asyncio.set_event_loop(None)
    loop.close()

def test_runs():
    assert asyncio.get_event_loop().is_running() is False
    assert base._test_engine is not None
""")

    result = guard_suite.runpytest_subprocess("-q")
    assert result.ret == pytest.ExitCode.OK
    result.assert_outcomes(passed=1)
