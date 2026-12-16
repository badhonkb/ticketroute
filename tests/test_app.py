"""Integration checks using the bundled Kaggle classifier and a temporary database."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from app import create_app, database


PASSWORD = "ticket-demo"


class TicketDeskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.path = Path(cls.temp.name) / "desk.sqlite3"
        cls.app = create_app(cls.path)
        cls.startup = TestClient(cls.app)
        cls.startup.__enter__()
        cls.addClassCleanup(cls.startup.__exit__, None, None, None)

    def login(self, role="employee"):
        client = TestClient(self.app)
        self.addCleanup(client.close)
        result = client.post("/api/session", json={
            "email": f"{role}@ticketdesk.example", "password": PASSWORD,
        })
        self.assertEqual(result.status_code, 200)
        self.assertIn("httponly", result.headers["set-cookie"].lower())
        return client

    def submit(self, client, subject, description, key=None):
        return client.post("/api/tickets", json={
            "subject": subject, "description": description, "requestId": str(key or uuid4()),
        })

    def update(self, client, ticket, queue, status, note=""):
        return client.patch(f"/api/tickets/{ticket['id']}", json={
            "queue": queue, "status": status, "note": note, "revision": ticket["revision"],
        })

    def test_assets_login_session_logout(self):
        with TestClient(self.app) as guest:
            self.assertEqual(guest.get("/").status_code, 200)
            self.assertIn("text/javascript", guest.get("/assets/ui.js").headers["content-type"])
            self.assertEqual(guest.get("/api/tickets").status_code, 401)
            self.assertEqual(guest.post("/api/session", json={
                "email": "agent@ticketdesk.example", "password": "wrong",
            }).status_code, 401)
            self.assertEqual(guest.post("/api/session", json={
                "email": "agent@ticketdesk.example", "password": PASSWORD,
            }, headers={"Origin": "https://other.example"}).status_code, 403)
        client = self.login()
        self.assertEqual(client.get("/api/session").json()["role"], "employee")
        old_token = client.cookies.get("ticketdesk_session")
        self.assertEqual(client.delete("/api/session").status_code, 204)
        client.cookies.set("ticketdesk_session", old_token)
        self.assertEqual(client.get("/api/session").status_code, 401)

    def test_roles_and_ticket_scope(self):
        employee, noor, agent = self.login(), self.login("noor"), self.login("agent")
        self.assertTrue(all(ticket["requester"] == "Maya Sen" for ticket in employee.get("/api/tickets").json()))
        self.assertTrue(all(ticket["requester"] == "Noor Alam" for ticket in noor.get("/api/tickets").json()))
        self.assertEqual(employee.get("/api/tickets/1051").status_code, 404)
        self.assertEqual(noor.get("/api/tickets/1052").status_code, 404)
        self.assertEqual(agent.get("/api/tickets/1051").status_code, 200)
        self.assertEqual(self.submit(agent, "Title", "Ticket text").status_code, 403)
        ticket = agent.get("/api/tickets/1052").json()
        self.assertEqual(self.update(employee, ticket, "EOL", "assigned").status_code, 403)
        private_fields = {"confidence", "reviewReason", "revision", "modelVersion"}
        self.assertTrue(private_fields.isdisjoint(employee.get("/api/tickets/1052").json()))

    def test_signup_creates_an_employee_and_supports_sign_in_after_restart(self):
        profile = {"name": "New Employee", "email": "New.Employee@example.com", "password": "test-password-42"}
        with TestClient(self.app) as employee:
            self.assertEqual(employee.post("/api/accounts", json={**profile, "role": "agent"}).status_code, 422)
            self.assertEqual(employee.post("/api/accounts", json={**profile, "email": "invalid"}).status_code, 422)
            self.assertEqual(employee.post("/api/accounts", json={**profile, "password": "short"}).status_code, 422)
            registered = employee.post("/api/accounts", json=profile)
            self.assertEqual(registered.status_code, 201)
            self.assertEqual(registered.json(), {"name": profile["name"], "email": profile["email"].lower(), "role": "employee"})
            self.assertIn("httponly", registered.headers["set-cookie"].lower())
            self.assertEqual(employee.get("/api/session").json(), registered.json())
            self.assertEqual(employee.get("/api/analytics").status_code, 403)
            self.assertEqual(employee.get("/api/tickets").json(), [])
            duplicate = employee.post("/api/accounts", json={**profile, "email": profile["email"].lower()})
            self.assertEqual(duplicate.status_code, 409)
            ticket = self.submit(employee, "Printer goes offline", "My printer disconnects from the office network.")
            self.assertEqual(ticket.status_code, 201)
            self.assertEqual(employee.delete("/api/session").status_code, 204)

        with database(self.path) as db:
            row = db.execute("SELECT salt, password_hash FROM accounts WHERE email = ?", (profile["email"],)).fetchone()
            self.assertEqual(len(row["salt"]), 16)
            self.assertEqual(len(row["password_hash"]), 32)
            self.assertNotEqual(row["password_hash"], profile["password"].encode())

        with TestClient(create_app(self.path)) as restarted:
            creds = {field: profile[field] for field in ("email", "password")}
            self.assertEqual(restarted.post("/api/session", json=creds).status_code, 200)
            self.assertEqual([item["id"] for item in restarted.get("/api/tickets").json()], [ticket.json()["id"]])

    def test_actual_model_auto_route_and_input_validation(self):
        employee, agent = self.login(), self.login("agent")
        self.assertEqual(self.submit(employee, "   ", "Test").status_code, 422)
        self.assertEqual(self.submit(employee, "X" * 101, "Test").status_code, 422)
        self.assertEqual(self.submit(employee, "Subject", "X" * 2001).status_code, 422)
        response = self.submit(employee, "Outlook mailbox stopped syncing", "New messages appear in the web inbox.")
        self.assertEqual(response.status_code, 201)
        ticket = agent.get(f"/api/tickets/{response.json()['id']}").json()
        self.assertEqual((ticket["status"], ticket["queue"], ticket["route"]), ("assigned", "General Support", "auto"))
        self.assertAlmostEqual(ticket["confidence"], 0.5060957817590582)
        self.assertEqual(ticket["events"][-1]["actor"], "ML routing")

    def test_routing_analytics_access_and_totals(self):
        with TestClient(self.app) as guest:
            self.assertEqual(guest.get("/api/analytics").status_code, 401)
        employee, agent = self.login(), self.login("agent")
        self.assertEqual(employee.get("/api/analytics").status_code, 403)

        response = agent.get("/api/analytics")
        self.assertEqual(response.status_code, 200)
        report = response.json()
        summary = report["summary"]
        tickets = agent.get("/api/tickets").json()
        self.assertEqual(summary["total"], len(tickets))
        self.assertEqual(summary["total"], summary["auto_assigned"] + summary["manual_review"])
        for status in ("total", "open", "resolved"):
            self.assertEqual(summary[status], sum(queue[status] for queue in report["queues"]))
        self.assertEqual(summary["manual_review"], sum(row["total"] for row in report["review_reasons"]))
        for route, field in (("auto", "mean_auto_confidence"), ("review", "mean_review_confidence")):
            scores = [ticket["confidence"] for ticket in tickets if ticket["route"] == route]
            self.assertAlmostEqual(summary[field], sum(scores) / len(scores))
        hours = [(ticket["resolvedAt"] - ticket["openedAt"]) / 3_600_000
                 for ticket in tickets if ticket["status"] == "resolved"]
        self.assertAlmostEqual(summary["mean_resolution_hours"], sum(hours) / len(hours))

    def test_review_override_resolution_reopen_and_stale_edit(self):
        employee, agent = self.login(), self.login("agent")
        before = agent.get("/api/analytics").json()["summary"]
        response = self.submit(employee, "Retire a workstation", "The device has reached end of life.")
        self.assertEqual(response.json()["status"], "review")
        ticket_url = f"/api/tickets/{response.json()['id']}"
        ticket = agent.get(ticket_url).json()
        self.assertEqual(ticket["reviewReason"], "explicit_eol")
        self.assertEqual(self.update(agent, ticket, "Unknown", "assigned").status_code, 422)
        self.assertEqual(self.update(agent, ticket, "EOL", "resolved").status_code, 422)
        assigned = self.update(agent, ticket, "EOL", "progress", "Preparing collection.").json()
        self.assertEqual((assigned["queue"], assigned["overrides"], assigned["route"]), ("EOL", 1, "review"))
        self.assertEqual(self.update(agent, ticket, "EOL", "assigned").status_code, 409)
        resolved = self.update(agent, assigned, "EOL", "resolved", "Collected and retired.").json()
        requester_view = employee.get(ticket_url).json()
        self.assertEqual(requester_view["resolution"], "Collected and retired.")
        self.assertEqual(requester_view["events"][-2]["note"], "Preparing collection.")
        self.assertIsNotNone(resolved["resolvedAt"])
        after = agent.get("/api/analytics").json()["summary"]
        for field in ("total", "resolved", "manual_review", "overridden"):
            self.assertEqual(after[field], before[field] + 1)
        self.assertEqual(after["awaiting_review"], before["awaiting_review"])
        reopened = self.update(agent, resolved, "EOL", "progress", "Reopened for inventory check.").json()
        self.assertIsNone(reopened["resolvedAt"])
        self.assertEqual(reopened["resolution"], "")
        self.assertEqual(self.update(agent, reopened, "", "review").json()["queue"], "")

    def test_concurrent_retry_and_database_restart(self):
        employee = self.login()
        key = uuid4()
        token = employee.cookies.get("ticketdesk_session")

        def request_same_ticket():
            with TestClient(self.app) as client:
                client.cookies.set("ticketdesk_session", token)
                return self.submit(client, "Repeat-safe submission", "The room printer disappeared.", key)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: request_same_ticket(), range(2)))
        self.assertEqual(sorted([first.status_code, second.status_code]), [200, 201])
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(self.submit(employee, "Changed subject", "The room printer disappeared.", key).status_code, 409)

        with TestClient(create_app(self.path)) as restarted:
            restarted.cookies.set("ticketdesk_session", token)
            ticket_url = f"/api/tickets/{first.json()['id']}"
            self.assertEqual(restarted.get(ticket_url).json()["subject"], "Repeat-safe submission")
            self.assertEqual(sum(item["subject"] == "Repeat-safe submission" for item in restarted.get("/api/tickets").json()), 1)


if __name__ == "__main__":
    unittest.main()
