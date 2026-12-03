"""
Google Forms parser.
Extracts FB_PUBLIC_LOAD_DATA_ from the form HTML and normalises it
into the internal schema.  No browser automation used.

Multi-section support: detects PAGE_BREAK nodes (type 8), assigns
page_index to every question, and parses go_to_page navigation for
branching (dropdown / radio) answers.
"""
from __future__ import annotations
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from loguru import logger
import aiohttp

from app.models.schemas import ParsedForm, Question, Option
from app.parser import yandex_parser
from app.testing import test_mode_enabled

# ── Question type codes inside FB_PUBLIC_LOAD_DATA_ ──────────────────────────
_QTYPE_MAP = {
    0: "short_text",   # SHORT_ANSWER
    1: "textarea",     # PARAGRAPH
    2: "single",       # MULTIPLE_CHOICE (radio)
    3: "single",       # DROPDOWN
    4: "multi",        # CHECKBOXES
    5: "scale",        # LINEAR_SCALE
    7: "single",       # GRID (treat as single)
    8: "page_break",   # PAGE_BREAK / section separator
    9: "date",
    10: "time",
}

_INTERNAL_MAP = {
    "short_text": "text",
    "textarea":   "textarea",
    "single":     "single",
    "multi":      "multi",
    "scale":      "single",
    "date":       "text",
    "time":       "text",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
}


# ── URL helpers ───────────────────────────────────────────────────────────────

_FORM_PATH = re.compile(
    r"(?P<base>/forms/(?:u/\d+/)?d/(?P<published>e/)?(?P<id>[A-Za-z0-9_-]+))"
    r"(?:/(?:edit|viewform|formResponse))?/?"
)


def _normalise_url(url: str) -> str:
    """Open the respondent view for a full link or follow a Google Forms short link."""
    parts = urlsplit(url.strip())
    if parts.scheme == "https":
        if parts.netloc == "forms.gle" and re.fullmatch(r"/[A-Za-z0-9_-]+/?", parts.path):
            return f"https://forms.gle{parts.path}"
        if parts.netloc == "docs.google.com" and (match := _FORM_PATH.fullmatch(parts.path)):
            return f"https://docs.google.com{match['base']}/viewform"
    raise ValueError("Укажите публичную HTTPS-ссылку на Google Forms или Яндекс Формы")


