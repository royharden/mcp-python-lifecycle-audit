"""Run one fixed synthetic MCP stdio lifecycle and emit a bounded JSON trace."""

import argparse
import json
import logging
import math
import os
from pathlib import Path
import sys

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError
from mcp_types import CONNECTION_CLOSED, REQUEST_TIMEOUT
import psutil

SCENARIOS = ("success", "slow", "disconnect", "exception")
MESSAGES = {
    "success": "The fixture returned the diagnostic result.",
    "timeout": "The started operation exceeded the client deadline.",
    "disconnected": "The fixture disconnected before returning a result.",
    "error": "The local audit failed in a controlled way.",
}


def leaves(error: BaseException) -> list[BaseException]:
    """Flatten task-group errors without exposing their messages."""
    if isinstance(error, BaseExceptionGroup):
        return [leaf for child in error.exceptions for leaf in leaves(child)]
    return [error]


def classify(error: Exception) -> str:
    """Map transport exceptions to the public outcome vocabulary."""
    causes = leaves(error)
    if any(isinstance(cause, TimeoutError) or isinstance(cause, MCPError) and cause.code == REQUEST_TIMEOUT for cause in causes):
        return "timeout"
    if any(isinstance(cause, (anyio.EndOfStream, anyio.BrokenResourceError)) or isinstance(cause, MCPError) and cause.code == CONNECTION_CLOSED for cause in causes):
        return "disconnected"
    return "error"


def reap(child: psutil.Process) -> tuple[bool, bool]:
    """Observe SDK shutdown; recover a survivor and report that recovery was needed."""
    recovered = False
    try:
        child.wait(timeout=1)
    except psutil.TimeoutExpired:
        recovered = True
        child.kill()
        child.wait(timeout=2)
    except psutil.NoSuchProcess:
        pass
    return not child.is_running(), recovered


async def run_audit(scenario: str, deadline: float = 0.1) -> dict:
    """Audit a fixed fixture, with teardown even when a session operation raises."""
    trace = {"scenario": scenario, "status": "error", "stages": [], "cleanup": None}
    if scenario not in SCENARIOS or not math.isfinite(deadline) or not 0.01 <= deadline <= 5:
        trace["diagnostic"] = "Invalid scenario or deadline (allowed range: 0.01 to 5 seconds)."
        return trace

    started = anyio.Event()
    completed = anyio.Event()
    child = None
    result = None
    call_error = None

    async def progress(value: float, total: float | None, message: str | None) -> None:
        if message == "operation-started":
            trace["stages"].append("operation_started")
            started.set()

    async def operate(session: ClientSession) -> None:
        nonlocal result, call_error
        try:
            result = await session.call_tool("diagnose", progress_callback=progress)
        except Exception as error:
            call_error = error
        finally:
            completed.set()
            started.set()  # A peer may exit before its progress message is flushed.

    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", str(Path(__file__).with_name("fixture_server.py")), scenario],
        env={"OTEL_SDK_DISABLED": "true", "DO_NOT_TRACK": "1", "PYTHONDONTWRITEBYTECODE": "1",
             "PYTHONPATH": os.environ.get("PYTHONPATH", "")},
    )
    try:
        # stderr is discarded: third-party logs can contain paths and tracebacks.
        with open(os.devnull, "w", encoding="utf-8") as errlog:
            async with stdio_client(params, errlog=errlog) as (read, write):
                children = psutil.Process().children()
                if len(children) != 1:
                    raise RuntimeError("Unexpected child count")
                child = children[0]
                child.is_running()  # retain process identity before teardown
                trace["stages"].append("spawned")
                async with ClientSession(read, write) as session:
                    # Concurrent Windows seats can cold-import the SDK slowly.
                    # Startup remains bounded independently of the call deadline.
                    with anyio.fail_after(15):
                        await session.initialize()
                    trace["stages"].append("initialized")
                    async with anyio.create_task_group() as group:
                        group.start_soon(operate, session)
                        # Initialization and request dispatch have separate bounds;
                        # only an acknowledged operation consumes the user deadline.
                        with anyio.fail_after(15):
                            await started.wait()
                        if call_error is not None:
                            raise call_error
                        if scenario == "exception":
                            raise RuntimeError("Synthetic client exception")
                        with anyio.fail_after(deadline):
                            await completed.wait()
                        if call_error is not None:
                            raise call_error
                    if result is None or result.is_error or result.structured_content != {"ok": True}:
                        raise ValueError("Invalid fixture diagnostic")
                    trace["stages"].append("operation_completed")
                    trace["status"] = "success"
    except Exception as error:
        trace["status"] = classify(error)
    finally:
        if child is not None:
            try:
                reaped, recovered = reap(child)
                trace["cleanup"] = {"pid": child.pid, "reaped": reaped, "recovered": recovered}
                if not reaped or recovered:
                    trace["status"] = "error"
            except (psutil.Error, OSError):
                trace["cleanup"] = {"pid": child.pid, "reaped": False, "recovered": False}
                trace["status"] = "error"
            trace["stages"].append("cleanup_completed")
    trace["diagnostic"] = MESSAGES[trace["status"]]
    return trace


class ControlledParser(argparse.ArgumentParser):
    """Keep invalid arguments out of argparse's default diagnostic echo."""

    def error(self, message: str) -> None:
        raise ValueError("Invalid arguments")


def main(argv: list[str] | None = None) -> int:
    """Print exactly one JSON object, including for invalid CLI arguments."""
    logging.disable(logging.CRITICAL)
    parser = ControlledParser(description=__doc__)
    parser.add_argument("--scenario", default="success", choices=SCENARIOS)
    parser.add_argument("--deadline", type=float, default=0.1)
    try:
        args = parser.parse_args(argv)
        trace = anyio.run(run_audit, args.scenario, args.deadline)
    except Exception:
        trace = {"status": "error", "stages": [], "cleanup": None, "diagnostic": "Invalid arguments or local audit failure."}
    print(json.dumps(trace, sort_keys=True))
    return 0 if trace["status"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
