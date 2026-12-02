import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.parser.form_parser import _parse_load_data, parse_form


@pytest.fixture
def demo_client(monkeypatch):
    monkeypatch.setenv("FORMSYNTH_TEST_MODE", "1")

    def deny_network(*args, **kwargs):
        raise AssertionError("Тестовый режим открыл HTTP-сессию")

    monkeypatch.setattr("aiohttp.ClientSession", deny_network)
    with TestClient(app) as client:
        yield client


def test_parser_preserves_string_title_and_description_from_form_metadata():
    form_info = ["Описание опроса", [], None, None, None, None, None, None, "Много букв"]
    form = _parse_load_data([None, form_info], "fixture")
    assert form.title == "Много букв"
    assert form.description == "Описание опроса"


@pytest.mark.parametrize("url, first_request", [
    ("https://docs.google.com/forms/d/editor-id/edit?usp=drivesdk",
     "https://docs.google.com/forms/d/editor-id/viewform"),
    ("https://forms.gle/test-code", "https://forms.gle/test-code"),
])
def test_public_form_id_comes_from_redirect_target(monkeypatch, url, first_request):
    monkeypatch.delenv("FORMSYNTH_TEST_MODE", raising=False)
    html = (Path(__file__).parents[1] / "app" / "parser" / "demo_form.html").read_text(encoding="utf-8")

    async def read_html():
        return html

    @asynccontextmanager
    async def get(request_url, **kwargs):
        assert request_url == first_request
        yield SimpleNamespace(status=200, url="https://docs.google.com/forms/d/e/respondent-id/viewform",
                              text=read_html)

    @asynccontextmanager
    async def session(**kwargs):
        yield SimpleNamespace(get=get)

    monkeypatch.setattr("aiohttp.ClientSession", session)
    assert asyncio.run(parse_form(url)).form_id == "respondent-id"


def test_demo_parse_and_debug_use_fixture(demo_client):
    assert demo_client.get("/api/mode").json() == {"test_mode": True}
    response = demo_client.post("/api/forms/parse", json={"url": "demo"}).json()
    assert response["success"] is True
    form = response["form"]
    questions = form["questions"]
    assert [(q["qtype"], q["page_index"]) for q in questions] == [
        ("single", 0), ("text", 0), ("multi", 1), ("single", 2), ("textarea", 2),
    ]
    assert questions[0]["required"] is True
    assert questions[0]["options"][1]["go_to_page"] == 2
    assert demo_client.get("/api/forms/debug", params={"url": "demo"}).json()["nodes"][0]["title"] == "Сценарий"
    denied = demo_client.post("/api/forms/parse", json={"url": "https://docs.google.com/forms/d/e/demo/viewform"}).json()
    assert denied["success"] is False
    assert "demo" in denied["error"]
    assert demo_client.get("/api/forms/debug", params={"url": "https://docs.google.com/forms/d/e/demo/viewform"}).status_code == 400


def test_demo_job_and_late_websocket(demo_client):
    form = demo_client.post("/api/forms/parse", json={"url": "demo"}).json()["form"]
    response = demo_client.post("/api/jobs/start", json={"config": {
        **form, "url": "demo", "form_id": "imported-form", "total": 2, "min_delay": 0, "max_delay": 0,
    }})
    job_url = f"/api/jobs/{response.json()['job']['id']}"
    for _ in range(50):
        job = demo_client.get(job_url).json()
        if job["finished_at"]:
            break
        time.sleep(0.01)
    assert job["status"] == "completed"
    assert job["success_count"] == job["progress"] == 2
    logs = demo_client.get(job_url + "/logs").json()
    payloads = [json.loads(log["message"].split(": ", 1)[1]) for log in logs
                if log["message"].startswith("Тестовый ответ #")]
    assert len(payloads) == 2
    assert all(len(payload) == 5 for payload in payloads)
    with demo_client.websocket_connect(job_url.replace("/api/", "/api/ws/") + "/logs") as ws:
        snapshot = ws.receive_json()
    assert snapshot["type"] == "snapshot"
    assert snapshot["status"]["status"] == "completed"
    assert snapshot["logs"] == logs
    assert demo_client.post(job_url + "/resume").status_code == 409
