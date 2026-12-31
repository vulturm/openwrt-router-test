"""pytest wiring: the device fixture, the settings, and a results table people can read.

Each test module is one suite (its docstring is the suite's title) and each test's
docstring is the line shown for it. A test explains itself with `report.note(...)`
(shown beside a pass) or `report.warn(...)` (a pass that deserves a look).
"""

import os
import shutil
import subprocess
import tempfile
import time
import warnings

import pytest
import testinfra

from devtest import config, guard, load
from devtest.device import Device

SSH_OPTIONS = "-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o LogLevel=ERROR"
IPERF_PORT = 5299
COLOURS = {"PASS": "green", "WARN": "yellow", "FAIL": "red", "SKIP": "white"}


def pytest_addoption(parser):
    group = parser.getgroup("devtest")
    group.addoption("--device", default=None,
                    help="the device to check, as user@address; empty: `host` of the settings")
    group.addoption("--soak-minutes", type=int, default=30, help="how long `make soak` watches memory")


# -- fixtures --------------------------------------------------------------------

@pytest.fixture(scope="session")
def settings():
    return config.load()


@pytest.fixture(scope="session")
def device(request):
    """The device under test, connected on first use so the selftests need none."""
    cfg = request.config
    if DEVICE_KEY not in cfg.stash:
        cfg.stash[DEVICE_KEY] = connect(target(cfg))
    return cfg.stash[DEVICE_KEY]


@pytest.fixture(scope="module", autouse=True)
def guarded(request):
    """Keep a guard on the device while a module runs that can cut it off."""
    marks = {mark.name for mark in request.node.iter_markers()}
    crashes = marks & {"crash", "nss_crash", "stress"}
    if not crashes and not marks & {"active", "load", "latency", "wds"}:
        yield
        return
    device, settings = request.getfixturevalue("device"), request.getfixturevalue("settings")
    if not crashes and not device.reached_over_wifi():
        yield
        return
    boot_before = device.boot_id()
    guard.start(device, settings["gateway"] or device.default_gateway(), "the active checks")
    yield
    why = guard.stop(device, boot_before)
    if why and not crashes:  # a crash test has said so itself
        pytest.fail(why)


@pytest.fixture(scope="session")
def client_load(device, settings):
    """Runs the load from the Wi-Fi client; returns how many connections the NSS was offered and refused meanwhile."""
    client = settings["client"]
    if not client:
        pytest.skip("no Wi-Fi client named (client)")
    if not device.nss_debugfs or not device.has(f"{device.nss_debugfs}/flows"):
        pytest.skip("no NSS flow table")

    def refused():
        return sum(n for name, n in device.nss_flow_counters().items() if name.endswith((" firmware", " full")))

    mac = settings["client_mac"].lower()

    def wait_for_client():
        deadline = time.monotonic() + settings["client_wait_s"]
        while mac and device.client_connected_s(mac) is None:
            if time.monotonic() > deadline:
                pytest.skip(f"the client {mac} is not on this device")
            time.sleep(5)

    def require_client_stayed(seconds):
        if mac and (device.client_connected_s(mac) or 0) < seconds:
            pytest.skip(f"the client {mac} left this device during the load")

    def run():
        wait_for_client()
        started = time.monotonic()
        pushed_before, refused_before = device.nss_connections_pushed(), refused()
        bytes_before = device.station_rx_bytes()
        try:
            uploads, succeeded = load.upload_from(client, settings["load_url"], settings["load_seconds"])
        except load.LoadError as error:
            pytest.skip(str(error))
        require_client_stayed(int(time.monotonic() - started))
        return {"uploads": uploads, "succeeded": succeeded,
                "offered": device.nss_connections_pushed() - pushed_before,
                "received_mb": (device.station_rx_bytes() - bytes_before) // 1000000,
                "refused": refused() - refused_before}
    return run


