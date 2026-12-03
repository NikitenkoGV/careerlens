# Эксплуатация PostgreSQL

## Инициализация

`docker compose up -d --build` запускает PostgreSQL и приложение. `docker compose ps` показывает состояние контейнеров. Веб-интерфейс опубликован на `127.0.0.1`.

Образ PostgreSQL применяет `001_initial_schema.sql` при создании пустого тома. Существующий том из предыдущей версии уже содержит эту схему. Для новой базы вне Compose выполни:

```bash
psql -v ON_ERROR_STOP=1 "$DATABASE_URL" -f db/migrations/001_initial_schema.sql
```

Миграция применяется один раз. Настройки `POSTGRES_USER` и `POSTGRES_PASSWORD` используются при первичной инициализации тома. Для смены пароля в существующей базе сначала поменяй его у роли PostgreSQL, затем обнови `.env` и пересоздай контейнер приложения. Роль из `POSTGRES_USER` владеет учебной базой и имеет права администратора контейнера PostgreSQL.

## Подключение из DBeaver

Если нужен доступ к PostgreSQL с компьютера, запусти проект с дополнительным файлом:

```text
docker compose -f compose.yaml -f compose.db-access.yaml up -d
```

В DBeaver укажи хост `127.0.0.1` и порт `55432`. База, пользователь и пароль берутся из `.env`. Порт можно изменить через `POSTGRES_HOST_PORT`. Запуск с обычным `docker compose up -d` убирает проброс порта.

## Резервное копирование

Для одинаковой работы в PowerShell и Bash сначала сохрани бинарный дамп в контейнере, затем скопируй на компьютер:

```text
docker compose exec db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/careerlens.dump'
docker compose cp db:/tmp/careerlens.dump ./careerlens.dump
```

Пробное восстановление в пустую отдельную базу:

```text
docker compose cp ./careerlens.dump db:/tmp/restore.dump
docker compose exec db sh -c 'createdb -U "$POSTGRES_USER" careerlens_restore'
docker compose exec db sh -c 'pg_restore --exit-on-error --no-owner -U "$POSTGRES_USER" -d careerlens_restore /tmp/restore.dump'
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d careerlens_restore -c "SELECT count(*) FROM vacancies"'
```

Сверь количество вакансий, откликов и событий с исходной базой на момент создания копии.

## Диагностика

```sql
SELECT current_database(), current_user, now();
SELECT relname, n_live_tup FROM pg_stat_user_tables ORDER BY relname;
SELECT indexrelname, idx_scan FROM pg_stat_user_indexes ORDER BY idx_scan;
```

Для часто используемых SELECT-запросов сравнивай планы через `EXPLAIN (ANALYZE, BUFFERS)` на данных подходящего объёма. `ANALYZE` выполняет запрос.
