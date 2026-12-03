# Гайд по файлам FormSynth

Корень репозитория — `C:\Users\ab\Documents\Trans_Former\formsynth`. Backend находится в `backend`, браузерный интерфейс — в `frontend`. Для фиксации состава репозитория используйте `git ls-files`, локальные новые файлы перечисляет `git status --short`.

## Корень

| Файл | Назначение |
| --- | --- |
| `README.md` | Описание, быстрый запуск и ссылки на документацию |
| `docs/FILES.md`, `docs/DEVELOPMENT.md`, `docs/AUDIT.md` | Карта файлов, инструкции разработчика и результаты аудита |
| `example-config.json` | Настройки короткого прогона для `demo` |
| `start.ps1`, `start.sh` | Установка зависимостей и запуск двух процессов для разработки |
| `render.yaml` | Историческая конфигурация размещения на Render |
| `.gitignore` | Правила исключения локальных окружений и результатов сборки |
| `index.html` | Самостоятельная страница «КРИПТОБИРЖА РОБОГРАДА». Точка входа FormSynth находится в `frontend/index.html` |

## Backend

| Файл | Назначение |
| --- | --- |
| `backend/app/main.py` | FastAPI, диагностика `/health`, подключение WebSocket и раздача собранного frontend |
| `backend/app/api/routes.py` | REST и WebSocket для разбора, заданий и журнала |
| `backend/app/models/schemas.py` | Типы запросов, форма, вопросы, настройки, статусы и проверка границ настроек |
| `backend/app/parser/form_parser.py` | Выбор источника для разбора и диагностики, Google-парсер HTML и `FB_PUBLIC_LOAD_DATA_` |
| `backend/app/parser/yandex_parser.py` | Проверка публичной ссылки Яндекса, GET официального API и преобразование страниц, вопросов и вариантов |
| `backend/app/parser/demo_form.html`, `backend/app/parser/demo_yandex.json` | Автономные примеры Google и Яндекса. У Google три раздела с развилкой, у Яндекса две линейные страницы |
| `backend/app/generator/response_generator.py` | Выбор по весам, чекбоксы, паки, текстовые пулы и связка имени с полом |
| `backend/app/sender/form_sender.py` | Отправщик Google. Расчёт маршрута, сбор полей посещённых разделов, HTTP POST и повторы |
| `backend/app/sender/yandex_sender.py` | JSON Яндекса, в том числе логические значения и оценки по критериям. Одиночный POST и подтверждение по `answer_id` |
| `backend/app/sender/yandex_browser.py` | Chromium, предзаполнение личной формы, сверка полей и подтверждение записи по ID |
| `backend/app/jobs/job_manager.py` | Выбор отправщика или локальной генерации, пачки, пауза, продолжение, остановка, счётчики и журнал |
| `backend/app/websocket/ws_manager.py` | Подписки и рассылка событий отдельных задач |
| `backend/app/testing.py` | Чтение серверного переключателя `FORMSYNTH_TEST_MODE` |
| `backend/app/**/__init__.py` | Объявления Python-пакетов |
| `backend/requirements.txt`, `backend/requirements-dev.txt` | Зависимости приложения и тестов |
| `backend/.python-version` | Зафиксированная версия Python для размещения, `3.11.9` |
| `backend/tests/test_generator.py` | Проверки генерации, распределений, ограничений и паков |
| `backend/tests/test_jobs.py` | Проверки настроек и жизненного цикла задач |
| `backend/tests/test_demo.py` | Парсинг, REST, тестовый режим и снимок WebSocket |
| `backend/tests/test_sender.py` | Маршруты и отправка на локальный HTTP-приёмник |
| `backend/tests/test_yandex.py` | Локальная демо-форма, URL, API-разбор, обработка неподдерживаемых форм, маршрутизация задания и локальный HTTP-контракт |

## Frontend

| Файл | Назначение |
| --- | --- |
| `frontend/index.html`, `frontend/src/main.tsx` | HTML и вход React |
| `frontend/src/App.tsx`, `frontend/src/index.css` | Основной каркас, вкладки и стили |
| `frontend/src/components/Toolbar.tsx` | Разбор формы, запуск, управление, JSON и подписка на задачу |
| `frontend/src/components/QuestionPanel.tsx` | Редактор типов, вариантов, весов, паков, текстовых пулов и переходов |
| `frontend/src/components/SettingsPanel.tsx` | Числовые настройки прогона |
| `frontend/src/components/JobStatusBar.tsx`, `LogsPanel.tsx`, `AnalyticsPanel.tsx` | Статус, журнал и расчётные графики. Все три файла находятся в `frontend/src/components/` |
| `frontend/src/store/index.ts` | Состояние интерфейса в Zustand |
| `frontend/src/api/index.ts`, `frontend/src/types/index.ts` | REST/WebSocket-клиент и контракты TypeScript |
| `frontend/package.json`, `frontend/package-lock.json` | Команды npm, зависимости и зафиксированное дерево зависимостей |
| `frontend/vite.config.ts`, `frontend/tsconfig.json` | Vite с локальными прокси, настройки TypeScript |
| `frontend/postcss.config.js`, `frontend/tailwind.config.js` | Обработка CSS и тема |
| `frontend/.pkg_hash` | Историческая метка установки. Нынешние стартеры создают локальный `npm-install.stamp` |

## Локальные каталоги

`backend/.venv`, `backend/venv`, `backend/.pytest_cache`, `frontend/node_modules` и `frontend/dist` создаются на машине разработчика. Старое `backend/venv` в проверенной копии ссылалось на отсутствующий Python. `.claude/launch.json` содержит локальные команды запуска и отдельно указывает на страницу «биржи». В проверенной копии каталог `{backend` не содержал отслеживаемых или найденных файлов исходников.