def _extract_form_id(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.netloc == "docs.google.com":
        match = _FORM_PATH.fullmatch(parts.path)
        if match and match["published"]:
            return match["id"]
    raise ValueError("Публичная ссылка на форму не найдена. Проверьте доступ для респондентов.")


def validate_google_job_url(url: str, form_id: str) -> None:
    parts = urlsplit(_normalise_url(url))
    if not re.fullmatch(r"[A-Za-z0-9_-]+", form_id):
        raise ValueError("Некорректный ID Google Forms")
    if parts.netloc == "docs.google.com":
        match = _FORM_PATH.fullmatch(parts.path)
        if match and match["published"] and match["id"] != form_id:
            raise ValueError("ID Google Forms не совпадает со ссылкой. Разберите форму заново.")


def _extract_load_data_raw(html: str) -> list | None:
    """Same as _extract_load_data but also returns the raw string for debugging."""
    pattern = r"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.+?\]);\s*</script"
    m = re.search(pattern, html, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            return None
    return None


def _extract_load_data(html: str) -> list | None:
    """Pull FB_PUBLIC_LOAD_DATA_ JSON from the page source."""
    pattern = r"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.+?\]);\s*</script"
    m = re.search(pattern, html, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError as exc:
            logger.warning(f"JSON decode error in FB_PUBLIC_LOAD_DATA_: {exc}")
    return None


async def _load_form_data(url: str) -> tuple[str, list]:
    if test_mode_enabled():
        if url.strip() != "demo":
            raise ValueError("В тестовом режиме введите demo для Google или demo-yandex для Яндекса")
        form_id = "demo"
        html = Path(__file__).with_name("demo_form.html").read_text(encoding="utf-8")
    else:
        if url.strip() == "demo":
            raise ValueError("Для demo запустите сервер с FORMSYNTH_TEST_MODE=1")
        view_url = _normalise_url(url)
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            async with session.get(
                view_url, allow_redirects=True, timeout=aiohttp.ClientTimeout(total=20),
            ) as response:
                if response.status != 200:
                    raise ConnectionError(f"HTTP {response.status} for {view_url}")
                form_id = _extract_form_id(str(response.url))
                html = await response.text()

    data = _extract_load_data(html)
    if data is None:
        raise ValueError("Не найдено FB_PUBLIC_LOAD_DATA_. Проверьте доступность формы по ссылке.")
    return form_id, data


# ── Navigation parsing ────────────────────────────────────────────────────────

def _parse_go_to_page(opt: list, section_id_to_page: dict[int, int]) -> int | None:
    """
    Extract go_to_page index from a raw option array.

    Google Forms stores branching targets at opt[4] (sometimes opt[3]).
    Known formats for the navigation field:
      - None / 0            → next page (no specific target)
      - section_id (int)    → go to that section
      - [section_id, type]  → type 1 = go_to, type 2 = submit
      - [[section_id, type], ...] → same but wrapped in outer list
    All section IDs are large integers that map to 0-based page indices
    via section_id_to_page.
    """
    if not section_id_to_page:
        return None

    def _resolve_id(cid: int) -> int | None:
        if cid == 0:
            return None     # "next section" — handled by sequential fallback
        if cid < 0:
            return -1       # "submit form"
        return section_id_to_page.get(cid)

    for idx in (4, 3, 2):
        if len(opt) <= idx:
            continue
        nav = opt[idx]
        if nav is None:
            continue

        # ── bare int ─────────────────────────────────────────────────────
        if isinstance(nav, (int, float)):
            nav_int = int(nav)
            if idx == 4:
                # opt[4] is the primary navigation field:
                # 0 = next section, negative = submit form, positive = jump.
                r = _resolve_id(nav_int)
                if r is not None:
                    return r
            else:
                # opt[2] and opt[3]: these can hold layout/type/ordering
                # flags that happen to be negative in non-branching questions.
                # Only treat as navigation if the value is a KNOWN section_id.
                # Negative bare ints here are NOT "submit form" signals.
                target = section_id_to_page.get(nav_int)
                if target is not None:
                    return target

        elif isinstance(nav, list) and nav:
            first = nav[0]

            # ── [section_id, goto_type] ───────────────────────────────────
            if isinstance(first, (int, float)):
                goto_type = nav[1] if len(nav) > 1 and isinstance(nav[1], (int, float)) else None
                if goto_type == 2:          # SUBMIT_FORM
                    return -1
                r = _resolve_id(int(first))
                if r is not None:
                    return r

            # ── [[section_id, goto_type], ...] ────────────────────────────
            elif isinstance(first, list) and first:
                inner_id   = first[0]
                inner_type = first[1] if len(first) > 1 else None
                if isinstance(inner_type, (int, float)) and int(inner_type) == 2:
                    return -1               # SUBMIT_FORM
                if isinstance(inner_id, (int, float)):
                    r = _resolve_id(int(inner_id))
                    if r is not None:
                        return r

    return None


# ── Question node parsing ─────────────────────────────────────────────────────

def _parse_question_node(
    node: list,
    page_index: int = 0,
    section_id_to_page: dict[int, int] | None = None,
) -> Question | None:
    """
    Parse a single question node from FB_PUBLIC_LOAD_DATA_.

    Node structure (simplified):
      [id, title, description, qtype_code, [entry_data, ...], ...]
    entry_data:
      [entry_id, option_list, ...]
    option (for single/multi):
      [value, image, is_default, ?, navigation_target?, ...]
    """
    try:
        title: str       = node[1] or ""
        description      = node[2] or None
        qtype_code: int  = node[3]
        entry_nodes: list = node[4]

        qtype_raw = _QTYPE_MAP.get(qtype_code, "text")
        qtype     = _INTERNAL_MAP.get(qtype_raw, "text")

        options: list[Option] = []
        entry_id = ""
        required = False

        smap = section_id_to_page or {}

        for entry in entry_nodes:
            entry_id = str(entry[0])
            required = len(entry) > 2 and entry[2] == 1
            option_list = entry[1] if len(entry) > 1 else []
            if isinstance(option_list, list):
                for opt in option_list:
                    if isinstance(opt, list) and opt:
                        val = opt[0]
                        if val and val != "__other_option__":
                            go_to = _parse_go_to_page(opt, smap)
                            if smap and go_to is None and len(opt) > 3:
                                # Log raw option for debugging when navigation expected but not found
                                logger.debug(f"  opt raw (no nav found): {opt!r}")
                            options.append(Option(value=str(val), go_to_page=go_to))

        return Question(
            entry_id=entry_id,
            title=title.strip(),
            description=description,
            qtype=qtype,
            required=required,
            options=options,
            page_index=page_index,
        )
    except Exception as exc:
        logger.warning(f"Could not parse question node: {exc}")
        return None


# ── Top-level form data parser ────────────────────────────────────────────────

def _parse_load_data(data: list, form_id: str) -> ParsedForm:
    """
    Walk the nested structure to extract form title, sections and questions.

    Two-pass approach:
      Pass 1 — find all PAGE_BREAK (type 8) nodes and build
               section_id → page_index mapping.
      Pass 2 — parse questions, assigning page_index and option navigation.
    """
    try:
        form_info = data[1]
        title_field = form_info[8] if len(form_info) > 8 else None
        description = form_info[0] if isinstance(form_info[0], str) else None
        if isinstance(title_field, list):
            if not description and len(title_field) > 2 and isinstance(title_field[2], str):
                description = title_field[2]
            title_field = title_field[0] if title_field else None
        if not isinstance(title_field, str) or not title_field.strip():
            title_field = data[3] if len(data) > 3 and isinstance(data[3], str) else "Без названия"

        raw_nodes: list = form_info[1]

        # ── Pass 1: build section_id → page_index and page transitions ─────
        section_id_to_page: dict[int, int] = {}
        page_break_nodes: list[tuple[int, list]] = []  # (page_idx, raw_node)
        page_idx = 1           # page 0 is everything before the first PAGE_BREAK
        for node in raw_nodes:
            if isinstance(node, list) and len(node) >= 4 and node[3] == 8:
                section_id = int(node[0])
                section_id_to_page[section_id] = page_idx
                page_break_nodes.append((page_idx, node))
                logger.debug(f"Section id={section_id} → page {page_idx}")
                page_idx += 1

        # Extract section-level end-navigation from node[5] of PAGE_BREAK nodes
        # node[5]: negative → submit form; positive → section_id to jump to
        page_transitions: dict[str, int] = {}
        for pi, pb_node in page_break_nodes:
            raw_nav = pb_node[5] if len(pb_node) > 5 else None
            if raw_nav is None:
                continue
            if isinstance(raw_nav, (int, float)):
                nav_int = int(raw_nav)
                if nav_int < 0:
                    page_transitions[str(pi)] = -1  # submit
                elif nav_int > 0:
                    target = section_id_to_page.get(nav_int)
                    if target is not None:
                        page_transitions[str(pi)] = target

        total_pages = page_idx
        if total_pages > 1:
            logger.info(f"Multi-section form: {total_pages} pages, "
                        f"section map: {section_id_to_page}, "
                        f"transitions: {page_transitions}")

        # ── Pass 2: parse questions with page assignments ─────────────────
        questions: list[Question] = []
        current_page = 0

        for node in raw_nodes:
            if not isinstance(node, list) or len(node) < 4:
                continue

            qtype_code = node[3]

            if qtype_code == 8:              # PAGE_BREAK
                current_page = section_id_to_page.get(int(node[0]), current_page + 1)
                continue

            if len(node) < 5:
                continue

            q = _parse_question_node(node, current_page, section_id_to_page)
            if q and q.entry_id:
                # Log navigation info for branching questions
                branching = [(o.value, o.go_to_page) for o in q.options if o.go_to_page is not None]
                if branching:
                    logger.debug(f"Branching question '{q.title}': {branching}")
                questions.append(q)

        # If no options have explicit go_to_page, the form is linear and any
        # negative values in page_transitions are parsing artifacts (non-navigation
        # data in node[5] of PAGE_BREAK nodes).  Strip them so sequential
        # fallback handles all inter-section navigation naturally.
        has_option_branching = any(
            o.go_to_page is not None for q in questions for o in q.options
        )
        if not has_option_branching:
            page_transitions = {k: v for k, v in page_transitions.items() if v != -1}
            if page_transitions:
                logger.debug(f"Linear form — kept forward-only transitions: {page_transitions}")
            else:
                logger.debug("Linear form — page_transitions cleared, using sequential navigation")

        return ParsedForm(
            form_id=form_id,
            can_submit=form_id != "demo",
            title=title_field.strip(),
            description=description or None,
            questions=questions,
            page_transitions=page_transitions,
        )
    except Exception as exc:
        raise ValueError(f"Cannot parse form structure: {exc}") from exc


# ── Debug helper ─────────────────────────────────────────────────────────────

async def fetch_raw_nodes(url: str) -> dict:
    """
    Download form HTML and return raw node data for debugging navigation.
    Shows all nodes with type, title, and raw option arrays.
    """
    if source := await _load_yandex_source(url):
        _, _, data = source
        return {"provider": "yandex", "pages": data["pages"], "conditions": data.get("conditions", [])}

    _, data = await _load_form_data(url)
    raw_nodes = data[1][1]

    # Build section map first
    section_id_to_page: dict[int, int] = {}
    page_idx = 1
    for node in raw_nodes:
        if isinstance(node, list) and len(node) >= 4 and node[3] == 8:
            section_id_to_page[int(node[0])] = page_idx
            page_idx += 1

    result = []
    for node in raw_nodes:
        if not isinstance(node, list) or len(node) < 4:
            continue
        entry = {
            "id": node[0],
            "title": node[1],
            "qtype": node[3],
            "qtype_name": _QTYPE_MAP.get(node[3], "?"),
        }
        if len(node) >= 5 and isinstance(node[4], list):
            entries_raw = []
            for en in node[4]:
                if isinstance(en, list) and len(en) >= 2:
                    entries_raw.append({
                        "entry_id": en[0],
                        "options_raw": en[1] if len(en) > 1 else [],
                    })
            entry["entries"] = entries_raw
        result.append(entry)

    return {
        "section_id_to_page": section_id_to_page,
        "nodes": result,
    }


# ── Public API ────────────────────────────────────────────────────────────────

async def _load_yandex_source(url: str) -> tuple[str, bool, dict] | None:
    if url.strip() == yandex_parser.DEMO_YANDEX:
        if not test_mode_enabled():
            raise ValueError("Для demo-yandex запустите сервер с FORMSYNTH_TEST_MODE=1")
        return yandex_parser.DEMO_YANDEX, False, yandex_parser.read_demo()
    if test_mode_enabled():
        return None
    if link := yandex_parser.parse_yandex_link(url):
        data = await yandex_parser.fetch_form(link.form_id)
        return link.form_id, link.can_submit, data
    return None


async def parse_form(url: str) -> ParsedForm:
    """Load a published Google or Yandex form, or an offline demo."""
    if source := await _load_yandex_source(url):
        form_id, can_submit, data = source
        form = yandex_parser.parse_yandex_data(data, form_id, can_submit=can_submit)
    else:
        form_id, data = await _load_form_data(url)
        form = _parse_load_data(data, form_id)
    logger.success(f"Parsed '{form.title}' — {len(form.questions)} questions")
    return form
