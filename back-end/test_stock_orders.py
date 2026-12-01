"""Integration tests for shared stock, chat orders, promotions and the internal API.

They need a throwaway PostgreSQL and change its data freely, so they never touch the compose database:
    docker run -d --rm --name pocket-test-db -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17-alpine
    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres python -m unittest -v
(127.0.0.1, not localhost: on Windows localhost tries IPv6 ::1 first, which the published port does not answer.)
Without TEST_DATABASE_URL they are skipped.
"""
import os
import threading
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest import mock

TEST_DB = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DB, "set TEST_DATABASE_URL to a throwaway PostgreSQL")
class StockAndOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet
        os.environ["DATABASE_URL"] = TEST_DB
        os.environ["PII_KEY"] = Fernet.generate_key().decode()
        os.environ["INTERNAL_TOKEN"] = "test-internal-token"
        from fastapi.testclient import TestClient
        import main
        cls.client = TestClient(main.app)
        cls.client.__enter__()  # runs the lifespan: schema, catalog seed, policies, chat-order tables
        username, password = f"tester_{uuid.uuid4().hex[:8]}", uuid.uuid4().hex  # the DB outlives one run
        cls.client.post("/api/auth/register", json={"username": username, "password": password, "display_name": "T"})
        token = cls.client.post("/api/auth/login", json={"username": username, "password": password}).json()
        cls.auth = {"Authorization": f"Bearer {token['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        # The 24-hour unit limit would count every test's orders (shared account and phones within one run);
        # the tests of that limit set it back with their own patch
        import main
        patcher = mock.patch.object(main, "DAILY_MAX_UNITS", 10**6)
        patcher.start()
        self.addCleanup(patcher.stop)

    # ---------------------------------------------------------------- helpers

    def new_account(self):
        username, password = f"fresh_{uuid.uuid4().hex[:8]}", uuid.uuid4().hex
        self.client.post("/api/auth/register", json={"username": username, "password": password, "display_name": "F"})
        token = self.client.post("/api/auth/login", json={"username": username, "password": password}).json()
        return {"Authorization": f"Bearer {token['access_token']}"}

    @staticmethod
    def new_phone():
        return "09" + str(uuid.uuid4().int)[:8]

    def db(self):
        from database import connect
        return connect()

    def variants(self, n, min_price=0):
        with self.db() as db:
            rows = db.execute("SELECT variant_id, price FROM variants WHERE price >= %s ORDER BY variant_id LIMIT %s",
                              (min_price, n)).fetchall()
        self.assertEqual(len(rows), n, "catalog seed has too few variants")
        return rows

    def set_stock(self, variant_id, stock):
        with self.db() as db:
            db.execute("UPDATE variants SET stock = %s WHERE variant_id = %s", (stock, variant_id))

    def stock(self, variant_id):
        with self.db() as db:
            return db.execute("SELECT stock FROM variants WHERE variant_id = %s", (variant_id,)).fetchone()[0]

    def website_order(self, items):
        return self.client.post("/api/orders", headers=self.auth, json={
            "order_id": str(uuid.uuid4()), "items": [{"variant_id": v, "quantity": q} for v, q in items],
            "recipient": "Web Tester", "phone": "0901234567", "address": "1 Test Street, Q1"})

    def chat_order(self, items, phone="0912345678", promo_code=None):
        import agent_orders
        cart = [{"variant_id": v, "quantity": q, "price": p, "name": "Test"} for v, q, p in items]
        return agent_orders.create_order(cart, "Chat Tester", phone, "2 Test Street, Q1", "delivery", "cod",
                                         promo_code=promo_code)

    def hold_row_lock(self, variant_id):
        """Open a transaction holding the variant's row lock; orders that update it wait until release."""
        conn = self.db()
        conn.execute("SELECT 1 FROM variants WHERE variant_id = %s FOR UPDATE", (variant_id,))
        return conn

    def wait_until_blocked(self, n, timeout=10):
        """Wait until n other sessions are waiting on a lock (the orders reached their stock UPDATE)."""
        import time
        end = time.time() + timeout
        while time.time() < end:
            with self.db() as db:
                waiting = db.execute("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'").fetchone()[0]
            if waiting >= n:
                return
            time.sleep(0.05)
        self.fail(f"expected {n} orders waiting on a lock, got {waiting}")

    def in_background(self, call):
        result = {}

        def run():
            try:
                result["value"] = call()
            except Exception as e:  # noqa: BLE001 - the test inspects it
                result["value"] = e
        thread = threading.Thread(target=run)
        thread.start()
        return thread, result

    def run_together(self, *calls):
        """Start the calls at the same moment; returns each call's result or raised exception."""
        barrier, results = threading.Barrier(len(calls)), [None] * len(calls)

        def run(i, call):
            barrier.wait()
            try:
                results[i] = call()
            except Exception as e:  # noqa: BLE001 - the test inspects what each side got
                results[i] = e
        threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        return results

    # ---------------------------------------------------------------- shared stock

    def test_last_unit_goes_to_exactly_one_of_website_and_chat(self):
        import agent_orders
        (vid, price), = self.variants(1)
        for _ in range(5):  # races are timing dependent: repeat
            self.set_stock(vid, 1)
            web, chat = self.run_together(lambda: self.website_order([(vid, 1)]),
                                          lambda: self.chat_order([(vid, 1, price)]))
            web_ok = getattr(web, "status_code", None) == 201
            chat_ok = isinstance(chat, str)
            self.assertEqual(web_ok + chat_ok, 1, f"website={web!r} chat={chat!r}")
            if not web_ok:
                self.assertEqual(web.status_code, 409)
            if not chat_ok:
                self.assertIsInstance(chat, agent_orders.OrderError)
            self.assertEqual(self.stock(vid), 0)

    def test_website_checkout_rechecks_stock_sold_by_chat_meanwhile(self):
        # Forced interleaving: the website order reads stock 1, then waits at its stock UPDATE while the chat sells
        # the last unit. The guarded UPDATE must turn it into 409 instead of taking stock to -1.
        (vid, _), = self.variants(1)
        self.set_stock(vid, 1)
        lock = self.hold_row_lock(vid)
        thread, web = self.in_background(lambda: self.website_order([(vid, 1)]))
        self.wait_until_blocked(1)
        lock.execute("UPDATE variants SET stock = 0 WHERE variant_id = %s", (vid,))  # the chat's sale
        lock.commit()
        lock.close()
        thread.join(timeout=30)
        self.assertEqual(web["value"].status_code, 409, web["value"])
        self.assertEqual(self.stock(vid), 0)

    def test_orders_lock_variants_in_sorted_order(self):
        # Deadlock needs one order holding B while waiting for A, and another holding A while waiting for B.
        # Both checkouts must therefore lock in variant_id order. Hold A, send both orders listing (B, A): while they
        # wait for A, B must still be free. An order that locked B first would make the NOWAIT probe fail.
        import psycopg
        (a, pa), (b, pb) = sorted(self.variants(2))  # Python order, as the code sorts
        self.set_stock(a, 100)
        self.set_stock(b, 100)
        lock = self.hold_row_lock(a)
        web_thread, web = self.in_background(lambda: self.website_order([(b, 1), (a, 1)]))
        chat_thread, chat = self.in_background(lambda: self.chat_order([(b, 1, pb), (a, 1, pa)]))
        self.wait_until_blocked(2)
        probe = self.db()
        try:
            probe.execute("SELECT 1 FROM variants WHERE variant_id = %s FOR UPDATE NOWAIT", (b,))
            b_free = True
        except psycopg.errors.LockNotAvailable:
            b_free = False
        finally:
            probe.rollback()
            probe.close()
            lock.rollback()
            lock.close()
        web_thread.join(timeout=30)
        chat_thread.join(timeout=30)
        self.assertTrue(b_free, "an order locked B before A: orders listing items in opposite order can deadlock")
        self.assertEqual(getattr(web["value"], "status_code", None), 201, web["value"])
        self.assertIsInstance(chat["value"], str, chat["value"])
        self.assertEqual((self.stock(a), self.stock(b)), (98, 98))

    def test_website_checkout_rolls_back_when_one_item_is_short(self):
        (a, _), (b, _) = self.variants(2)
        self.set_stock(a, 5)
        self.set_stock(b, 1)
        response = self.website_order([(a, 1), (b, 2)])
        self.assertEqual(response.status_code, 409)
        self.assertEqual((self.stock(a), self.stock(b)), (5, 1))

    def test_chat_order_rolls_back_when_one_item_is_short(self):
        import agent_orders
        (a, pa), (b, pb) = self.variants(2)
        self.set_stock(a, 5)
        self.set_stock(b, 1)
        with self.db() as db:
            orders_before = db.execute("SELECT count(*) FROM orders").fetchone()[0]
        with self.assertRaises(agent_orders.OrderError):
            self.chat_order([(a, 1, pa), (b, 2, pb)])
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM orders").fetchone()[0], orders_before)
        self.assertEqual((self.stock(a), self.stock(b)), (5, 1))

    def test_apply_shop_sales_subtracts_each_sale_once(self):
        from database import apply_shop_sales
        (vid, _), = self.variants(1)
        self.set_stock(vid, 10)
        order_id = uuid.uuid4().hex
        with self.db() as db:
            db.execute("INSERT INTO shop_orders (id, account_id, recipient, phone, address, total) "
                       "VALUES (%s, 1, 'x', '0900000000', 'addr', 0)", (order_id,))
            db.execute("INSERT INTO shop_order_items (order_id, variant_id, quantity, unit_price, stock_applied) "
                       "VALUES (%s, %s, 3, 0, false)", (order_id, vid))
            apply_shop_sales(db)
        self.assertEqual(self.stock(vid), 7)
        with self.db() as db:
            apply_shop_sales(db)  # a restart must not subtract again
        self.assertEqual(self.stock(vid), 7)
        # Sales larger than what is left floor at 0
        other = uuid.uuid4().hex
        with self.db() as db:
            db.execute("INSERT INTO shop_orders (id, account_id, recipient, phone, address, total) "
                       "VALUES (%s, 1, 'x', '0900000000', 'addr', 0)", (other,))
            db.execute("INSERT INTO shop_order_items (order_id, variant_id, quantity, unit_price, stock_applied) "
                       "VALUES (%s, %s, 50, 0, false)", (other, vid))
            apply_shop_sales(db)
        self.assertEqual(self.stock(vid), 0)

    # ---------------------------------------------------------------- promotions

    def test_promotion_usage_limit_holds_under_concurrent_orders(self):
        (vid, price), = self.variants(1, min_price=10_000_000)  # GIAM500K needs orders from 10M
        self.set_stock(vid, 50)
        now = datetime.now(timezone.utc)
        with self.db() as db:
            used = db.execute("SELECT used_count FROM promotions WHERE promo_id = 'DEMO-GIAM500K'").fetchone()[0]
            db.execute("UPDATE promotions SET usage_limit = %s, starts_at = %s, ends_at = %s, is_active = true "
                       "WHERE promo_id = 'DEMO-GIAM500K'", (used + 1, now - timedelta(days=1), now + timedelta(days=1)))
        first, second = self.run_together(
            lambda: self.chat_order([(vid, 1, price)], phone="0911111111", promo_code="GIAM500K"),
            lambda: self.chat_order([(vid, 1, price)], phone="0922222222", promo_code="GIAM500K"))
        outcomes = sorted(type(r).__name__ for r in (first, second))
        self.assertEqual(outcomes, ["PromoError", "str"], (first, second))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT used_count FROM promotions WHERE promo_id = 'DEMO-GIAM500K'")
                             .fetchone()[0], used + 1)

    # ---------------------------------------------------------------- guest checkout

    def guest_order(self, items, phone="0933333333", promo_code=None, headers=None):
        return self.client.post("/api/orders", headers=headers or {}, json={
            "order_id": str(uuid.uuid4()), "items": [{"variant_id": v, "quantity": q} for v, q in items],
            "recipient": "Guest Tester", "phone": phone, "address": "3 Test Street, Q1", "promo_code": promo_code})

    def test_guest_can_quote_and_order_without_signing_in(self):
        (vid, _), = self.variants(1)
        self.set_stock(vid, 10)
        quote = self.client.post("/api/orders/quote", json={"items": [{"variant_id": vid, "quantity": 1}]})
        self.assertEqual(quote.status_code, 200, quote.text)
        response = self.guest_order([(vid, 1)], phone="+84944444444")
        self.assertEqual(response.status_code, 201, response.text)
        with self.db() as db:
            account, phone = db.execute("SELECT account_id, phone FROM shop_orders WHERE id = %s",
                                        (response.json()["order_id"],)).fetchone()
        self.assertEqual((account, phone), (None, "0944444444"))  # no account; phone stored in local form
        self.assertEqual(self.stock(vid), 9)

    def test_signed_in_orders_still_belong_to_the_account(self):
        (vid, _), = self.variants(1)
        self.set_stock(vid, 10)
        response = self.website_order([(vid, 1)])
        self.assertEqual(response.status_code, 201)
        with self.db() as db:
            account = db.execute("SELECT account_id FROM shop_orders WHERE id = %s",
                                 (response.json()["order_id"],)).fetchone()[0]
        self.assertIsNotNone(account)

    def test_an_invalid_session_is_rejected_not_treated_as_guest(self):
        (vid, _), = self.variants(1)
        self.set_stock(vid, 10)
        response = self.guest_order([(vid, 1)], headers={"Authorization": "Bearer not-a-session"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.stock(vid), 10)

    def test_guests_per_customer_promotion_limit_counts_by_phone(self):
        import main
        (vid, _), = self.variants(1)
        self.set_stock(vid, 20)
        now = datetime.now(timezone.utc)
        once = {"promo_id": f"TEST-{uuid.uuid4().hex[:6]}", "code": "MOTLAN", "description": "Thử 1 lượt/khách",
                "discount_type": "fixed", "value": 1000, "max_discount": None, "min_order": 0, "scope": "all",
                "scope_value": None, "usage_limit": None, "per_customer_limit": 1,
                "starts_at": (now - timedelta(days=1)).isoformat(), "ends_at": (now + timedelta(days=1)).isoformat()}
        with mock.patch.object(main.app.state, "promotions", [once]):
            first = self.guest_order([(vid, 1)], phone="0955555555", promo_code="MOTLAN")
            again = self.guest_order([(vid, 1)], phone="+84955555555", promo_code="MOTLAN")  # same phone, other form
            other = self.guest_order([(vid, 1)], phone="0966666666", promo_code="MOTLAN")
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual((again.status_code, again.json()["detail"]), (422, "promo_limit"))
        self.assertEqual(other.status_code, 201, other.text)

    def test_quote_with_the_phone_prices_like_the_order_under_a_per_customer_auto_promotion(self):
        # An automatic promotion (no code) limited to once per customer: a returning guest's quote without the
        # phone still shows the discount, the order (which knows the phone) does not. The checkout quote must send
        # the phone so its total is the one the order accepts; otherwise every attempt ends in 409 price_changed.
        import main
        (vid, price), = self.variants(1)
        self.set_stock(vid, 20)
        now = datetime.now(timezone.utc)
        auto = {"promo_id": f"AUTO-{uuid.uuid4().hex[:6]}", "code": None, "description": "Tự động 1 lượt/khách",
                "discount_type": "fixed", "value": 1000, "max_discount": None, "min_order": 0, "scope": "all",
                "scope_value": None, "usage_limit": None, "per_customer_limit": 1,
                "starts_at": (now - timedelta(days=1)).isoformat(), "ends_at": (now + timedelta(days=1)).isoformat()}
        items = [{"variant_id": vid, "quantity": 1}]
        quote = lambda **extra: self.client.post("/api/orders/quote", json={"items": items, **extra}).json()
        with mock.patch.object(main.app.state, "promotions", [auto]):
            first = self.guest_order([(vid, 1)], phone="0988888888")
            self.assertEqual((first.status_code, first.json()["discount"]), (201, 1000), first.text)
            without_phone, with_phone = quote(), quote(phone="+84988888888")
            self.assertEqual(without_phone["discount"], 1000)  # does not know who is ordering
            self.assertEqual(with_phone["discount"], 0)        # this phone already used it
            stale = self.client.post("/api/orders", json={
                "order_id": str(uuid.uuid4()), "items": items, "recipient": "Guest", "phone": "0988888888",
                "address": "3 Test Street, Q1", "expected_total": without_phone["total"]})
            self.assertEqual((stale.status_code, stale.json()["detail"]), (409, "price_changed"))
            ok = self.client.post("/api/orders", json={
                "order_id": str(uuid.uuid4()), "items": items, "recipient": "Guest", "phone": "0988888888",
                "address": "3 Test Street, Q1", "expected_total": with_phone["total"]})
            self.assertEqual(ok.status_code, 201, ok.text)
            self.assertEqual(ok.json()["total"], price)

    def test_quote_rejects_a_malformed_phone(self):
        (vid, _), = self.variants(1)
        response = self.client.post("/api/orders/quote", json={"items": [{"variant_id": vid, "quantity": 1}],
                                                               "phone": "not-a-phone"})
        self.assertEqual(response.status_code, 422)

    def test_guest_orders_are_capped_per_variant_and_per_order(self):
        rows = self.variants(4)
        for vid, _ in rows:
            self.set_stock(vid, 50)
        (a, _), (b, _), (c, _), (d, _) = rows
        too_many_of_one = self.guest_order([(a, 4)])
        too_many_in_total = self.guest_order([(a, 3), (b, 3), (c, 3), (d, 2)])
        self.assertEqual((too_many_of_one.status_code, too_many_of_one.json()["detail"]), (422, "guest_quantity_limit"))
        self.assertEqual((too_many_in_total.status_code, too_many_in_total.json()["detail"]),
                         (422, "guest_quantity_limit"))
        self.assertEqual((self.stock(a), self.stock(b)), (50, 50))  # nothing taken
        self.assertEqual(self.guest_order([(a, 3), (b, 3), (c, 3), (d, 1)]).status_code, 201)  # exactly at the cap
        quote = self.client.post("/api/orders/quote", json={"items": [{"variant_id": a, "quantity": 4}]})
        self.assertEqual((quote.status_code, quote.json()["detail"]), (422, "guest_quantity_limit"))

    # ---------------------------------------------------------------- 24-hour unit limit (everyone)

    def daily_limit(self, units):
        import main
        return mock.patch.object(main, "DAILY_MAX_UNITS", units)

    def test_daily_limit_counts_an_accounts_recent_orders(self):
        # A free account must not get around per-order caps by placing order after order
        (vid, _), = self.variants(1)
        self.set_stock(vid, 50)
        auth, phone = self.new_account(), self.new_phone()
        with self.daily_limit(5):
            first = self.guest_order([(vid, 3)], phone=phone, headers=auth)
            over = self.guest_order([(vid, 3)], phone=self.new_phone(), headers=auth)  # other phone, same account
            exact = self.guest_order([(vid, 2)], phone=self.new_phone(), headers=auth)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual((over.status_code, over.json()["detail"]), (422, "daily_quantity_limit"))
        self.assertEqual(exact.status_code, 201, exact.text)  # 3 + 2 = exactly the limit
        self.assertEqual(self.stock(vid), 45)

    def test_daily_limit_counts_a_phones_orders_across_accounts_and_guests(self):
        (vid, _), = self.variants(1)
        self.set_stock(vid, 50)
        phone = self.new_phone()
        with self.daily_limit(5):
            signed_in = self.guest_order([(vid, 3)], phone=phone, headers=self.new_account())
            guest_same_phone = self.guest_order([(vid, 3)], phone="+84" + phone[1:])  # same number, other spelling
            guest_other_phone = self.guest_order([(vid, 3)], phone=self.new_phone())
        self.assertEqual(signed_in.status_code, 201, signed_in.text)
        self.assertEqual((guest_same_phone.status_code, guest_same_phone.json()["detail"]),
                         (422, "daily_quantity_limit"))
        self.assertEqual(guest_other_phone.status_code, 201, guest_other_phone.text)

    def test_orders_older_than_24_hours_do_not_count(self):
        (vid, _), = self.variants(1)
        self.set_stock(vid, 50)
        phone = self.new_phone()
        with self.daily_limit(5):
            first = self.guest_order([(vid, 3)], phone=phone)
            with self.db() as db:
                db.execute("UPDATE shop_orders SET created_at = CURRENT_TIMESTAMP - INTERVAL '25 hours' WHERE id = %s",
                           (first.json()["order_id"],))
            later = self.guest_order([(vid, 3)], phone=phone)
        self.assertEqual(later.status_code, 201, later.text)

    def test_quote_counts_the_account_but_does_not_reveal_a_phones_purchases(self):
        (vid, _), = self.variants(1)
        self.set_stock(vid, 50)
        phone, auth = self.new_phone(), self.new_account()
        items = [{"variant_id": vid, "quantity": 3}]
        with self.daily_limit(5):
            self.assertEqual(self.guest_order([(vid, 3)], phone=phone).status_code, 201)
            self.assertEqual(self.guest_order([(vid, 3)], phone=self.new_phone(), headers=auth).status_code, 201)
            by_phone = self.client.post("/api/orders/quote", json={"items": items, "phone": phone})
            order = self.guest_order([(vid, 3)], phone=phone)
            by_account = self.client.post("/api/orders/quote", headers=auth, json={"items": items})
        self.assertEqual(by_phone.status_code, 200, by_phone.text)  # anyone can send any phone to a quote
        self.assertEqual((order.status_code, order.json()["detail"]), (422, "daily_quantity_limit"))
        self.assertEqual((by_account.status_code, by_account.json()["detail"]), (422, "daily_quantity_limit"))

    def test_retrying_the_order_that_reached_the_daily_limit_returns_it(self):
        # A lost response is retried with the same order_id: the order already counts itself, so the retry must not
        # be checked against the limit again (the customer would think a placed order failed)
        (vid, _), (other, _) = self.variants(2)
        self.set_stock(vid, 50)
        self.set_stock(other, 50)
        body = {"order_id": str(uuid.uuid4()),  # 5 units, within the guest cap of 3 per variant
                "items": [{"variant_id": vid, "quantity": 3}, {"variant_id": other, "quantity": 2}],
                "recipient": "Guest Tester", "phone": self.new_phone(), "address": "3 Test Street, Q1"}
        with self.daily_limit(5):
            first = self.client.post("/api/orders", json=body)
            retry = self.client.post("/api/orders", json=body)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(retry.status_code, 201, retry.text)
        self.assertEqual(retry.json()["order_id"], body["order_id"])
        self.assertEqual(retry.json()["total"], first.json()["total"])
        self.assertEqual((self.stock(vid), self.stock(other)), (47, 48))  # taken once

    def test_guests_with_different_phones_do_not_share_a_daily_budget(self):
        # Guests have no account (NULL): it must never match another guest's NULL
        (vid, _), = self.variants(1)
        self.set_stock(vid, 50)
        with self.daily_limit(5):
            results = [self.guest_order([(vid, 3)], phone=self.new_phone()).status_code for _ in range(3)]
        self.assertEqual(results, [201, 201, 201])

    def test_phone_spellings_outside_the_vietnamese_format_are_rejected(self):
        # "84...", "0084..." and padded numbers would each count as another customer for the per-phone limits
        (vid, _), = self.variants(1)
        items = [{"variant_id": vid, "quantity": 1}]
        for phone in ("84912345678", "0084912345678", "+0912345678", "00912345678", "091234567", "+840912345678"):
            with self.subTest(phone=phone):
                response = self.client.post("/api/orders/quote", json={"items": items, "phone": phone})
                self.assertEqual(response.status_code, 422, response.text)

    def test_signed_in_customers_are_not_held_to_the_guest_cap(self):
        (vid, _), = self.variants(1)
        self.set_stock(vid, 50)
        self.assertEqual(self.website_order([(vid, 4)]).status_code, 201)

    # ---------------------------------------------------------------- internal API

    # ---------------------------------------------------------------- per-IP rate limit (deployments without nginx)

    def test_rate_limit_matches_nginx_and_keys_on_the_proxys_hop(self):
        import main
        main._buckets.clear()
        self.addCleanup(main._buckets.clear)
        bad_login = {"username": "nobody_rate", "password": "wrong-password-1"}

        def login(forwarded):
            return self.client.post("/api/auth/login", json=bad_login,
                                    headers={"X-Forwarded-For": forwarded}).status_code

        self.assertEqual([login("203.0.113.5") for _ in range(8)], [401] * 8)  # off without RATE_LIMIT
        with mock.patch.dict(os.environ, {"RATE_LIMIT": "1"}):
            main._buckets.clear()
            self.assertEqual([login("203.0.113.5") for _ in range(7)], [401] * 6 + [429])  # 1 + burst 5, as nginx
            self.assertEqual(login("10.0.0.1, 203.0.113.5"), 429)  # a hop the client added in front changes nothing
            self.assertEqual(login("203.0.113.5, 203.0.113.9"), 401)  # another client, as the proxy saw it
            logout = [self.client.post("/api/auth/logout", headers={"X-Forwarded-For": "203.0.113.5"}).status_code
                      for _ in range(3)]
            (vid, _), = self.variants(1)
            quotes = [self.client.post("/api/orders/quote", headers={"X-Forwarded-For": "203.0.113.7"},
                                       json={"items": [{"variant_id": vid, "quantity": 1}]}).status_code
                      for _ in range(7)]
        self.assertNotIn(429, logout)
        self.assertEqual(quotes, [200] * 6 + [429])

    def test_rate_limit_refills_at_the_configured_rate(self):
        import main
        self.addCleanup(main._buckets.clear)
        main._buckets.clear()
        self.assertEqual([main.allow_request("auth", "ip", 0.0) for _ in range(7)], [True] * 6 + [False])
        self.assertFalse(main.allow_request("auth", "ip", 11.0))  # 5 per minute: one every 12 s
        self.assertTrue(main.allow_request("auth", "ip", 12.5))
        self.assertFalse(main.allow_request("auth", "ip", 12.5))
        self.assertEqual([main.allow_request("auth", "ip", 600.0) for _ in range(7)], [True] * 6 + [False])  # capped
        self.assertEqual([main.rate_zone(p) for p in ("/chat/stream", "/chat/session", "/api/auth/logout", "/")],
                         ["chat", "chat", None, None])

    def test_internal_api_requires_the_token(self):
        self.assertEqual(self.client.get("/internal/catalog").status_code, 401)
        self.assertEqual(self.client.get("/internal/catalog", headers={"X-Internal-Token": "wrong"}).status_code, 401)
        ok = self.client.get("/internal/catalog", headers={"X-Internal-Token": "test-internal-token"})
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["variants"])
        with mock.patch.dict(os.environ, {"INTERNAL_TOKEN": ""}):
            disabled = self.client.get("/internal/catalog", headers={"X-Internal-Token": ""})
        self.assertEqual(disabled.status_code, 503)

    def test_internal_api_reads_a_website_order_for_the_agent(self):
        (vid, _), (other, _) = self.variants(2)
        self.set_stock(vid, 50)
        self.set_stock(other, 50)
        placed = self.guest_order([(vid, 2), (other, 1)])
        self.assertEqual(placed.status_code, 201, placed.text)
        order_id = placed.json()["order_id"]
        token = {"X-Internal-Token": "test-internal-token"}
        found = self.client.get(f"/internal/shop-orders/{order_id}", headers=token)
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json(), {"order_id": order_id, "recipient": "Guest Tester",
                                        "total": placed.json()["total"], "units": 3})
        self.assertEqual(self.client.get(f"/internal/shop-orders/{uuid.uuid4()}", headers=token).status_code, 404)
        self.assertEqual(self.client.get("/internal/shop-orders/not-a-uuid", headers=token).status_code, 422)
        self.assertEqual(self.client.get(f"/internal/shop-orders/{order_id}").status_code, 401)

    def test_internal_api_is_not_in_public_openapi(self):
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertFalse([p for p in paths if p.startswith("/internal")])

    def test_policy_saved_even_when_rabbitmq_is_down(self):
        import policies
        markdown = "# Chính sách thử\n\nNội dung thử.\n"
        with mock.patch.object(policies, "publish_update", return_value=False) as publish:
            response = self.client.put("/internal/policies/chinh-sach-thu", json={"markdown": markdown},
                                       headers={"X-Internal-Token": "test-internal-token"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()["title"], response.json()["published"]), ("Chính sách thử", False))
        publish.assert_called_once_with("chinh-sach-thu")
        self.assertEqual(self.client.get("/api/policies/chinh-sach-thu").json()["markdown"], markdown)


if __name__ == "__main__":
    unittest.main()