@pytest.fixture(scope="module")
def iperf_server():
    """The port of an iperf3 server on this machine for the device to send to, or None when there can be none."""
    if not shutil.which("iperf3"):
        yield None
        return
    server = subprocess.Popen(["iperf3", "-s", "-p", str(IPERF_PORT)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    if server.poll() is not None:
        warnings.warn(f"iperf3 cannot listen on port {IPERF_PORT} of this machine: is another test running?")
        yield None
        return
    try:
        yield IPERF_PORT
    finally:
        server.terminate()
        server.wait(timeout=5)


@pytest.fixture(scope="session")
def connect_to():
    """Connects to another device than the one under test; its connections close with the run."""
    others = []

    def open_connection(target):
        others.append(connect(target))
        return others[-1]
    yield open_connection
    for other in others:
        disconnect(other)


class Report:
    def __init__(self, item):
        self.item = item

    def note(self, text):
        self.item.stash.setdefault(NOTES_KEY, []).append(str(text))

    def warn(self, text):
        self.item.stash.setdefault(WARNINGS_KEY, []).append(str(text))


@pytest.fixture
def report(request):
    return Report(request.node)


DEVICE_KEY = pytest.StashKey[Device]()
NOTES_KEY = pytest.StashKey[list]()
WARNINGS_KEY = pytest.StashKey[list]()
RESULTS_KEY = pytest.StashKey[list]()


# -- connecting once, before any test ---------------------------------------------

def pytest_configure(config):
    config.stash[RESULTS_KEY] = []


def target(cfg):
    """The device to check: --device, else `host` of the settings."""
    named = cfg.getoption("--device") or config.load()["host"]
    if not named:
        pytest.exit("name the router to check: HOST=root@192.0.2.10, or host in devtest.local.toml", returncode=2)
    return named


def connect(target):
    """One SSH connection to the device, or a plain-words exit when there is none."""
    if not target:
        pytest.exit("say which device: make test HOST=root@192.0.2.10", returncode=2)
    # Every command rides one SSH connection: testinfra multiplexes only when
    # given a ControlPath, and without it each command was a new login (200 ms).
    control_dir = tempfile.mkdtemp(prefix="devtest-ssh-")
    host = testinfra.get_host(f"ssh://{target}", ssh_extra_args=SSH_OPTIONS, controlpersist=300,
                              controlpath=os.path.join(control_dir, "socket"))
    host.control_dir = control_dir
    why = login_problem(host)
    if why:
        pytest.exit(f"cannot log in to {target} over SSH: {why}\n"
                    "Is it up, and does this machine hold a key it accepts? (ssh-copy-id, or ssh -A from one that does)",
                    returncode=2)
    device = Device(host)
    device.target = target
    return device


def login_problem(host):
    """None when a command runs on the host, else what SSH said."""
    try:
        result = host.run("true")
    except RuntimeError as error:
        # testinfra raises when ssh itself fails (exit code 255).
        result = error.args[0] if error.args else None
    if result is not None and result.rc == 0:
        return None
    said = getattr(result, "stderr", "").strip()
    return said or "no answer"


def pytest_sessionstart(session):
    """Connect before the run when a device is named, so the header can describe it."""
    cfg = session.config
    if cfg.getoption("--device") is not None and not cfg.option.collectonly:
        cfg.stash[DEVICE_KEY] = connect(target(cfg))


def pytest_unconfigure(config):
    disconnect(config.stash.get(DEVICE_KEY, None))


def disconnect(device):
    """Close the shared SSH connection and remove its socket."""
    control_dir = getattr(device and device.host, "control_dir", None)
    if control_dir:
        subprocess.run(["ssh", "-o", f"ControlPath={control_dir}/socket", "-O", "exit", "devtest"],
                       capture_output=True, timeout=10)
        shutil.rmtree(control_dir, ignore_errors=True)


def pytest_report_header(config):
    device = config.stash.get(DEVICE_KEY, None)
    if device is None:
        return None
    up = device.uptime_s()
    return (f"device: {device.hostname} ({device.target}), {device.revision}, "
            f"kernel {device.kernel}, up {up // 3600} h {up % 3600 // 60} min")


# -- turning reports into the results table ---------------------------------------

def _first_line(doc, fallback):
    return (doc or "").strip().splitlines()[0] if (doc or "").strip() else fallback


def _failure_reason(report):
    crash = getattr(report.longrepr, "reprcrash", None)
    text = crash.message if crash else str(report.longrepr)
    for prefix in ("AssertionError: ", "devtest.device.DeviceReadError: ", "Failed: "):
        text = text.removeprefix(prefix)
    return text.splitlines()[0] if text else "failed"


def _verdict(report, item):
    """(verdict, detail) of a finished phase, or None for a phase that shows nothing."""
    if report.when == "call" and report.passed:
        warnings = item.stash.get(WARNINGS_KEY, [])
        return ("WARN", "; ".join(warnings)) if warnings else ("PASS", "; ".join(item.stash.get(NOTES_KEY, [])))
    if report.skipped and report.when in ("setup", "call"):
        return "SKIP", str(report.longrepr[2]).removeprefix("Skipped: ")
    if report.failed:
        return "FAIL", _failure_reason(report)
    return None


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    verdict = _verdict(report, item)
    if verdict:
        item.config.stash[RESULTS_KEY].append((_first_line(item.module.__doc__, item.module.__name__),
                                               *verdict, _first_line(item.function.__doc__, item.name)))
    return report


@pytest.hookimpl(trylast=True)
def pytest_terminal_summary(terminalreporter, config):
    results = config.stash.get(RESULTS_KEY, [])
    if not results:
        return
    tw, suite = terminalreporter, None
    tw.section("results", sep="=")
    for name, verdict, detail, title in results:
        if name != suite:
            tw.write_line("")
            tw.write_line(name, bold=True)
            suite = name
        tw.write(f"  {verdict:<4}  ", **{COLOURS[verdict]: True, "bold": True})
        tw.write_line(f"{title:<54} {detail}")
