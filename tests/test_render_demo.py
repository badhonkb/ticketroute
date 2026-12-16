import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app import COOKIE, WORKSPACE_COOKIE, create_app

ORIGIN = "https://ticketroute-demo.onrender.com"
PASSWORD = "ticket-demo"


class RenderDemoTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "seed.sqlite3"
        with patch.dict(os.environ, {"TICKETROUTE_HOSTED_DEMO": "1", "RENDER_EXTERNAL_URL": ORIGIN}):
            self.app = create_app(self.path)
        starter = TestClient(self.app)
        starter.__enter__()
        self.addCleanup(starter.__exit__, None, None, None)

    def login(self, browser, role):
        return browser.post("/api/session", json={
            "email": f"{role}@ticketdesk.example", "password": PASSWORD,
        }, headers={"Origin": ORIGIN})

    def test_proxy_origin_and_workspace_cookies(self):
        # Render terminates HTTPS at the edge. The worker can see plain HTTP.
        with TestClient(self.app) as browser:
            self.assertEqual(browser.get("/health").json(), {"status": "ok"})
            self.assertEqual(browser.get("/api/tickets").status_code, 401)
            rejected = browser.post("/api/session", json={
                "email": "employee@ticketdesk.example", "password": PASSWORD,
            }, headers={"Origin": "https://other.example"})
            self.assertEqual(rejected.status_code, 403)
            self.assertEqual(list((self.path.parent / "workspaces").glob("*.sqlite3")), [])
            result = self.login(browser, "employee")
            self.assertEqual(result.status_code, 200)
            cookies = result.headers.get_list("set-cookie")
            self.assertEqual(len(cookies), 2)
            for cookie in cookies:
                self.assertIn("secure", cookie.lower())
                self.assertIn("httponly", cookie.lower())
                self.assertIn("samesite=strict", cookie.lower())
            self.assertTrue(any(cookie.startswith(COOKIE + "=") for cookie in cookies))
            self.assertTrue(any(cookie.startswith(WORKSPACE_COOKIE + "=") for cookie in cookies))

    def test_browsers_are_isolated_and_can_switch_roles(self):
        with TestClient(self.app, base_url=ORIGIN) as first, TestClient(self.app, base_url=ORIGIN) as second:
            self.assertEqual(self.login(first, "employee").status_code, 200)
            self.assertEqual(self.login(second, "agent").status_code, 200)
            self.assertNotEqual(first.cookies.get(WORKSPACE_COOKIE), second.cookies.get(WORKSPACE_COOKIE))
            created = first.post("/api/tickets", json={
                "subject": "Sample device requires retirement",
                "description": "The device is end of life.",
                "requestId": str(uuid4()),
            }, headers={"Origin": ORIGIN})
            self.assertEqual(created.status_code, 201)
            ticket = f"/api/tickets/{created.json()['id']}"
            self.assertEqual(second.get(ticket).status_code, 404)
            first_workspace = first.cookies.get(WORKSPACE_COOKIE)
            self.assertEqual(first.delete("/api/session", headers={"Origin": ORIGIN}).status_code, 204)
            self.assertEqual(self.login(first, "agent").status_code, 200)
            self.assertEqual(first.cookies.get(WORKSPACE_COOKIE), first_workspace)
            found = first.get(ticket)
            self.assertEqual(found.status_code, 200)
            self.assertEqual(found.json()["reviewReason"], "explicit_eol")
            self.assertEqual(found.json()["subject"], "Sample device requires retirement")
            first_report, second_report = [browser.get("/api/analytics") for browser in (first, second)]
            for report in (first_report, second_report):
                self.assertEqual(report.status_code, 200)
            self.assertEqual(first_report.json()["summary"]["total"], second_report.json()["summary"]["total"] + 1)

    def test_signup_stays_in_the_current_browser_workspace(self):
        creds = {"email": "tester@example.com", "password": "test-password-42"}
        profile = {"name": "Demo Tester", **creds}
        headers = {"Origin": ORIGIN}
        with TestClient(self.app, base_url=ORIGIN) as first, TestClient(self.app, base_url=ORIGIN) as second:
            rejected = first.post("/api/accounts", json=profile, headers={"Origin": "https://other.example"})
            self.assertEqual(rejected.status_code, 403)
            reserved = first.post("/api/accounts", json={**profile, "email": "agent@ticketdesk.example"}, headers=headers)
            self.assertEqual(reserved.status_code, 409)
            self.assertEqual(list((self.path.parent / "workspaces").glob("*.sqlite3")), [])
            registered = first.post("/api/accounts", json=profile, headers=headers)
            self.assertEqual(registered.status_code, 201)
            workspace = first.cookies.get(WORKSPACE_COOKIE)
            self.assertIsNotNone(workspace)
            self.assertEqual(first.get("/api/session").json()["role"], "employee")
            self.assertEqual(first.delete("/api/session", headers=headers).status_code, 204)
            self.assertEqual(second.post("/api/session", json=creds, headers=headers).status_code, 401)
            self.assertEqual(first.post("/api/session", json=creds, headers=headers).status_code, 200)
            self.assertEqual(first.cookies.get(WORKSPACE_COOKIE), workspace)
