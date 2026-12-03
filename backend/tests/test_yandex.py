import asyncio
import json
import time
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web
from fastapi.testclient import TestClient

from app.main import app
from app.parser import yandex_parser
from app.sender import yandex_sender


FORM_ID = "abcdef0123456789abcdef01"
URL = f"https://forms.yandex.ru/cloud/{FORM_ID}/"


def demo_data():
    return json.loads(Path(yandex_parser.__file__).with_name("demo_yandex.json").read_text(encoding="utf-8"))


def test_offline_demo_parse_job_and_debug(monkeypatch):
    monkeypatch.setenv("FORMSYNTH_TEST_MODE", "1")

    def deny_network(*args, **kwargs):
        raise AssertionError("Тестовый режим открыл HTTP-сессию")

    monkeypatch.setattr("aiohttp.ClientSession", deny_network)
    with TestClient(app) as client:
        form = client.post("/api/forms/parse", json={"url": "demo-yandex"}).json()["form"]
        assert form["provider"] == "yandex"
        assert form["form_id"] == "demo-yandex"
        assert [(q["qtype"], q["page_index"]) for q in form["questions"]] == [
            ("single", 0), ("multi", 0), ("single", 1), ("text", 1), ("textarea", 1),
        ]
        question = form["questions"][0]
        assert question["required"]
        assert question["options"][0]["value"] == "Да"
        assert question["options"][0]["provider_value"] == "yes"
        debug = client.get("/api/forms/debug", params={"url": "demo-yandex"}).json()
        assert debug["provider"] == "yandex"
        assert len(debug["pages"]) == 2
        assert client.post("/api/forms/parse", json={"url": URL}).json()["success"] is False

        config = {**form, "url": "demo-yandex", "total": 2, "min_delay": 0, "max_delay": 0}
        job_url = start_and_wait(client, config)
        job = client.get(job_url).json()
        assert (job["status"], job["success_count"], job["error_count"]) == ("completed", 2, 0)
        logs = client.get(job_url + "/logs").json()
        answers = [json.loads(log["message"].split(": ", 1)[1]) for log in logs
                   if log["message"].startswith("Тестовый ответ #")]
        assert len(answers) == 2
        assert all(set(answer) == {q["entry_id"] for q in form["questions"]} for answer in answers)
        assert all(answer[question["entry_id"]] in (["yes"], ["no"]) for answer in answers)


def start_and_wait(client, config):
    response = client.post("/api/jobs/start", json={"config": config})
    assert response.status_code == 200, response.json()
    job_url = f"/api/jobs/{response.json()['job']['id']}"
    for _ in range(100):
        if client.get(job_url).json()["finished_at"]:
            return job_url
        time.sleep(0.01)
    pytest.fail("Задача не завершилась")


@pytest.mark.parametrize("route", ["cloud", "u"])
def test_online_job_uses_sender_for_its_yandex_link(monkeypatch, route):
    monkeypatch.delenv("FORMSYNTH_TEST_MODE", raising=False)
    read = AsyncMock(return_value=demo_data() | {"id": FORM_ID})
    submit = AsyncMock(return_value=True)
    monkeypatch.setattr(yandex_parser, "fetch_form", read)
    monkeypatch.setattr("app.jobs.job_manager.submit_yandex_response", submit)
    browser = MagicMock()
    browser.submit = AsyncMock(return_value=123)
    browser.close = AsyncMock()
    monkeypatch.setattr("app.jobs.job_manager.PersonalFormBrowser", lambda *args: browser)
    url = f"https://forms.yandex.ru/{route}/{FORM_ID.upper()}?iframe=1"
    with TestClient(app) as client:
        form = client.post("/api/forms/parse", json={"url": url}).json()["form"]
        assert form["can_submit"] is True
        read.assert_awaited_once_with(FORM_ID)
        config = {**form, "url": url, "total": 1, "min_delay": 0, "max_delay": 0}
        job_url = start_and_wait(client, config)
        assert client.get(job_url).json()["success_count"] == 1
        logs = client.get(job_url + "/logs").json()
        assert not any("Локальная генерация" in log["message"] for log in logs)
        config["form_id"] = "0" * 24
        assert client.post("/api/jobs/start", json={"config": config}).status_code == 400
        config.update(url="demo-yandex", form_id="demo-yandex")
        assert client.post("/api/jobs/start", json={"config": config}).status_code == 400
    if route == "cloud":
        browser.submit.assert_not_awaited()
        assert submit.await_count == 1
        assert submit.await_args.args[0] == FORM_ID
    else:
        submit.assert_not_awaited()
        browser.submit.assert_awaited_once()
        browser.close.assert_awaited_once()


