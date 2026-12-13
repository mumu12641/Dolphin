import logging
from unittest import TestCase

import requests

from booking_assistant.client import (
    BASE_URL,
    CREATE_ORDER_PATH,
    PAYMENT_PATH,
    TOKEN_REFRESH_PATH,
    BookingSiteClient,
    OrderReference,
    extract_token,
)
from booking_assistant.config import BookingConfig
from booking_assistant.errors import (
    PaymentBlockedError,
    PaymentError,
    SiteProtocolError,
    VenueUnavailableError,
)

from .helpers import FakeResponse, FakeSession


def config() -> BookingConfig:
    return BookingConfig.from_cli(
        cdbh="69",
        start_time="18:00:00",
        order_date_after_today=2,
        schedule_time="08:00:01",
        select_pay_type="-1",
        priority_list="295,134",
    )


REFRESHED_TOKEN = "f" * 32


def refresh_response() -> FakeResponse:
    return FakeResponse(json_data=[{"token": REFRESHED_TOKEN, "message": []}])


class BookingSiteClientTests(TestCase):
    def setUp(self) -> None:
        self.logger = logging.getLogger("booking-tests")
        self.logger.addHandler(logging.NullHandler())

    def test_extracts_both_known_token_formats(self) -> None:
        token = "0123456789abcdef0123456789abcdef"
        self.assertEqual(extract_token(f'{{"token": "{token}"}}'), token)
        escaped = f'name=\\"token\\" value=\\"{token}\\"'
        self.assertEqual(extract_token(escaped), token)

    def test_falls_back_to_second_read_only_token_page(self) -> None:
        token = "0123456789abcdef0123456789abcdef"
        session = FakeSession(
            get_responses=[
                FakeResponse(status_code=403, text="blocked"),
                FakeResponse(text=f'<input name="token" value="{token}">'),
            ],
            post_responses=[refresh_response()],
        )
        client = BookingSiteClient(session, self.logger)

        self.assertEqual(client.get_booking_token(config()), REFRESHED_TOKEN)
        self.assertEqual(len(session.get_calls), 2)
        self.assertEqual(len(session.post_calls), 1)

    def test_token_request_retries_after_network_error(self) -> None:
        token = "0123456789abcdef0123456789abcdef"
        session = FakeSession(
            get_errors=[requests.ConnectionError("dns failure"), None],
            get_responses=[
                FakeResponse(text=f'<input name="token" value="{token}">')
            ],
            post_responses=[refresh_response()],
        )
        client = BookingSiteClient(
            session, self.logger, token_attempts=2, token_retry_delay=0
        )

        self.assertEqual(client.get_booking_token(config()), REFRESHED_TOKEN)
        self.assertEqual(len(session.get_calls), 2)
        self.assertIsNotNone(session.get_calls[0][1]["params"])
        self.assertIsNone(session.get_calls[1][1]["params"])

    def test_token_request_sends_expected_query_values(self) -> None:
        token = "0123456789abcdef0123456789abcdef"
        session = FakeSession(
            get_responses=[
                FakeResponse(text=f'<input name="token" value="{token}">')
            ],
            post_responses=[refresh_response()],
        )
        client = BookingSiteClient(session, self.logger)
        cfg = config()

        client.get_booking_token(cfg)

        url, kwargs = session.get_calls[0]
        self.assertEqual(url, BASE_URL + "/front/syqk")
        self.assertEqual(
            kwargs["headers"]["Referer"], BASE_URL + "/front/yuyuexz"
        )

        params = kwargs["params"]
        self.assertEqual(
            params,
            {
                "cdbh": "69",
                "date": cfg.booking_date().isoformat(),
                "starttime": "18:00:00",
                "endtime": "20:00:00",
            },
        )

        post_url, post_kwargs = session.post_calls[0]
        self.assertEqual(post_url, BASE_URL + TOKEN_REFRESH_PATH)
        self.assertEqual(post_kwargs["data"]["token"], token)
        self.assertEqual(post_kwargs["data"]["changdibh"], "69")
        self.assertEqual(post_kwargs["data"]["date"], cfg.booking_date().isoformat())
        self.assertIn("295@18:00:00-20:00:00,", post_kwargs["data"]["data"])

    def test_token_reads_are_bounded(self) -> None:
        session = FakeSession(
            get_responses=[FakeResponse(status_code=503) for _ in range(6)]
        )
        client = BookingSiteClient(
            session, self.logger, token_attempts=3, token_retry_delay=0
        )

        with self.assertRaises(SiteProtocolError):
            client.get_booking_token(config())

        self.assertEqual(len(session.get_calls), 6)

    def test_public_home_redirect_is_reported_without_retrying(self) -> None:
        session = FakeSession(
            get_responses=[
                FakeResponse(
                    status_code=200,
                    url="http://pecg.hust.edu.cn/wescms/",
                    text="public home",
                )
            ]
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertRaisesRegex(SiteProtocolError, "公共场馆首页"):
            client.get_booking_token(config())

        self.assertEqual(len(session.get_calls), 1)

    def test_parses_order_ids_without_depending_on_attribute_order(self) -> None:
        session = FakeSession(
            post_responses=[
                FakeResponse(
                    text=(
                        '<input value="123" type="hidden" name="orderId">'
                        '<input name="reserveId" value="456" type="hidden">'
                    )
                )
            ]
        )
        client = BookingSiteClient(session, self.logger)

        order = client.create_order(config(), "295", "a" * 32)

        self.assertEqual(order, OrderReference("123", "456"))

    def test_reports_occupied_venue_as_retryable(self) -> None:
        session = FakeSession(
            post_responses=[FakeResponse(text="当前时段场地已被人预约")]
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertRaises(VenueUnavailableError):
            client.create_order(config(), "295", "a" * 32)

    def test_decodes_utf8_site_messages_mislabeled_as_latin1(self) -> None:
        message = "当前时段场地已被人预约"
        raw = message.encode("utf-8")
        session = FakeSession(
            post_responses=[
                FakeResponse(
                    text=raw.decode("latin1"),
                    content=raw,
                    encoding="ISO-8859-1",
                    apparent_encoding="utf-8",
                )
            ]
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertRaises(VenueUnavailableError):
            client.create_order(config(), "295", "a" * 32)

    def test_create_order_sends_expected_form_and_headers(self) -> None:
        token = "0123456789abcdef0123456789abcdef"
        session = FakeSession(
            post_responses=[
                FakeResponse(
                    text=(
                        '<input name="orderId" value="202610310001234567">'
                        '<input name="reserveId" value="987654321">'
                    )
                )
            ]
        )
        client = BookingSiteClient(session, self.logger)
        cfg = config()

        client.create_order(cfg, "295", token)

        url, kwargs = session.post_calls[0]
        self.assertTrue(url.endswith(CREATE_ORDER_PATH))
        self.assertEqual(
            kwargs["data"],
            {
                "starttime": "18:00:00",
                "endtime": "20:00:00",
                "partnerCardtype": "1",
                "choosetime": "295",
                "changdibh": "69",
                "date": cfg.booking_date().isoformat(),
                "token": token,
            },
        )
        self.assertEqual(
            kwargs["headers"]["Content-Type"],
            "application/x-www-form-urlencoded",
        )
        self.assertIn("cdbh=69", kwargs["headers"]["Referer"])

    def test_create_order_network_error_is_not_retried(self) -> None:
        session = FakeSession(
            post_errors=[requests.ConnectionError("connection reset")]
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertRaisesRegex(SiteProtocolError, "结果未知"):
            client.create_order(config(), "295", "a" * 32)

        self.assertEqual(len(session.post_calls), 1)

    def test_create_order_http_error_is_not_retried(self) -> None:
        session = FakeSession(
            post_responses=[
                FakeResponse(status_code=500),
                FakeResponse(status_code=200),
            ]
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertRaisesRegex(SiteProtocolError, "HTTP 500"):
            client.create_order(config(), "295", "a" * 32)

        self.assertEqual(len(session.post_calls), 1)

    def test_create_order_reports_blacklisted_account(self) -> None:
        session = FakeSession(
            post_responses=[FakeResponse(text="您已被加入黑名单")]
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertRaisesRegex(SiteProtocolError, "黑名单"):
            client.create_order(config(), "295", "a" * 32)

    def test_create_order_rejects_response_without_ids(self) -> None:
        session = FakeSession(
            post_responses=[FakeResponse(text="<html>order page</html>")]
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertRaisesRegex(SiteProtocolError, "缺少 orderId"):
            client.create_order(config(), "295", "a" * 32)

    def test_payment_is_blocked_before_any_http_request_by_default(self) -> None:
        session = FakeSession()
        client = BookingSiteClient(session, self.logger)

        with self.assertRaises(PaymentBlockedError):
            client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(session.post_calls, [])

    def test_opted_in_payment_uses_one_fake_request(self) -> None:
        session = FakeSession(post_responses=[FakeResponse(status_code=200)])
        client = BookingSiteClient(session, self.logger, payment_enabled=True)

        client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(len(session.post_calls), 1)
        self.assertTrue(session.post_calls[0][0].endswith(PAYMENT_PATH))

    def test_payment_sends_order_ids_and_referer(self) -> None:
        token = "0123456789abcdef0123456789abcdef"
        order = OrderReference("202610310001234567", "987654321")
        session = FakeSession(post_responses=[FakeResponse(status_code=200)])
        client = BookingSiteClient(session, self.logger, payment_enabled=True)

        client.pay(config(), order, token)

        url, kwargs = session.post_calls[0]
        self.assertTrue(url.endswith(PAYMENT_PATH))
        self.assertEqual(
            kwargs["data"],
            {
                "orderId": order.order_id,
                "reserveId": order.reserve_id,
                "data": "",
                "id": "",
                "select_pay_type": "-1",
                "token": token,
            },
        )
        self.assertIn(
            f"reserveId={order.reserve_id}", kwargs["headers"]["Referer"]
        )
        self.assertIn(
            f"orderId={order.order_id}", kwargs["headers"]["Referer"]
        )

    def test_payment_timeout_is_not_retried(self) -> None:
        session = FakeSession(post_errors=[requests.Timeout("slow")])
        client = BookingSiteClient(session, self.logger, payment_enabled=True)

        with self.assertRaisesRegex(PaymentError, "超时"):
            client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(len(session.post_calls), 1)

    def test_payment_read_timeout_is_not_retried(self) -> None:
        delays: list[float] = []
        session = FakeSession(post_errors=[requests.ReadTimeout("slow")])
        client = BookingSiteClient(
            session, self.logger, payment_enabled=True, sleep=delays.append
        )

        with self.assertRaisesRegex(PaymentError, "超时"):
            client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(len(session.post_calls), 1)
        self.assertEqual(delays, [])

    def test_payment_connect_timeout_is_retried_then_succeeds(self) -> None:
        delays: list[float] = []
        session = FakeSession(
            post_errors=[
                requests.ConnectTimeout("no route"),
                requests.ConnectTimeout("no route"),
            ],
            post_responses=[FakeResponse(status_code=200)],
        )
        client = BookingSiteClient(
            session, self.logger, payment_enabled=True, sleep=delays.append
        )

        client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(len(session.post_calls), 3)
        self.assertEqual(delays, [0.5, 0.5])

    def test_payment_stops_after_three_connect_timeouts(self) -> None:
        delays: list[float] = []
        session = FakeSession(post_errors=[requests.ConnectTimeout("no route")] * 3)
        client = BookingSiteClient(
            session, self.logger, payment_enabled=True, sleep=delays.append
        )

        with self.assertRaisesRegex(PaymentError, "连接超时"):
            client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(len(session.post_calls), 3)
        self.assertEqual(delays, [0.5, 0.5])

    def test_payment_uses_a_short_connect_timeout(self) -> None:
        session = FakeSession(post_responses=[FakeResponse(status_code=200)])
        client = BookingSiteClient(session, self.logger, payment_enabled=True)

        client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(session.post_calls[0][1]["timeout"], (5.0, 20.0))

    def test_request_logs_describe_outcomes_without_leaking_token(self) -> None:
        token = "0123456789abcdef0123456789abcdef"
        session = FakeSession(
            get_responses=[FakeResponse(text=f'<input name="token" value="{token}">')],
            post_responses=[
                refresh_response(),
                FakeResponse(
                    text=(
                        '<input name="orderId" value="202610310001234567">'
                        '<input name="reserveId" value="987654321">'
                    )
                )
            ],
        )
        client = BookingSiteClient(session, self.logger)

        with self.assertLogs(self.logger, level=logging.INFO) as captured:
            client.get_booking_token(config())
            client.create_order(config(), "295", token)

        messages = "\n".join(record.getMessage() for record in captured.records)
        self.assertNotIn(token, messages)
        self.assertIn("已获取预约 token：长度 32", messages)
        self.assertIn("GET /front/syqk -> HTTP 200", messages)
        self.assertIn("创建订单响应：HTTP 200", messages)
        self.assertIn("orderId=**************4567", messages)

    def test_failed_payment_is_never_retried(self) -> None:
        session = FakeSession(
            post_responses=[FakeResponse(status_code=504), FakeResponse(status_code=200)]
        )
        client = BookingSiteClient(session, self.logger, payment_enabled=True)

        with self.assertRaises(PaymentError):
            client.pay(config(), OrderReference("123", "456"), "a" * 32)

        self.assertEqual(len(session.post_calls), 1)
