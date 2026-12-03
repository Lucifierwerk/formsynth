"""
In-memory job manager.
Runs submission jobs as asyncio tasks with full lifecycle control.
"""
from __future__ import annotations
import asyncio
import json
import random
from datetime import datetime
from typing import Optional
from app.models.schemas import Job, JobConfig, JobStatus
from app.generator.response_generator import ResponseGenerator
from app.parser.yandex_parser import DEMO_YANDEX, YandexLink
from app.sender.form_sender import submit_response
from app.sender.yandex_sender import build_payload, submit_yandex_response
from app.sender.yandex_browser import PersonalFormBrowser
from app.testing import test_mode_enabled

S = JobStatus

# ─── Simple log store ─────────────────────────────────────────────────────────

class LogStore:
    def __init__(self, max_size: int = 500):
        self._logs: list[dict] = []
        self._max = max_size

    def append(self, level: str, message: str, job_id: str) -> dict:
        entry = {
            "ts": datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "level": level,
            "message": message,
            "job_id": job_id,
        }
        self._logs.append(entry)
        if len(self._logs) > self._max:
            self._logs = self._logs[-self._max:]
        return entry

    def get_all(self) -> list[dict]:
        return list(self._logs)


# ─── Job Manager ─────────────────────────────────────────────────────────────