def test_personal_job_stops_after_unconfirmed_submit(monkeypatch):
    monkeypatch.delenv("FORMSYNTH_TEST_MODE", raising=False)
    browser = MagicMock()
    browser.submit = AsyncMock(side_effect=RuntimeError("Нет подтверждения Яндекса"))
    browser.close = AsyncMock()
    monkeypatch.setattr("app.jobs.job_manager.PersonalFormBrowser", lambda *args: browser)
    form = yandex_parser.parse_yandex_data(demo_data(), FORM_ID, can_submit=True)
    with TestClient(app) as client:
        job_url = start_and_wait(client, {
            **form.model_dump(), "url": URL.replace("/cloud/", "/u/"), "total": 3,
            "min_delay": 0, "max_delay": 0, "concurrency": 3,
        })
        job = client.get(job_url).json()
        assert (job["status"], job["progress"], job["success_count"], job["error_count"]) == ("failed", 1, 0, 1)
        browser.submit.assert_awaited_once()
        browser.close.assert_awaited_once()


def test_personal_prefill_encodes_each_question_type():
    from urllib.parse import parse_qs, urlsplit
    from app.sender.yandex_browser import prefilled_url
    url = prefilled_url(FORM_ID, {"choice": ["a", "b"], "flag": False, "text": "а&б + в",
                                 "scale": [{"row": "r", "column": "c"}]})
    assert parse_qs(urlsplit(url).query) == {
        "choice": ["a", "b"], "flag": ["False"], "text": ["а&б + в"], "scale[r]": ["r_c"],
    }
    with pytest.raises(ValueError, match="32 000"):
        prefilled_url(FORM_ID, {"text": "я" * 6000})


@pytest.mark.parametrize("url", [
    f"http://forms.yandex.ru/u/{FORM_ID}/",
    f"https://forms.yandex.ru.evil.org/u/{FORM_ID}/",
    f"https://forms.yandex.ru@evil.org/u/{FORM_ID}/",
    f"https://forms.yandex.ru:444/u/{FORM_ID}/",
    f"https://forms.yandex.ru/u/{FORM_ID}/edit",
    f"https://forms.yandex.ru/u/{FORM_ID}/?key=secret",
])
def test_rejects_non_public_links_without_network(monkeypatch, url):
    monkeypatch.delenv("FORMSYNTH_TEST_MODE", raising=False)
    read = AsyncMock()
    monkeypatch.setattr(yandex_parser, "fetch_form", read)
    with TestClient(app) as client:
        assert client.post("/api/forms/parse", json={"url": url}).json()["success"] is False
        config = {"url": url, "form_id": FORM_ID, "questions": []}
        assert client.post("/api/jobs/start", json={"config": config}).status_code == 400
    read.assert_not_awaited()


@pytest.mark.parametrize("change", ["page_condition", "question_condition", "file", "captcha", "hidden"])
def test_unsupported_form_structures_are_reported(monkeypatch, change):
    monkeypatch.delenv("FORMSYNTH_TEST_MODE", raising=False)
    data = deepcopy(demo_data())
    page = data["pages"][0]
    question = page["items"][-1]
    if change == "page_condition":
        page["conditions"] = [{"operator": "and", "items": [{}]}]
    elif change == "question_condition":
        question["conditions"] = [{"operator": "and", "items": [{}]}]
    elif change == "hidden":
        question["hidden"] = True
    else:
        question["type"] = change
    monkeypatch.setattr(yandex_parser, "fetch_form", AsyncMock(return_value=data | {"id": FORM_ID}))
    with TestClient(app) as client:
        result = client.post("/api/forms/parse", json={"url": URL}).json()
        assert result["success"] is False
        assert "Яндекс" in result["error"]
        assert client.get("/api/forms/debug", params={"url": URL}).json()["pages"] == data["pages"]


