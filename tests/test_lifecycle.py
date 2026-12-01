"""Acceptance checks for the local lab contract, using real isolated CLI children."""

import json
import concurrent.futures
import os
from pathlib import Path
import shutil
import subprocess
import sys

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[1]


def invoke(tmp_path: Path, *args: str, source: Path = ROOT) -> tuple[subprocess.CompletedProcess, dict]:
    """Run offline with a network-denying startup hook and isolated temp directories."""
    hook = tmp_path / "sitecustomize.py"
    hook.write_text(
        "import socket\n"
        "original_connect = socket.socket.connect\n"
        "def guarded(self, address):\n"
        "    if address[0] not in ('127.0.0.1', '::1'):\n"
        "        raise RuntimeError('External network disabled by test')\n"
        "    return original_connect(self, address)\n"
        "socket.socket.connect = guarded\n",
        encoding="utf-8",
    )
    env = os.environ | {
        "PYTHONPATH": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1",
        "OTEL_SDK_DISABLED": "true", "DO_NOT_TRACK": "1",
        "TEMP": str(tmp_path), "TMP": str(tmp_path),
        "PRIVATE_TEST_SECRET": "secret-must-never-appear",
    }
    outcome = subprocess.run(
        [sys.executable, "-B", str(source / "audit.py"), *args],
        cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=45,
    )
    assert outcome.stderr == ""
    assert "secret-must-never-appear" not in outcome.stdout
    assert str(ROOT) not in outcome.stdout
    assert str(tmp_path) not in outcome.stdout
    assert "Traceback" not in outcome.stdout
    trace = json.loads(outcome.stdout)
    return outcome, trace


def assert_cleaned(trace: dict) -> None:
    """Check OS state independently of the trace's own cleanup claim."""
    cleanup = trace["cleanup"]
    assert cleanup is not None
    assert cleanup["reaped"] is True
    assert cleanup["recovered"] is False
    assert not psutil.pid_exists(cleanup["pid"])
    assert trace["stages"][-1] == "cleanup_completed"


@pytest.mark.parametrize(
    ("scenario", "status", "exit_code"),
    [("success", "success", 0), ("slow", "timeout", 1),
     ("disconnect", "disconnected", 1), ("exception", "error", 1)],
)
def test_scenario_reports_outcome_and_leaves_no_live_fixture(tmp_path: Path, scenario: str, status: str, exit_code: int) -> None:
    """The lab requires real stdio lifecycle outcomes and cleanup on every path."""
    outcome, trace = invoke(tmp_path, "--scenario", scenario, "--deadline", "0.5")
    assert outcome.returncode == exit_code
    assert trace["status"] == status
    assert trace["scenario"] == scenario
    assert trace["stages"][:2] == ["spawned", "initialized"]
    assert 10 < len(trace["diagnostic"]) < 150
    if scenario == "success":
        assert trace["stages"] == ["spawned", "initialized", "operation_started", "operation_completed", "cleanup_completed"]
    elif scenario in ("slow", "exception"):
        assert "operation_started" in trace["stages"]
        assert "operation_completed" not in trace["stages"]
    assert_cleaned(trace)


@pytest.mark.parametrize("args", [
    ["--scenario", "private/unknown"], ["--deadline", "nan"],
    ["--deadline", "0"], ["--command", "secret-must-never-appear"],
])
def test_invalid_arguments_produce_bounded_json_without_a_child(tmp_path: Path, args: list[str]) -> None:
    """Invalid CLI inputs are controlled errors and cannot select executable code."""
    outcome, trace = invoke(tmp_path, *args)
    assert outcome.returncode == 1
    assert trace["status"] == "error"
    assert trace["cleanup"] is None
    assert trace["stages"] == []
    assert "private/unknown" not in outcome.stdout


def test_status_mapping_mutation_is_detected(tmp_path: Path) -> None:
    """A changed timeout mapping must fail the same observable outcome assertion."""
    mutant = tmp_path / "mutant"
    mutant.mkdir()
    code = (ROOT / "audit.py").read_text(encoding="utf-8")
    assert 'return "timeout"' in code
    (mutant / "audit.py").write_text(code.replace('return "timeout"', 'return "disconnected"'), encoding="utf-8")
    shutil.copyfile(ROOT / "fixture_server.py", mutant / "fixture_server.py")
    _, trace = invoke(tmp_path, "--scenario", "slow", source=mutant)
    with pytest.raises(AssertionError):
        assert trace["status"] == "timeout"
    assert_cleaned(trace)


def test_removed_teardown_is_detected_and_survivor_is_reaped(tmp_path: Path) -> None:
    """Hold a real fixture open to show the independent cleanup assertion catches a leak."""
    mutant = tmp_path / "mutant"
    mutant.mkdir()
    code = (ROOT / "audit.py").read_text(encoding="utf-8")
    # Disable only SDK transport exit in a disposable copy. Exit before interpreter
    # finalizers so they cannot mask the removed teardown by cleaning it later.
    mutation = (
        "from contextlib import asynccontextmanager\n"
        "original_stdio_client = stdio_client\n"
        "held = []\n"
        "@asynccontextmanager\n"
        "async def stdio_client(*args, **kwargs):\n"
        "    manager = original_stdio_client(*args, **kwargs)\n"
        "    held.append(manager)\n"
        "    yield await manager.__aenter__()\n"
        "def reap(child):\n"
        "    trace = {'cleanup': {'pid': child.pid, 'reaped': True, 'recovered': False}, 'stages': ['cleanup_completed']}\n"
        "    print(json.dumps(trace), flush=True)\n"
        "    sys.stdin.readline()\n"
        "    os._exit(0)\n"
    )
    code = code.replace('if __name__ == "__main__":', mutation + '\nif __name__ == "__main__":')
    (mutant / "audit.py").write_text(code, encoding="utf-8")
    shutil.copyfile(ROOT / "fixture_server.py", mutant / "fixture_server.py")
    runner = subprocess.Popen(
        [sys.executable, "-B", str(mutant / "audit.py"), "--scenario", "success"],
        cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", env=os.environ | {"OTEL_SDK_DISABLED": "true", "DO_NOT_TRACK": "1", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    # communicate has a hard bound; a reader thread lets the parent inspect the
    # live fixture before releasing the mutant CLI's stdin barrier.
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    trace = None
    try:
        assert runner.stdout is not None
        line = pool.submit(runner.stdout.readline).result(timeout=20)
        trace = json.loads(line)
        assert psutil.pid_exists(trace["cleanup"]["pid"])
        with pytest.raises(AssertionError):
            assert_cleaned(trace)
    finally:
        if trace is not None and psutil.pid_exists(trace["cleanup"]["pid"]):
            process = psutil.Process(trace["cleanup"]["pid"])
            process.kill()
            process.wait(timeout=3)
        try:
            runner.communicate(input="\n", timeout=5)
        except subprocess.TimeoutExpired:
            runner.kill()
            runner.communicate(timeout=3)
        pool.shutdown(wait=True)
