import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.jobs.job_manager import JobManager
from app.main import app
from app.models.schemas import JobConfig


def config(**overrides):
    values = dict(url="demo", form_id="demo", questions=[], total=4,
                  concurrency=3, min_delay=0, max_delay=0, batch_pause=0)
    return JobConfig(**(values | overrides))


@pytest.mark.parametrize("overrides", [
    {"concurrency": 0}, {"total": -1}, {"retry_count": -1},
    {"min_delay": 2, "max_delay": 1}, {"batch_size": -1},
])
def test_api_rejects_invalid_job_parameters(monkeypatch, overrides):
    async def submit(*args, **kwargs):
        return True

    monkeypatch.setattr("app.jobs.job_manager.submit_response", submit)
    with TestClient(app) as client:
        response = client.post("/api/jobs/start", json={"config": config(form_id="fixture").model_dump() | overrides})
    assert response.status_code == 422


def test_normal_mode_does_not_send_demo_url_to_previously_parsed_form(monkeypatch):
    monkeypatch.delenv("FORMSYNTH_TEST_MODE", raising=False)
    submit = AsyncMock(return_value=True)
    monkeypatch.setattr("app.jobs.job_manager.submit_response", submit)

    with TestClient(app) as client:
        response = client.post("/api/jobs/start", json={"config": config(form_id="previous-form").model_dump()})

    assert response.status_code == 400
    submit.assert_not_awaited()


def test_normal_mode_rejects_mismatched_google_respondent_id(monkeypatch):
    monkeypatch.delenv("FORMSYNTH_TEST_MODE", raising=False)
    submit = AsyncMock(return_value=True)
    monkeypatch.setattr("app.jobs.job_manager.submit_response", submit)
    cfg = config(url="https://docs.google.com/forms/d/e/expected/viewform", form_id="another-form")

    with TestClient(app) as client:
        assert client.post("/api/jobs/start", json={"config": cfg.model_dump()}).status_code == 400
    submit.assert_not_awaited()


def test_completed_job_cannot_return_to_running(monkeypatch):
    async def submit(*args, **kwargs):
        return True

    monkeypatch.setattr("app.jobs.job_manager.submit_response", submit)

    async def scenario():
        manager = JobManager()
        job = manager.create_job(config())
        manager.start_job(job.id)
        await manager._tasks[job.id]
        manager.pause_job(job.id)
        manager.resume_job(job.id)
        manager.stop_job(job.id)
        assert job.status == "completed"
        assert job.finished_at is not None

    asyncio.run(scenario())


def test_next_batch_waits_for_current_batch(monkeypatch):
    async def scenario():
        release = asyncio.Event()
        started = []

        async def submit(*args, index, **kwargs):
            started.append(index)
            if index == 1:
                await release.wait()
            return True

        monkeypatch.setattr("app.jobs.job_manager.submit_response", submit)
        manager = JobManager()
        job = manager.create_job(config(batch_size=2))
        manager.start_job(job.id)
        task = manager._tasks[job.id]
        try:
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert started == [1, 2]
        finally:
            release.set()
            await asyncio.wait_for(task, 1)
        assert started == [1, 2, 3, 4]
        assert job.progress == job.success_count == 4

    asyncio.run(scenario())


def test_pause_resume_and_stop_only_allow_started_responses_to_finish(monkeypatch):
    async def scenario():
        started = asyncio.Queue()
        release = asyncio.Semaphore(0)
        first_finished = asyncio.Event()

        async def submit(*args, index, **kwargs):
            started.put_nowait(index)
            await release.acquire()
            return index == 1

        async def broadcast(job_id, message):
            if message.get("progress") == 1:
                first_finished.set()

        monkeypatch.setattr("app.jobs.job_manager.submit_response", submit)
        manager = JobManager()
        manager.set_broadcast(broadcast)
        job = manager.create_job(config(concurrency=1, batch_size=1))
        manager.start_job(job.id)
        task = manager._tasks[job.id]
        assert await asyncio.wait_for(started.get(), 1) == 1
        assert manager.pause_job(job.id)
        release.release()
        await asyncio.wait_for(first_finished.wait(), 1)
        assert started.empty()
        assert job.status == "paused"
        assert manager.resume_job(job.id)
        assert await asyncio.wait_for(started.get(), 1) == 2
        assert manager.stop_job(job.id)
        release.release()
        await asyncio.wait_for(task, 1)
        assert job.status == "cancelled"
        assert (job.progress, job.success_count, job.error_count) == (2, 1, 1)
        assert started.empty()

    asyncio.run(scenario())
