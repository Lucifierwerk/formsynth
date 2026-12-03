"""Submit personal forms through the respondent UI with Yandex's documented URL prefill."""
import asyncio
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import Error as BrowserError, sync_playwright


def prefilled_url(form_id, payload):
    if not re.fullmatch(r"[0-9a-f]{24}", form_id):
        raise ValueError("Некорректный ID Яндекс Формы")
    params = []
    for field, value in payload.items():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    row = item["row"]
                    params.append((f"{field}[{row}]", f"{row}_{item['column']}"))
                else:
                    params.append((field, item))
        else:
            params.append((field, str(value)))
    url = f"https://forms.yandex.ru/u/{form_id}/?{urlencode(params)}"
    if len(url) > 32000:
        raise ValueError("Ответ превышает предел предзаполнения Яндекса в 32 000 символов")
    return url


class PersonalFormBrowser:
    """One respondent session per job. Keep Playwright on its owning thread (including Windows)."""

    def __init__(self, form_id):
        self.form_id = form_id
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.driver = None
        self.page = None

    async def submit(self, payload):
        return await asyncio.get_running_loop().run_in_executor(self.worker, self._submit, payload)

    def _submit(self, payload):
        url = prefilled_url(self.form_id, payload)
        if self.page is None:
            if os.environ.get("RENDER") == "true":
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(Path(__file__).resolve().parents[2] / ".render-browsers")
            self.driver = sync_playwright().start()
            try:
                browser = self.driver.chromium.launch()
            except BrowserError as exc:
                if "Executable doesn't exist" in str(exc):
                    raise RuntimeError("В окружении запуска отсутствует бинарный файл Chromium") from exc
                missing = re.findall(r"(lib[\w.-]+\.so(?:\.\d+)*)[^\n]*(?:not found|cannot open shared object file)", str(exc))
                if missing:
                    raise RuntimeError(f"Для Chromium отсутствуют библиотеки: {', '.join(sorted(set(missing)))}") from exc
                raise RuntimeError("Не удалось запустить Chromium. Проверьте системные библиотеки Playwright.") from exc
            self.page = browser.new_page(locale="ru-RU", service_workers="block")
            self.page.set_default_timeout(15000)
        page = self.page
        endpoint = "https://forms.yandex.ru/u/gateway/root/form/postSurvey"
        released = False
        mismatch = False
        submitting = False

        def guard(route):
            nonlocal released, mismatch
            request = route.request
            parts = urlsplit(request.url)
            # The browser runs on the backend. Restrict destinations, including subresources.
            host = parts.hostname or ""
            if parts.scheme != "https" or not any(
                host == domain or host.endswith("." + domain)
                for domain in ("yandex.ru", "yandex.net", "yastatic.net", "yastatic-net.ru")
            ):
                route.abort()
                return
            if submitting and host == "forms.yandex.ru" and request.method == "POST" and request.url != endpoint:
                route.abort()
                return
            if request.url == endpoint and request.method == "POST":
                data = request.post_data_json or {}
                if not submitting or released or data.get("surveyId") != self.form_id or data.get("values") != payload:
                    mismatch = True
                    route.abort()
                    return
                released = True
            route.continue_()

        page.route("**/*", guard)
        try:
            page.goto(url, wait_until="domcontentloaded")
            action = page.locator("form .SurveyPage-Buttons button.g-button_view_action")
            action.wait_for()
            while action.get_attribute("type") != "submit":
                previous = page.locator("form").inner_text()
                action.click()
                page.wait_for_function("old => document.querySelector('form')?.innerText !== old", arg=previous)
            submitting = True
            with page.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as confirmation:
                action.click()
            response = confirmation.value
            if not released or not response.ok:
                raise RuntimeError(f"Яндекс не подтвердил ответ (HTTP {response.status})")
            result = response.json()
            answer_id = result.get("answer_id") if isinstance(result, dict) else None
            if type(answer_id) is not int or answer_id <= 0:
                raise RuntimeError("Яндекс не вернул ID ответа")
            return answer_id
        except BrowserError as exc:
            if mismatch:
                raise RuntimeError("Поля на странице отличаются от сгенерированного ответа. Разберите форму заново.") from exc
            raise RuntimeError("Не удалось пройти страницы формы или получить подтверждение от Яндекса") from exc
        finally:
            page.unroute("**/*", guard)

    async def close(self):
        try:
            if self.driver:
                await asyncio.get_running_loop().run_in_executor(self.worker, self.driver.stop)
        finally:
            self.worker.shutdown()
