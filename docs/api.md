# API CareerLens

Все операции находятся под префиксом `/api/v1`. При запущенном приложении Swagger UI доступен по адресу [localhost:8000/docs](http://localhost:8000/docs), полный контракт генерируется на [localhost:8000/openapi.json](http://localhost:8000/openapi.json).

| Метод и путь | Операция |
|---|---|
| `GET /health` | Проверить подключение и доступ к схеме. |
| `GET /vacancies` | Получить страницу вакансий с поиском, фильтрами и текущим статусом отклика. |
| `POST /vacancies` | Добавить вакансию. |
| `PUT /vacancies/{id}` | Заменить данные вакансии и список навыков. |
| `DELETE /vacancies/{id}` | Удалить вакансию без привязанного отклика. |
| `POST /applications` | Завести отклик со статусом `saved`. |
| `GET /applications/{id}` | Получить статус, журнал событий и допустимые переходы. |
| `PATCH /applications/{id}/status` | Изменить статус и добавить запись в историю. |
| `POST /import` | Импортировать CSV с типом `text/csv` и получить счётчики и ошибки по записям. |
| `GET /analytics/overview` | Получить показатели, топ навыков и количество откликов по текущим статусам. |

Изменяющие операции принимают JSON, кроме загрузки CSV и удаления. При конфликте уникальности или удалении вакансии с откликом возвращается `409`. Недопустимый статус или некорректные поля возвращают `422`. Если БД недоступна, возвращается `503`.

```bash
curl -X POST http://localhost:8000/api/v1/vacancies \
  -H 'Content-Type: application/json' \
  -d '{"title":"Junior Analyst","company":"Example Systems","url":"https://jobs.example.invalid/new","track":"system_analyst","required_skills":["SQL","BPMN"]}'
```


Для `GET /vacancies` параметр `skill` фильтрует вакансии по точному названию навыка без учёта регистра. `has_salary=true` оставляет вакансии с указанной зарплатой. `sort` принимает `recent`, `oldest` или `company`. В ответе `GET /analytics/overview` поле `activity` содержит даты интервалов и количество добавленных вакансий и отправленных откликов.


В 1.2 добавлены `GET /vacancies/{id}` для чтения карточки, `PATCH /vacancies/{id}/flags` для избранного и архива, параметры списка `favorite` и `archive` (active, archived, all). При конфликте URL или внешнего ID ответ содержит ID существующей записи, если её удалось найти. `POST /import/preview` принимает тот же CSV и возвращает сводку без записи. Заголовок `X-CSV-Checksum` при подтверждении проверяет, что отправлен тот же файл.
