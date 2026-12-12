"""Emit test start/finish markers for GitHub Actions runs using pytest-xdist."""


def pytest_runtest_logstart(nodeid, location):
    print(f"TEST_START {nodeid}", flush=True)


def pytest_runtest_logfinish(nodeid, location):
    print(f"TEST_FINISH {nodeid}", flush=True)
