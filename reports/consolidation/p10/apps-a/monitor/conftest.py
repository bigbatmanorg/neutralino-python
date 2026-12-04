import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from harness import AppProc, Env, Xdo, Xvfb  # noqa: E402

SHOTS = Path(__file__).parent / "screenshots"


@pytest.fixture(scope="session")
def xvfb():
    x = Xvfb()
    yield x
    x.stop()


@pytest.fixture
def env(xvfb, tmp_path_factory):
    return Env(xvfb.display, tmp_path_factory.mktemp("home"))


@pytest.fixture
def xdo(env):
    return Xdo(env)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    setattr(item, "rep_" + call.when, outcome.get_result())


@pytest.fixture
def start_app(env, request):
    procs = []

    def start(script, *args, **extra):
        p = AppProc(env, Path(script), *args, **extra)
        procs.append(p)
        return p

    yield start
    failed = getattr(request.node, "rep_call", None) is not None and request.node.rep_call.failed
    for p in procs:
        if failed:  # keep the evidence: the app's stdout/stderr tail goes into the test report
            print(f"\n--- app log tail ({p.log.name}) ---\n{p.read_log()}")
        p.stop()
        left = [pid for pid in p.seen_children if Path(f"/proc/{pid}").exists()]
        assert not left, f"processes left behind: {left}"


@pytest.fixture
def shots():
    SHOTS.mkdir(exist_ok=True)
    return SHOTS
