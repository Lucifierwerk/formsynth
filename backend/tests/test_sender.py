import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.models.schemas import Option, Question
from app.sender.form_sender import _compute_visit_order, _group_by_page, submit_response


def test_submit_posts_only_visited_page_fields_and_retries():
    async def scenario():
        posts = []

        async def receive(request):
            posts.append(await request.post())
            return web.Response(status=503 if len(posts) == 1 else 200)

        app = web.Application()
        app.router.add_post("/formResponse", receive)
        questions = [
            Question(entry_id="101", title="Сценарий", qtype="single", options=[Option(value="Б", go_to_page=2)]),
            Question(entry_id="201", title="Раздел А", qtype="text", page_index=1),
            Question(entry_id="301", title="Раздел Б", qtype="multi", page_index=2),
        ]
        payload = {"entry.101": "Б", "entry.201": "Пропустить", "entry.301": ["Раз", "Два"]}
        async with TestServer(app) as server:
            assert await submit_response(str(server.make_url("/formResponse")), payload, questions, retry_count=1)

        assert len(posts) == 2
        for post in posts:
            assert post["entry.101"] == "Б"
            assert "entry.201" not in post
            assert post.getall("entry.301") == ["Раз", "Два"]
            assert post["pageHistory"] == "0,2"
            assert post["fbzx"] == posts[0]["fbzx"]

    asyncio.run(scenario())


def test_linear_path_and_section_transition():
    questions = [Question(entry_id=str(index), title=str(index), qtype="text", page_index=index)
                 for index in range(3)]
    pages = _group_by_page(questions)
    assert _compute_visit_order(pages, {}, [0, 1, 2]) == [0, 1, 2]
    assert _compute_visit_order(pages, {}, [0, 1, 2], {"0": 2, "2": -1}) == [0, 2]


def test_repeated_section_reports_invalid_navigation():
    with pytest.raises(ValueError, match="циклический переход"):
        _compute_visit_order({0: [], 1: []}, {}, [0, 1], {"0": 1, "1": 0})