def test_missing_required_yandex_answer_is_counted_as_error(monkeypatch):
    monkeypatch.setenv("FORMSYNTH_TEST_MODE", "1")
    with TestClient(app) as client:
        form = client.post("/api/forms/parse", json={"url": "demo-yandex"}).json()["form"]
        form["questions"][0]["enabled"] = False
        job_url = start_and_wait(client, {
            **form, "url": "demo-yandex", "total": 1, "min_delay": 0, "max_delay": 0,
        })
        job = client.get(job_url).json()
        assert (job["success_count"], job["error_count"]) == (0, 1)
        assert any("Участвовать в занятии?" in log["message"] and log["level"] == "ERROR"
                   for log in client.get(job_url + "/logs").json())


@pytest.mark.parametrize("label, expected", [("Да", True), ("Нет", False)])
def test_boolean_and_matrix_generate_provider_values(label, expected):
    data = {"pages": [
        {"items": [{"id": "consent", "type": "boolean", "label": "Согласие"}]},
        {"items": [{"id": "message", "type": "comment", "label": "Пояснение"}]},
        {"items": [{
            "id": "rating", "type": "matrix", "label": "Оценка по шкале",
            "rows": [{"id": "r1", "label": "Первый"}, {"id": "r2", "label": "Второй"}],
            "columns": [{"id": "c1", "label": "Низкая"}, {"id": "c2", "label": "Высокая"}],
        }]},
    ]}
    form = yandex_parser.parse_yandex_data(data, FORM_ID, can_submit=False)
    consent, first, second = form.questions
    assert [q.page_index for q in form.questions] == [0, 2, 2]
    assert first.entry_id != second.entry_id
    choices = {"entry.consent": label, f"entry.{first.entry_id}": "Высокая", f"entry.{second.entry_id}": "Низкая"}
    assert yandex_sender.build_payload(choices, form.questions) == {
        "consent": expected, "rating": [{"row": "r1", "column": "c2"}, {"row": "r2", "column": "c1"}],
    }
    choices.pop(f"entry.{second.entry_id}")
    with pytest.raises(ValueError, match="Оценка по шкале"):
        yandex_sender.build_payload(choices, form.questions)
    assert yandex_sender.build_payload({"entry.consent": label}, form.questions) == {"consent": expected}


def test_required_boolean_only_offers_affirmative_option():
    data = {"pages": [{"items": [{
        "id": "consent", "type": "boolean", "label": "Согласие",
        "validations": [{"type": "required"}],
    }]}]}
    question, = yandex_parser.parse_yandex_data(data, FORM_ID, can_submit=False).questions
    assert question.required
    assert [option.value for option in question.options] == ["Да"]


def test_yandex_http_contract_on_local_receiver(monkeypatch):
    async def scenario():
        requests = []
        form = yandex_parser.parse_yandex_data(demo_data(), FORM_ID, can_submit=True)
        first, multi, _, text, paragraph = form.questions
        generated = {
            f"entry.{first.entry_id}": "Да",
            f"entry.{multi.entry_id}": ["Python", "Робототехника"],
            f"entry.{text.entry_id}": "Учебный ответ",
            f"entry.{paragraph.entry_id}": "Комментарий\nВторая строка",
        }

        async def handler(request):
            if request.method == "GET":
                return web.json_response(demo_data() | {"id": FORM_ID})
            requests.append(await request.json())
            if len(requests) == 1:
                return web.json_response({"answer_id": 42})
            if len(requests) == 2:
                return web.json_response({"answer_id": None})
            return web.json_response({"code": "invalid_fields"}, status=400)

        receiver = web.Application()
        receiver.router.add_route("*", f"/surveys/{FORM_ID}/form", handler)
        runner = web.AppRunner(receiver)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = runner.addresses[0][1]
            monkeypatch.setattr(yandex_parser, "YANDEX_API", f"http://127.0.0.1:{port}")
            assert (await yandex_parser.fetch_form(FORM_ID))["id"] == FORM_ID
            payload = yandex_sender.build_payload(generated, form.questions)
            assert payload == {
                first.entry_id: ["yes"], multi.entry_id: ["python", "robotics"],
                text.entry_id: "Учебный ответ", paragraph.entry_id: "Комментарий\nВторая строка",
            }
            log = AsyncMock()
            for expected in [True, False, False]:
                assert await yandex_sender.submit_yandex_response(FORM_ID, payload, index=1, log_cb=log) is expected
            assert requests == [payload] * 3
        finally:
            await runner.cleanup()

    asyncio.run(scenario())
