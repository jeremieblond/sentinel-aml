from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db, ingestion
from app.main import create_app
from app.service import Service
from app.settings import ROOT, Settings

PASSWORD = "test-password-123"
FIXTURES = Path(__file__).parent / "fixtures"
SCENARIOS = {"A": ("scenario_a_normal.csv", "C-1001"), "B": ("scenario_b_structuring.csv", "C-1002"),
             "C": ("scenario_c_cross_border_incomplete.csv", "C-1003"), "D": ("scenario_d_prompt_injection.csv", "C-1004")}


def base_settings(path: Path, **changes) -> Settings:
    return replace(Settings(db_path=path, demo_password=PASSWORD, seed_demo=False), **changes)


@pytest.fixture(scope="session")
def demo_db(tmp_path_factory) -> Path:
    """The full demo dataset, imported once and copied for each test."""
    path = tmp_path_factory.mktemp("demo") / "demo.db"
    service = Service(base_settings(path, seed_demo=True))
    service.start()
    conn = service.connect()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    return path


@pytest.fixture
def service(demo_db, tmp_path) -> Service:
    shutil.copy(demo_db, tmp_path / "s.db")
    return Service(base_settings(tmp_path / "s.db"))


@pytest.fixture
def conn(service):
    connection = service.connect()
    yield connection
    connection.close()


@pytest.fixture
def empty(tmp_path) -> Service:
    service = Service(base_settings(tmp_path / "e.db"))
    service.start()
    return service


class Browser:
    """A signed-in HTTP client that sends the CSRF token, like the web interface."""

    def __init__(self, app):
        self.client = TestClient(app, base_url="http://localhost")
        self.csrf = ""

    def login(self, username: str, password: str = PASSWORD):
        response = self.client.post("/api/login", json={"username": username, "password": password})
        self.csrf = response.json().get("csrf", "") if response.status_code == 200 else ""
        return response

    def get(self, url):
        return self.client.get(url)

    def post(self, url, body=None, file=None):
        headers = {"X-CSRF-Token": self.csrf}
        if file:
            return self.client.post(url, files={"file": file}, headers=headers)
        return self.client.post(url, json=body or {}, headers=headers)

    def put(self, url, body):
        return self.client.put(url, json=body, headers={"X-CSRF-Token": self.csrf})


@pytest.fixture
def app(demo_db, tmp_path):
    shutil.copy(demo_db, tmp_path / "a.db")
    application = create_app(base_settings(tmp_path / "a.db"))
    application.state.service.start()
    return application


@pytest.fixture
def as_user(app):
    def sign_in(username: str) -> Browser:
        browser = Browser(app)
        assert browser.login(username).status_code == 200
        return browser
    return sign_in


def import_scenario(service: Service, letter: str) -> list:
    """Import one scenario alone into an empty database and return its alerts."""
    name, _ = SCENARIOS[letter]
    connection = service.connect()
    config, _ = service.config(connection)
    with db.write(connection):
        ingestion.import_customers(connection, (ROOT / "data" / "customers.csv").read_bytes(), 1000)
        report = ingestion.validate_transactions(
            connection, (ROOT / "data" / "scenarios" / name).read_bytes(), name, set(config.fx_to_eur), 10_000)
        ingestion.import_transactions(connection, report, "analyst")
    service.run_detection(connection, "analyst")
    alerts = connection.execute("SELECT * FROM alerts ORDER BY score DESC").fetchall()
    connection.close()
    return alerts


def fixture_answer(letter: str) -> dict:
    return json.loads((FIXTURES / f"ai_answer_scenario_{letter}.json").read_text(encoding="utf-8"))


class FakeAnthropic(httpx.MockTransport):
    """Stands in for the Messages API: same request and response format, scripted answers."""

    def __init__(self, *answers, status: int = 200, stop_reason: str = "end_turn"):
        self.answers, self.status, self.stop_reason = list(answers), status, stop_reason
        self.requests: list[httpx.Request] = []
        super().__init__(self._reply)

    def _reply(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return httpx.Response(self.status, json={"stop_reason": self.stop_reason,
                                                 "content": [{"type": "text", "text": text}]})
