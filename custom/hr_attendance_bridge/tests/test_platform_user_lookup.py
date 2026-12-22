# -*- coding: utf-8 -*-

import base64
import hashlib
import hmac
import json
import time
from unittest.mock import patch

from odoo.tests.common import HttpCase, JsonRpcException, new_test_user, tagged

SECRET = "test-only-platform-lookup-secret"
ROUTE = "/platform/users/lookup"


def sign(claims, secret=SECRET, alg="HS256"):
    def encode(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    head = encode(json.dumps({"alg": alg, "typ": "JWT"}).encode())
    body = encode(json.dumps(claims).encode())
    digest = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256)
    return f"{head}.{body}.{encode(digest.digest())}"


@tagged("post_install", "-at_install")
class TestPlatformUserLookup(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env,
            login="lookup.ngoc",
            name="Đỗ Thị Ngọc Lookup",
            email="ngoc.mail@example.com",
            groups="base.group_user",
        )
        cls.other = new_test_user(
            cls.env, login="lookup.binh", name="Trần Bình Lookup", groups="base.group_user"
        )
        cls.portal = new_test_user(
            cls.env, login="lookup.portal", name="Portal Lookup", groups="base.group_portal"
        )
        cls.archived = new_test_user(
            cls.env, login="lookup.archived", name="Archived Lookup", groups="base.group_user"
        )
        cls.archived.active = False

    def setUp(self):
        super().setUp()
        env_patch = patch.dict("os.environ", {"ODOO_AGENT_TOKEN_SECRET": SECRET})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def _claims(self, **changes):
        claims = {
            "iss": "platform",
            "aud": "odoo-bridge",
            "scope": "odoo.users.lookup",
            "exp": int(time.time()) + 60,
        }
        claims.update(changes)
        return {key: value for key, value in claims.items() if value is not None}

    def _post(self, body, token=None):
        headers = {"Content-Type": "application/json"}
        if token is None:
            token = sign(self._claims())
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = body if isinstance(body, str) else json.dumps(body)
        return self.url_open(ROUTE, data=data, headers=headers)

    def _logins(self, body):
        response = self._post(body)
        self.assertEqual(response.status_code, 200, response.text)
        return [user["login"] for user in response.json()["users"]]

    def test_search_by_name_login_and_email(self):
        for query in (
            "do thi ngoc",
            "Đỗ Thị NGỌC",
            "ngoc lookup",
            "lookup.ngoc",
            "ngoc.mail@example",
        ):
            with self.subTest(query=query):
                self.assertEqual(self._logins({"q": query}), ["lookup.ngoc"])
        self.assertEqual(self._logins({"q": "no such person lookup"}), [])

    def test_only_active_internal_users_and_only_named_fields(self):
        response = self._post({"q": "lookup"}).json()
        self.assertEqual(
            {user["login"] for user in response["users"]}, {"lookup.ngoc", "lookup.binh"}
        )
        self.assertFalse(response["has_more"])
        ngoc = next(u for u in response["users"] if u["login"] == "lookup.ngoc")
        self.assertEqual(
            ngoc,
            {
                "odoo_uid": self.user.id,
                "name": "Đỗ Thị Ngọc Lookup",
                "login": "lookup.ngoc",
                "email": "ngoc.mail@example.com",
            },
        )

    def test_one_user_by_uid(self):
        self.assertEqual(self._logins({"odoo_uid": self.user.id}), ["lookup.ngoc"])
        superuser = self.env.ref("base.user_root").id
        for uid in (self.portal.id, self.archived.id, superuser, 2**31 - 1):
            with self.subTest(uid=uid):
                self.assertEqual(self._logins({"odoo_uid": uid}), [])

    def test_limit_reports_more(self):
        response = self._post({"q": "lookup", "limit": 1}).json()
        self.assertEqual(len(response["users"]), 1)
        self.assertTrue(response["has_more"])

    def test_bad_input_is_400(self):
        for body in (
            {"q": 5},
            {"q": "x" * 101},
            {"limit": 0},
            {"limit": 51},
            {"limit": True},
            {"odoo_uid": "66"},
            {"odoo_uid": 0},
            {"odoo_uid": True},
            {"odoo_uid": 2**31},
            {"odoo_uid": self.user.id, "q": "x"},
            {"groups": "all"},
            "[]",
            "not json",
        ):
            with self.subTest(body=body):
                self.assertEqual(self._post(body).status_code, 400)

    def test_token_must_be_the_platform_lookup_token(self):
        now = int(time.time())
        delegation = {
            "aud": "odoo-agent",
            "sub": "platform-user",
            "odoo_uid": self.env.ref("base.user_admin").id,
        }
        bad_tokens = {
            "missing": "",
            "garbage": "a.b.c",
            "wrong secret": sign(self._claims(), secret="other"),
            "alg none": sign(self._claims(), alg="none"),
            "user delegation token": sign(self._claims(**delegation, scope="odoo.chat")),
            "delegation token with our scope": sign(self._claims(**delegation)),
            "wrong issuer": sign(self._claims(iss="odoo-agent")),
            "wrong scope": sign(self._claims(scope="attendance.lookup")),
            "no scope": sign(self._claims(scope=None)),
            "expired": sign(self._claims(exp=now - 1)),
            "lives too long": sign(self._claims(exp=now + 300)),
            "no expiry": sign(self._claims(exp=None)),
        }
        for label, token in bad_tokens.items():
            with self.subTest(label):
                response = self._post({"q": "lookup"}, token=token)
                self.assertEqual(response.status_code, 401)
                self.assertNotIn("users", response.json())

    def test_lookup_token_opens_no_user_route(self):
        # Even with a sub and a uid, aud odoo-bridge is not a delegation token.
        token = sign(self._claims(sub="platform-user", odoo_uid=self.user.id))
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.url_open("/whoami", headers=headers).status_code, 401)
        self.assertEqual(self.url_open("/employees", headers=headers).status_code, 401)

    def test_delegation_token_still_opens_whoami(self):
        token = sign(
            {
                "aud": "odoo-agent",
                "sub": "platform-user",
                "odoo_uid": self.user.id,
                "exp": int(time.time()) + 300,
            }
        )
        response = self.url_open("/whoami", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["odoo_uid"], self.user.id)

    def test_logged_in_users_cannot_call_the_lookup_over_rpc(self):
        self.authenticate("lookup.ngoc", "lookup.ngoc")
        with self.assertRaises(JsonRpcException):
            self.make_jsonrpc_request(
                "/web/dataset/call_kw/hr.attendance.bridge/_lookup_platform_users",
                {
                    "model": "hr.attendance.bridge",
                    "method": "_lookup_platform_users",
                    "args": [{}],
                    "kwargs": {},
                },
            )

    def test_no_configured_secret_is_401(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "hr_attendance_bridge.jwt_secret", False
        )
        with patch.dict("os.environ", {"ODOO_AGENT_TOKEN_SECRET": ""}):
            self.assertEqual(self._post({"q": "lookup"}).status_code, 401)
