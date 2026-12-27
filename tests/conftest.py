from pathlib import Path

import pytest

from tests.network_guard import install_no_network


def pytest_configure():
    # Keep test artifacts inside the checkout, including on restricted Windows hosts.
    (Path(__file__).resolve().parents[1] / ".artifacts").mkdir(exist_ok=True)


@pytest.fixture
def no_network(monkeypatch):
    """The offline guard of tests/network_guard.py; fails the test if it refused anything."""
    attempts = install_no_network(monkeypatch)
    yield attempts
    assert attempts == []


@pytest.fixture(autouse=True)
def no_real_discovery(monkeypatch):
    """No test reaches the real discovery engine: its mDNS socket sends UDP datagrams,
    which the connect-based offline guard does not see. A test opts in with a ``FakeEngine``
    (tests/discovery_support.py). The process-wide run guard starts fresh for every test."""
    from tests.discovery_support import refusing_engine
    from wled_mcp import discovery_tools

    monkeypatch.setattr(discovery_tools, "run_engine", refusing_engine)
    discovery_tools.GUARD.reset()


@pytest.fixture(autouse=True)
def no_real_name_resolution(monkeypatch):
    """No discovery run asks the OS resolver: inventory host names stay unresolved unless a
    test passes its own resolver (or replaces this one)."""
    from wled_mcp import discovery_engine

    monkeypatch.setattr(discovery_engine, "resolve_ipv4", lambda host: [])


@pytest.fixture(autouse=True)
def no_real_enrollment_read(monkeypatch):
    """No test reaches the network through ``wled_add_device``: a test opts in with the
    scripted fake of tests/enroll_support.py."""
    from tests.enroll_support import refusing_fetch
    from wled_mcp import enroll_tools

    monkeypatch.setattr(enroll_tools, "fetch_info", refusing_fetch)


@pytest.fixture(autouse=True)
def isolated_user_directories(tmp_path_factory, monkeypatch):
    """A start without an inventory file creates a per-user default data directory
    (docs/contract/address-start.md, ADDR-07): no test, in process or through the installed
    console (which inherits this environment), may create it in the real home.

    Side effect: with ``HOME`` redirected, a test that runs ``git`` (for example the temporary
    repositories of tests/test_private_identifiers.py) no longer sees the developer's
    ``~/.gitconfig``. That is intended (identity, hooks and templates of the host cannot leak
    into a test), but a test needing a git user must set one itself."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)


@pytest.fixture
def anyio_backend():
    """Run every anyio test on asyncio only (shared by all test modules)."""
    return "asyncio"