class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._pause_events: dict[str, asyncio.Event] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}
        self.logs: LogStore = LogStore()
        # WebSocket broadcast callback injected from ws_manager
        self._broadcast_cb = None

    def set_broadcast(self, cb) -> None:
        self._broadcast_cb = cb

    # ── CRUD ─────────────────────────────────────────────────────────────────

    def create_job(self, config: JobConfig) -> Job:
        job = Job(config=config, total=config.total)
        self._jobs[job.id] = job
        self._pause_events[job.id] = asyncio.Event()
        self._pause_events[job.id].set()  # not paused initially
        self._cancel_events[job.id] = asyncio.Event()
        return job

    def get_job(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        return list(self._jobs.values())

    # ── Commands ─────────────────────────────────────────────────────────────

    def start_job(self, job_id: str, *, yandex: YandexLink | None = None) -> None:
        job = self._jobs[job_id]
        job.status = S.RUNNING
        job.started_at = datetime.utcnow()
        task = asyncio.create_task(self._run(job_id, yandex))
        self._tasks[job_id] = task

    def pause_job(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.status != S.RUNNING:
            return False
        self._pause_events[job_id].clear()
        job.status = S.PAUSED
        return True

    def resume_job(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.status != S.PAUSED:
            return False
        self._pause_events[job_id].set()
        job.status = S.RUNNING
        return True

    def stop_job(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.status not in (S.RUNNING, S.PAUSED):
            return False
        self._cancel_events[job_id].set()
        self._pause_events[job_id].set()
        job.status = S.CANCELLED
        return True

    # ── Internal runner ───────────────────────────────────────────────────────

    async def _log(self, job_id: str, level: str, message: str) -> None:
        entry = self.logs.append(level, message, job_id)
        if self._broadcast_cb:
            await self._broadcast_cb(job_id, {"type": "log", **entry})

    def job_progress(self, job_id: str) -> dict:
        job = self._jobs[job_id]
        return {
            "status": job.status,
            "progress": job.progress,
            "total": job.total,
            "success_count": job.success_count,
            "error_count": job.error_count,
        }

    async def publish_status(self, job_id: str) -> None:
        if self._broadcast_cb:
            await self._broadcast_cb(job_id, {"type": "status", **self.job_progress(job_id)})

    async def _run(self, job_id: str, yandex: YandexLink | None) -> None:
        job = self._jobs[job_id]
        cfg = job.config
        gen = ResponseGenerator(cfg)
        submit_url = f"https://docs.google.com/forms/d/e/{cfg.form_id}/formResponse"
        demo = test_mode_enabled()
        personal_browser = PersonalFormBrowser(yandex.form_id) if yandex and yandex.personal and not demo else None
        use_yandex_payload = yandex is not None or cfg.url.strip() == DEMO_YANDEX
        ready = self._pause_events[job_id]
        cancelled = self._cancel_events[job_id]
        concurrency = 1 if personal_browser else cfg.concurrency
        sem = asyncio.Semaphore(concurrency)

        async def wait_delay(delay: float) -> None:
            if delay <= 0 or cancelled.is_set():
                return
            try:
                await asyncio.wait_for(cancelled.wait(), timeout=delay)
            except TimeoutError:
                pass

        async def submit(payload: dict, index: int) -> bool:
            if use_yandex_payload:
                try:
                    payload = build_payload(payload, cfg.questions)
                except ValueError as exc:
                    await self._log(job_id, "ERROR", f"Ответ #{index}: {exc}")
                    return False
            if demo:
                await self._log(job_id, "SUCCESS", f"Тестовый ответ #{index}: {json.dumps(payload, ensure_ascii=False)}")
                return True

            await self._log(job_id, "INFO", f"Отправка ответа #{index}/{cfg.total}")

            async def log_cb(level: str, msg: str) -> None:
                await self._log(job_id, level, msg)

            if personal_browser:
                try:
                    answer_id = await personal_browser.submit(payload)
                except Exception as exc:
                    job.error_count += 1
                    job.progress += 1
                    await self._log(job_id, "ERROR", f"Ответ #{index}: {exc}")
                    raise
                await self._log(job_id, "SUCCESS", f"Ответ #{index} принят Яндекс Формами (ID {answer_id})")
                return True
            if yandex:
                return await submit_yandex_response(yandex.form_id, payload, index=index, log_cb=log_cb)
            return await submit_response(
                submit_url,
                payload,
                questions=cfg.questions,
                page_transitions=cfg.page_transitions or None,
                retry_count=cfg.retry_count,
                index=index,
                log_cb=log_cb,
            )

        async def _send_one(idx: int) -> None:
            async with sem:
                await ready.wait()
                if cancelled.is_set():
                    return

                ok = await submit(gen.generate_response(), idx + 1)
                if ok:
                    job.success_count += 1
                else:
                    job.error_count += 1
                job.progress += 1
                await self.publish_status(job_id)
                await wait_delay(random.uniform(cfg.min_delay, cfg.max_delay))

        try:
            mode = "Тестовый запуск" if demo else "Задача запущена"
            if personal_browser:
                mode = "Отправка через страницу личной Яндекс Формы"
            await self._log(job_id, "INFO", f"{mode} — {cfg.total} ответов, параллельность {concurrency}")
            batch_size = cfg.batch_size or cfg.total
            for start in range(0, cfg.total, batch_size):
                if cancelled.is_set():
                    break
                end = min(start + batch_size, cfg.total)
                if personal_browser:
                    # One page and one confirmation at a time. An uncertain POST stops the batch.
                    for i in range(start, end):
                        if cancelled.is_set():
                            break
                        await _send_one(i)
                else:
                    async with asyncio.TaskGroup() as batch:
                        for i in range(start, end):
                            batch.create_task(_send_one(i))
                if end < cfg.total and not cancelled.is_set():
                    await self._log(job_id, "INFO", f"Пауза {cfg.batch_pause} с после {end} ответов")
                    await wait_delay(cfg.batch_pause)

            if cancelled.is_set():
                await self._log(job_id, "WARNING", "Задача отменена пользователем")
            else:
                job.status = S.COMPLETED
                await self._log(job_id, "SUCCESS", f"Задача завершена — ✓ {job.success_count}, ✗ {job.error_count}")
        except Exception as exc:
            if not cancelled.is_set():
                job.status = S.FAILED
            await self._log(job_id, "ERROR", f"Ошибка задачи: {exc!r}")
        finally:
            if personal_browser:
                await personal_browser.close()
            job.finished_at = datetime.utcnow()
            await self.publish_status(job_id)
            self._pause_events.pop(job_id, None)
            self._cancel_events.pop(job_id, None)
            self._tasks.pop(job_id, None)


# Singleton
job_manager = JobManager()
