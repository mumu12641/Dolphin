"""Run the full test suite before a booking attempt.

Usage:
    python preflight.py <credentials.json>
    DOLPHIN_CREDENTIALS_STDIN=1 python preflight.py   # reads {"username", "password"} JSON from stdin

Live tests are enabled with the supplied account. The suite includes one
order POST against a known-blocked slot during open hours; the payment
endpoint is never used.
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest


def _load_credentials(argv: list[str]) -> tuple[str, str]:
    if os.environ.get("DOLPHIN_CREDENTIALS_STDIN") == "1" and len(argv) <= 1:
        raw = sys.stdin.readline()
        try:
            credentials = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise ValueError("无法读取桌面端传入的账号信息") from exc
        if not isinstance(credentials, dict):
            raise ValueError("无法读取桌面端传入的账号信息")
    else:
        path = argv[1] if len(argv) > 1 else os.path.join("accounts", "cnr.json")
        with open(path, encoding="utf-8") as handle:
            credentials = json.load(handle)

    username = credentials.get("username")
    password = credentials.get("password")
    if not isinstance(username, str) or not username.strip() or not isinstance(password, str) or not password:
        raise ValueError("凭据中缺少有效的用户名或密码")
    return username.strip(), password


def main(argv: list[str] | None = None) -> int:
    project = os.path.dirname(os.path.abspath(__file__))
    os.chdir(project)
    if project not in sys.path:
        sys.path.insert(0, project)

    # Keep emoji log lines from breaking a GBK console or a redirected file.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    try:
        username, password = _load_credentials(sys.argv if argv is None else argv)
    except (OSError, ValueError) as exc:
        print(f"预检凭据读取失败：{exc}", flush=True)
        return 2

    os.environ["BOOKING_LIVE_TESTS"] = "1"
    os.environ["BOOKING_LIVE_ORDER_TEST"] = "1"
    os.environ["BOOKING_TEST_USERNAME"] = username
    os.environ["BOOKING_TEST_PASSWORD"] = password

    print("Running the full test suite (including live tests)...", flush=True)
    buffer = io.StringIO()
    runner = unittest.TextTestRunner(stream=buffer, verbosity=1)
    suite = unittest.TestLoader().discover("tests", top_level_dir=".")
    with open(os.devnull, "w", encoding="utf-8") as sink:
        stdout, sys.stdout = sys.stdout, sink
        stderr, sys.stderr = sys.stderr, sink
        try:
            result = runner.run(suite)
        finally:
            sys.stdout = stdout
            sys.stderr = stderr

    summary = buffer.getvalue()
    for line in summary.splitlines():
        if line.startswith(("Ran ", "OK", "FAILED", "ERROR:", "FAIL:")):
            print(line, flush=True)
    for test_case, traceback_text in (*result.errors, *result.failures):
        reason = next(
            (line.strip() for line in reversed(traceback_text.splitlines()) if line.strip()),
            "",
        )
        if reason:
            print(f"  {test_case.id()}: {reason}", flush=True)
    print(
        f"tests run: {result.testsRun}, "
        f"failures: {len(result.failures)}, errors: {len(result.errors)}, "
        f"skipped: {len(result.skipped)}",
        flush=True,
    )
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
