"""Read a published Yandex Form through its documented respondent API."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import aiohttp

from app.models.schemas import Option, ParsedForm, Question, YandexMatrixRow

DEMO_YANDEX = "demo-yandex"
YANDEX_API = "https://api.forms.yandex.net/v1"
_HOST = "forms.yandex.ru"
_PUBLIC_PATH = re.compile(r"/(u|cloud)/([0-9a-fA-F]{24})/?")
_CHOICE_TYPES = {"radio": "single", "dropdown": "single", "checkbox": "multi"}


@dataclass(frozen=True)
class YandexLink:
    form_id: str
    can_submit: bool


def parse_yandex_link(url: str) -> YandexLink | None:
    parts = urlsplit(url.strip())
    if parts.hostname != _HOST:
        return None
    match = _PUBLIC_PATH.fullmatch(parts.path)
    if parts.scheme != "https" or parts.netloc.lower() != _HOST or not match:
        raise ValueError("Укажите публичную HTTPS-ссылку на Яндекс Форму в формате /u/ID/ или /cloud/ID/")
    if "key" in parse_qs(parts.query, keep_blank_values=True):
        raise ValueError("Персональные ссылки Яндекс Форм с ключом пока не поддерживаются")
    return YandexLink(match[2].lower(), can_submit=match[1] == "cloud")


def form_endpoint(form_id: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{24}", form_id):
        raise ValueError("Некорректный ID Яндекс Формы")
    return f"{YANDEX_API}/surveys/{form_id}/form"


async def fetch_form(form_id: str) -> dict:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.get(form_endpoint(form_id), allow_redirects=False) as response:
            if response.status in (401, 403, 404, 422):
                raise ValueError(f"Яндекс Форма недоступна (HTTP {response.status}). Проверьте публикацию и публичный доступ.")
            if response.status != 200:
                raise ConnectionError(f"Яндекс Формы: HTTP {response.status} при загрузке")
            data = await response.json()
    if not isinstance(data, dict) or data.get("id") != form_id:
        raise ValueError("Яндекс Формы вернули данные с другим ID или неизвестной структурой")
    return data


def read_demo() -> dict:
    return json.loads(Path(__file__).with_name("demo_yandex.json").read_text(encoding="utf-8"))


def parse_yandex_data(data: dict, form_id: str, *, can_submit: bool) -> ParsedForm:
    if data.get("conditions") or data.get("iframe"):
        raise ValueError("Яндекс Формы: условия отправки и режим «только в iframe» пока не поддерживаются")
    pages = data.get("pages")
    if not isinstance(pages, list):
        raise ValueError("Яндекс Формы: в ответе API отсутствует список страниц")

    questions = []
    for index, page in enumerate(pages):
        if page.get("conditions"):
            raise ValueError(f"Яндекс Формы: условия показа страницы {index + 1} пока не поддерживаются")
        for item in page["items"]:
            if item.get("type") == "comment":
                continue
            questions.extend(_parse_question(item, index))
    if not questions:
        raise ValueError("Яндекс Форма не содержит вопросов для генерации")
    if len({question.entry_id for question in questions}) != len(questions):
        raise ValueError("Яндекс Формы: идентификаторы вопросов должны быть уникальными")

    return ParsedForm(
        form_id=form_id, provider="yandex", can_submit=can_submit,
        title=data.get("name") or "Яндекс Форма", questions=questions,
    )


def _static_options(items: list[dict], title: str) -> list[Option]:
    options = [Option(value=choice["label"], provider_value=choice["id"]) for choice in items]
    if (not options or any(not option.value or not option.provider_value for option in options)
            or len({option.value for option in options}) != len(options)
            or len({option.provider_value for option in options}) != len(options)):
        raise ValueError(f"Яндекс Формы: вопрос «{title}» требует статических уникальных вариантов ответа")
    return options


def _parse_question(item: dict, page_index: int) -> list[Question]:
    entry_id = item.get("id")
    if not isinstance(entry_id, str) or not entry_id:
        raise ValueError("Яндекс Формы: у вопроса отсутствует идентификатор")
    title = item.get("label") or entry_id
    if item.get("conditions") or item.get("hidden"):
        raise ValueError(f"Яндекс Формы: скрытый или условный вопрос «{title}» пока не поддерживается")
    validations = {rule["type"] for rule in item.get("validations", [])}
    if validations - {"required"}:
        raise ValueError(f"Яндекс Формы: дополнительные правила проверки вопроса «{title}» пока не поддерживаются")

    required = "required" in validations
    description = item.get("comment")
    options = []
    kind = item.get("type")
    if kind == "string" and not item.get("visual_editor"):
        qtype = "textarea" if item.get("multiline") else "text"
    elif kind == "enum" and item.get("widget") in _CHOICE_TYPES:
        qtype = _CHOICE_TYPES[item["widget"]]
        options = _static_options(item.get("items", []), title)
    elif kind == "boolean":
        qtype = "single"
        options = [Option(value="Да", provider_value="true")]
        if not required:
            options.append(Option(value="Нет", provider_value="false"))
    elif kind == "matrix":
        rows = item.get("rows", [])
        if not rows or any(not row.get("id") for row in rows):
            raise ValueError(f"Яндекс Формы: отсутствуют критерии шкалы «{title}»")
        options = _static_options(item.get("columns", []), title)
        return [
            Question(
                id=f"{entry_id}:{row['id']}", entry_id=f"{entry_id}:{row['id']}",
                title=f"{title} — {row['label']}", description=description,
                qtype="single", required=required, options=[option.model_copy() for option in options],
                page_index=page_index,
                yandex_matrix_row=YandexMatrixRow(question_id=entry_id, row_id=row["id"], title=title),
            )
            for row in rows
        ]
    else:
        raise ValueError(f"Яндекс Формы: тип вопроса «{title}» ({kind}) пока не поддерживается")

    return [Question(
        id=entry_id, entry_id=entry_id, title=title, description=description,
        qtype=qtype, required=required, options=options, page_index=page_index,
        yandex_boolean=kind == "boolean",
    )]
