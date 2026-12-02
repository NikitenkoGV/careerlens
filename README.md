# CareerLens

Локальный трекер вакансий и откликов для поиска первой работы в IT. Сохраняй предложения, веди историю общения с работодателями и сравнивай навыки, которые встречаются в твоей подборке вакансий.

| Раздел | Что можно сделать |
|---|---|
| Вакансии | Добавлять и редактировать карточки, искать по должности, компании или городу, загружать CSV с отчётом по строкам. |
| Отклики | Вести отклик от планирования до оффера или отказа, сохранять заметки и смотреть историю этапов. |
| Аналитика | Смотреть частоту навыков, долю ответов, медиану времени ответа и текущие статусы. Есть фильтры по периоду и направлению. |

## Запуск

Установи Docker с поддержкой Compose. Склонируй проект и подготовь настройки:

```powershell
git clone https://github.com/NikitenkoGV/careerlens.git
cd careerlens
Copy-Item .env.example .env
```

В Bash вместо `Copy-Item .env.example .env` используй `cp .env.example .env`. В `.env` задай пароль PostgreSQL перед первым запуском. Если порт 5432 уже занят, выбери свободный `POSTGRES_PORT`.

```text
docker compose up -d --build
```

Открой [CareerLens](http://localhost:8000). Интерактивный контракт API доступен в [Swagger UI](http://localhost:8000/docs). Приложение рассчитано на одного владельца и доступно с компьютера, на котором запущено.

### Демо

Чтобы заполнить приложение вымышленными вакансиями и историей откликов, выполни команды из корня репозитория:

```powershell
docker compose exec app careerlens-import data/vacancies.sample.csv
Get-Content -Raw data/demo-applications.sql | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

В Bash для второй команды используй:

```bash
docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < data/demo-applications.sql
```

Повтор команды сохраняет существующие вакансии и отклики. Попробуй раздел «Аналитика», выбери направление и посмотри, как изменятся навыки и показатели отклика.

### Разработка без Docker

При доступной PostgreSQL сначала примени `db/migrations/001_initial_schema.sql` к пустой базе. Из корня репозитория установи пакет в виртуальное окружение и запусти сервер:

```text
python -m pip install -e .
python -m uvicorn careerlens.api:app --reload
```

Приложение и CLI читают `.env` из текущей папки. Для подключения к своей PostgreSQL можно задать `DATABASE_URL`. Подробнее об импорте и эксплуатации см. в документации ниже.

## Материалы для портфолио

| Направление | Что показать |
|---|---|
| Системный анализ | [Требования и переходы между статусами](docs/requirements.md), [API](docs/api.md), [модель данных](docs/data-model.md). |
| Аналитика данных | [Определения метрик](docs/metrics.md), [SQL-отчёты](db/analytics), [формат входных данных](docs/data-import.md). |
| Администрирование БД | [Миграция](db/migrations), [индексы и связи](docs/data-model.md), [бэкап и восстановление](docs/database-operations.md). |

Данные хранятся в томе PostgreSQL. `docker compose down` останавливает приложение и сохраняет том. Инструкции администратора описывают, как вынести резервную копию за пределы тома.
