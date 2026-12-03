"""Convert generated values to the Yandex respondent API and submit once."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import aiohttp

from app.models.schemas import Question
from app.parser.yandex_parser import form_endpoint


def build_payload(generated: dict, questions: list[Question]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    matrix_rows: dict[str, list[str]] = defaultdict(list)
    matrix_answers: dict[str, list[dict[str, str]]] = defaultdict(list)
    matrix_titles = {}
    for question in questions:
        matrix = question.yandex_matrix_row
        if matrix:
            matrix_rows[matrix.question_id].append(matrix.row_id)
            matrix_titles[matrix.question_id] = matrix.title
        value = generated.get(f"entry.{question.entry_id}")
        if not value:
            if question.required:
                raise ValueError(f"Нет ответа на обязательный вопрос Яндекс Формы «{question.title}»")
            continue
        if question.qtype in ("text", "textarea"):
            payload[question.entry_id] = value
            continue
        ids = {option.value: option.provider_value for option in question.options}
        labels = [value] if question.qtype == "single" else value
        selected = [ids.get(label) for label in labels]
        if any(not choice_id for choice_id in selected):
            raise ValueError(f"Нет ID варианта Яндекс Формы в вопросе «{question.title}». Разберите форму заново.")
        if question.yandex_boolean:
            if selected[0] not in ("true", "false") or (question.required and selected[0] == "false"):
                raise ValueError(f"Недопустимый ответ на вопрос Яндекс Формы «{question.title}»")
            payload[question.entry_id] = selected[0] == "true"
        elif matrix:
            matrix_answers[matrix.question_id].append({"row": matrix.row_id, "column": selected[0]})
        else:
            payload[question.entry_id] = selected
    for question_id, ratings in matrix_answers.items():
        if len(ratings) != len(matrix_rows[question_id]):
            raise ValueError(f"Заполните все критерии шкалы Яндекс Формы «{matrix_titles[question_id]}»")
        payload[question_id] = ratings
    if not payload:
        raise ValueError("Ответ Яндекс Формы не содержит заполненных полей")
    return payload


async def submit_yandex_response(form_id: str, payload: dict, *, index: int, log_cb) -> bool:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.post(form_endpoint(form_id), json=payload, allow_redirects=False) as response:
                if response.status != 200:
                    await log_cb("ERROR", f"Ответ #{index}: Яндекс Формы вернули HTTP {response.status}")
                    return False
                result = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        await log_cb("ERROR", f"Ответ #{index}: не удалось подтвердить запись в Яндекс Форме")
        return False
    answer_id = result.get("answer_id") if isinstance(result, dict) else None
    if type(answer_id) is not int or answer_id <= 0:
        await log_cb("ERROR", f"Ответ #{index}: в подтверждении Яндекс Форм нет ID ответа")
        return False
    await log_cb("SUCCESS", f"Ответ #{index} принят Яндекс Формами (ID {answer_id})")
    return True
