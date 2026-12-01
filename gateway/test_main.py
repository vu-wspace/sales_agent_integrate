"""Gateway routing without real upstreams: httpx.MockTransport plays the back-end and the agent.
Run: python -m unittest -v   (needs fastapi and httpx, see requirements.txt)"""
import json
import unittest

import httpx
from fastapi.testclient import TestClient

import main


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.seen = []
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.use_upstream(self.echo)

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def use_upstream(self, handler):
        main.app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def echo(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        # A streamed body, like a real upstream: the gateway reads it with aiter_raw
        body = json.dumps({"path": request.url.path, "query": request.url.query.decode()}).encode()
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=httpx.ByteStream(body))

    def test_api_is_forwarded_to_the_back_end_with_method_query_body_and_auth(self):
        response = self.client.post("/api/orders?x=1", json={"a": 1}, headers={
            "Authorization": "Bearer t", "Proxy-Authorization": "Basic secret", "Upgrade": "websocket"})
        self.assertEqual(response.status_code, 200)
        upstream = self.seen[0]
        self.assertEqual((upstream.method, str(upstream.url)), ("POST", f"{main.BACKEND_URL}/api/orders?x=1"))
        self.assertEqual(json.loads(upstream.content), {"a": 1})
        self.assertEqual(upstream.headers["authorization"], "Bearer t")
        # Hop-by-hop headers describe the client's connection and must not reach the back-end
        self.assertNotIn("proxy-authorization", upstream.headers)
        self.assertNotIn("upgrade", upstream.headers)

    def test_chat_goes_to_the_agent_and_streams_its_events_back(self):
        events = [b'data: {"type": "start"}\n\n', b'data: {"type": "token", "text": "Xin "}\n\n',
                  b'data: {"type": "done"}\n\n']

        async def body():
            for event in events:
                yield event

        def agent(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body())
        self.use_upstream(agent)
        response = self.client.post("/chat/stream", json={"message": "hi"})
        self.assertEqual(str(self.seen[0].url), f"{main.AGENT_URL}/chat/stream")
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        self.assertEqual(response.content, b"".join(events))

    def test_chat_session_goes_to_the_agent_session_endpoint(self):
        response = self.client.post("/chat/session", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((self.seen[0].method, str(self.seen[0].url)), ("POST", f"{main.AGENT_URL}/session"))
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_chat_session_does_not_forward_the_callers_body(self):
        # end_thread_id would delete someone's conversation; customer_token would reveal a customer's name
        self.client.post("/chat/session", content=b'{"end_thread_id": "victim", "customer_token": "c1.sig"}',
                         headers={"Content-Type": "text/plain"})
        upstream = self.seen[0]
        self.assertEqual(upstream.content, b"{}")
        self.assertEqual(upstream.headers["content-type"], "application/json")

    def test_checkout_outcomes_go_to_the_agent_with_their_body(self):
        for path, upstream_path, body in [("/chat/order-placed", "/order/placed", {"thread_id": "t", "order_id": "o"}),
                                          ("/chat/order-cancel", "/order/cancel", {"thread_id": "t"})]:
            with self.subTest(path=path):
                self.seen.clear()
                self.assertEqual(self.client.post(path, json=body).status_code, 200)
                self.assertEqual(str(self.seen[0].url), f"{main.AGENT_URL}{upstream_path}")
                self.assertEqual(json.loads(self.seen[0].content), body)

    def test_internal_and_agent_only_routes_are_not_exposed(self):
        for method, path in [("GET", "/internal/catalog"), ("POST", "/order"), ("POST", "/session"),
                             ("GET", "/api/../internal/catalog")]:
            with self.subTest(path=path):
                self.assertEqual(self.client.request(method, path).status_code, 404)
        self.assertFalse([r for r in self.seen if "/internal" in r.url.path or r.url.path in ("/order", "/session")])

    def test_unreachable_upstream_gives_502_json(self):
        def down(request):
            raise httpx.ConnectError("connection refused", request=request)
        self.use_upstream(down)
        response = self.client.post("/chat/stream", json={"message": "hi"})
        self.assertEqual(response.status_code, 502)
        self.assertIn("Upstream unavailable", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
