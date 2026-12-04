# Эксплуатация PostgreSQL

## Инициализация

`docker compose up -d --build` запускает PostgreSQL и приложение. `docker compose ps` показывает состояние контейнеров. Веб-интерфейс опубликован на `127.0.0.1`.

Перед веб-сервером контейнер приложения запускает `careerlens-migrate`. На чистой базе команда применяет все SQL-файлы. В существующей базе 1.1 она регистрирует базовую схему и применяет последующие миграции. Записи в `careerlens_migrations` содержат имена файлов и контрольные суммы. Все ожидающие миграции выполняются в одной транзакции. При сбое команда выходит с ошибкой и сервер не запускается. Подробности можно посмотреть через `docker compose logs app`.

Вне Docker запусти `careerlens-migrate` из корня репозитория после настройки подключения. Применённые SQL-файлы должны оставаться неизменными. Следующее изменение оформляй отдельным файлом.

Настройки `POSTGRES_USER` и `POSTGRES_PASSWORD` используются при первичной инициализации тома. Для смены пароля в существующей базе сначала поменяй его у роли PostgreSQL, затем обнови `.env` и пересоздай контейнер приложения.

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


### Если приложение не открывается

1. Выполни `docker compose ps` и `docker compose logs app db` из папки проекта.
2. Если веб-порт занят, задай в `.env` свободный `APP_PORT`, например `8001`, затем запусти `docker compose up -d --build` и открой адрес с этим портом.
3. Если БД недоступна, проверь состояние сервиса `db` и совпадение настроек подключения с уже созданным томом. Если ошибка указывает на миграцию, сохрани лог и сверь файлы с текущим релизом. Том нужен для сохранения записей.
