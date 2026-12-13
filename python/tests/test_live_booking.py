"""Opt-in smoke test for the real booking-site read endpoints.

Run it explicitly with real credentials:

    conda activate dolphin-booking
    BOOKING_LIVE_TESTS=1 \
    BOOKING_TEST_USERNAME=... \
    BOOKING_TEST_PASSWORD=... \
    python -m unittest tests.test_live_booking -v

Activate the environment first: pytesseract looks up ``tesseract`` on PATH,
and only the active conda env (also reachable as ``.venv``) provides it.

It logs in, runs the eligibility check, and reads one booking token. The
session guard aborts the test if the order (/front/step2) or payment
(/front/repay) endpoint is ever requested.
"""

from __future__ import annotations

import os
import unittest

import requests

from booking_assistant.auth import HustAuthenticator
from booking_assistant.client import BookingSiteClient
from booking_assistant.config import BookingConfig
from booking_assistant.logging import configure_logging

from .test_live_auth import _live_credentials

FORBIDDEN_PATHS = ("/front/step2", "/front/repay")


class GuardedSession(requests.Session):
    """Refuse to send anything that could create an order or charge money."""

    def send(self, request, **kwargs):
        for path in FORBIDDEN_PATHS:
            if path in request.url:
                raise AssertionError(f"live test attempted {request.method} {path}")
        return super().send(request, **kwargs)


@unittest.skipUnless(
    os.environ.get("BOOKING_LIVE_TESTS") == "1",
    "set BOOKING_LIVE_TESTS=1 to run against the real site",
)
class LiveBookingReadTests(unittest.TestCase):
    def test_real_check_and_token_read_never_touch_order_endpoints(self) -> None:
        logger = configure_logging("booking-live-booking-test")
        config = BookingConfig.from_cli(
            cdbh="69",
            start_time="18:00:00",
            order_date_after_today=2,
            schedule_time="08:00:03",
            select_pay_type="-1",
            priority_list="296",
        )
        session = GuardedSession()
        try:
            HustAuthenticator(session, logger, timeout=30).login(_live_credentials())
            client = BookingSiteClient(session, logger, timeout=30)
            client.check_account_access(config)
            token = client.get_booking_token(config)
        finally:
            session.close()

        self.assertTrue(
            16 <= len(token) <= 128, f"unexpected live token length {len(token)}"
        )
