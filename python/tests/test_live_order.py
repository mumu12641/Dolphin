"""Opt-in live test that attempts one order against a known-blocked slot.

Requires BOOKING_LIVE_TESTS=1 and BOOKING_LIVE_ORDER_TEST=1. It targets
tomorrow 18:00-20:00 at stadium 69, venue 296, which must already be booked.
The payment endpoint is never called.

Credentials come from BOOKING_TEST_USERNAME/BOOKING_TEST_PASSWORD when set,
otherwise from accounts/cnr.json. If the slot has become free, the server
creates an unpaid order and the test fails with the orderId so it can be
cancelled by hand.
"""

from __future__ import annotations

import json
import os
import unittest
from datetime import date, datetime, time as dt_time, timedelta, timezone

import requests

from booking_assistant.auth import HustAuthenticator
from booking_assistant.client import BASE_URL, CREATE_ORDER_PATH, BookingSiteClient
from booking_assistant.config import BookingConfig, Credentials
from booking_assistant.html import input_values
from booking_assistant.logging import configure_logging

STADIUM = "69"
VENUE = "296"
START = "18:00:00"
END = "20:00:00"
UNAVAILABLE = (
    "该时段该区域有人正在预约，暂不可预约",
    "当前时段场地已被人预约",
)
CONTACT_HINT = "请确认本人已填写联系方式"
CLOSED_HINT = "当前时间不可在线预约"
BOOKING_OPEN = dt_time(8, 0)
BOOKING_CLOSE = dt_time(22, 0)
CHINA_TZ = timezone(timedelta(hours=8))
CREDENTIALS = os.path.join(
    os.path.dirname(__file__), "..", "accounts", "cnr.json"
)


def _credentials() -> Credentials:
    username = os.environ.get("BOOKING_TEST_USERNAME")
    password = os.environ.get("BOOKING_TEST_PASSWORD")
    if username and password:
        return Credentials(username, password)
    with open(CREDENTIALS, encoding="utf-8") as handle:
        stored = json.load(handle)
    return Credentials(stored["username"], stored["password"])


@unittest.skipUnless(
    os.environ.get("BOOKING_LIVE_TESTS") == "1"
    and os.environ.get("BOOKING_LIVE_ORDER_TEST") == "1",
    "set BOOKING_LIVE_TESTS=1 and BOOKING_LIVE_ORDER_TEST=1",
)
class LiveOrderAttemptTests(unittest.TestCase):
    def test_blocked_slot_never_creates_an_order(self) -> None:
        now_time = datetime.now(CHINA_TZ).time()
        if not (BOOKING_OPEN <= now_time < BOOKING_CLOSE):
            self.skipTest(
                f"booking site is closed outside 08:00-22:00 CST (now {now_time.strftime('%H:%M:%S')})"
            )
        target = (date.today() + timedelta(days=1)).isoformat()
        logger = configure_logging("booking-live-order-test")
        config = BookingConfig.from_cli(
            cdbh=STADIUM,
            start_time=START,
            order_date_after_today=1,
            schedule_time="08:00:03",
            select_pay_type="-1",
            priority_list=VENUE,
        )
        session = requests.Session()
        try:
            HustAuthenticator(session, logger, timeout=30).login(_credentials())
            client = BookingSiteClient(session, logger, timeout=30)
            token = client.get_booking_token(config)
            response = session.post(
                BASE_URL + CREATE_ORDER_PATH,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": "https://pecg.hust.edu.cn",
                    "Referer": BASE_URL
                    + f"/front/syqk?cdbh={STADIUM}&date={target}"
                    f"&starttime={START}&endtime={END}",
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                },
                data={
                    "starttime": START,
                    "endtime": END,
                    "partnerCardtype": "1",
                    "choosetime": VENUE,
                    "changdibh": STADIUM,
                    "date": target,
                    "token": token,
                },
                timeout=30,
            )
        finally:
            session.close()

        body = response.text
        values = input_values(body)
        order_id = values.get("orderId")
        self.assertIsNone(
            order_id,
            f"order was created for {target} venue {VENUE} "
            f"(orderId={order_id}, reserveId={values.get('reserveId')}); "
            "the slot was not blocked — cancel it manually",
        )
        if CLOSED_HINT in body:
            self.skipTest("booking site reported closed hours (outside 08:00-22:00)")
        refused = any(message in body for message in UNAVAILABLE)
        refused = refused or CONTACT_HINT in body
        self.assertTrue(
            refused,
            f"unexpected response: HTTP {response.status_code}, "
            f"{len(body)} chars, no order and no known refusal reason",
        )
