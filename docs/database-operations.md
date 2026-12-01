# Эксплуатация PostgreSQL

## Запуск и проверка

```bash
cp .env.example .env
# Измените POSTGRES_PASSWORD в .env
docker compose up -d db
docker compose ps
docker compose exec db pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"
```

Инициализационный SQL монтируется в `/docker-entrypoint-initdb.d` и запускается только при создании пустого тома. Для локальной учебной базы миграцию можно применить вручную:

```bash
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" < db/migrations/001_initial_schema.sql
```

Команда повторного применения завершится ошибкой, потому что типы уже существуют. Для дальнейших изменений создавайте новый файл `002_...sql` и применяйте каждый файл ровно один раз. В следующих итерациях добавим таблицу учёта применённых миграций.

## Пользователь и доступ

Compose создаёт пользователя приложения из `.env`. Не используйте его пароль в репозитории. Порт БД открыт на localhost для разработки; для удалённого размещения уберите публичную публикацию порта и подключайте API к внутренней сети контейнеров.

## Резервная копия и восстановление

```bash
docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > careerlens.dump
createdb -h localhost -p "$POSTGRES_PORT" -U "$POSTGRES_USER" careerlens_restore
pg_restore -h localhost -p "$POSTGRES_PORT" -U "$POSTGRES_USER" -d careerlens_restore --no-owner careerlens.dump
```

Проверяйте восстановление на отдельной базе. Наличие файла бэкапа без успешной пробной загрузки не подтверждает, что его можно восстановить.

## Базовая диагностика

```sql
SELECT current_database(), current_user, now();
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public' ORDER BY table_name;
SELECT indexrelname, idx_scan FROM pg_stat_user_indexes ORDER BY idx_scan;
```

Проверяйте планы для часто используемых запросов через `EXPLAIN (ANALYZE, BUFFERS)`. `ANALYZE` исполняет запрос, поэтому для изменяющих данных команд используйте `EXPLAIN` без `ANALYZE`.
