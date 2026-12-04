import { skillGroups } from "./skills.js";

const tracks = {
  system_analyst: "Системный аналитик",
  data_analyst: "Аналитик данных",
  database_admin: "Администратор БД",
  other: "Другое",
};
const statuses = {
  saved: "Сохранён", planned: "Запланирован", applied: "Отправлен",
  screening: "Первичный отбор", interview: "Интервью",
  offer: "Оффер", rejected: "Отказ", withdrawn: "Отозван",
};
const views = {
  today: ["Сегодня", "Сроки, просроченные действия и ближайшие интервью."],
  vacancies: ["Вакансии", "Сохраняй интересные предложения и планируй отклики."],
  applications: ["Отклики", "Отслеживай этапы и договорённости по каждой вакансии."],
  analytics: ["Аналитика", "Сравни требования к профессиям и результаты своих откликов."],
};

const byId = (id) => document.getElementById(id);
const workspace = byId("workspace");
const vacancyForm = byId("vacancy-form");
const applicationForm = byId("application-form");
const importForm = byId("import-form");
const pageSize = 12;
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const dateTime = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });

let view = "vacancies";
let offset = 0;
let identity = 0;
let vacancyBeingEdited = null;
let vacancyForApplication = null;
let searchTimer;

function el(tag, value = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = className;
  return node;
}

function button(label, action, className = "") {
  const node = el("button", label, className);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function options(select, choices) {
  for (const [value, label] of Object.entries(choices)) select.add(new Option(label, value));
}

options(byId("track"), tracks);
options(vacancyForm.elements.track, tracks);
options(byId("status-filter"), statuses);

async function api(path, { method = "GET", json, csv, checksum } = {}) {
  const headers = {};
  if (checksum) headers["X-CSV-Checksum"] = checksum;
  let body;
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(json);
  }
  if (csv !== undefined) {
    headers["Content-Type"] = "text/csv";
    body = csv;
  }
  const response = await fetch("/api/v1" + path, { method, headers, body });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = Array.isArray(detail)
      ? detail.map(({ loc, msg }) => loc.slice(1).join(".") + " — " + msg).join(". ")
      : detail?.message || detail;
    const error = new Error(message || "Сервер вернул ошибку (" + response.status + ").");
    error.vacancyId = detail?.vacancy_id;
    throw error;
  }
  return data;
}

function notify(message, error = false) {
  const node = byId("notice");
  node.hidden = !message;
  node.textContent = message;
  node.dataset.error = String(error);
}

function formError(form, message = "") {
  const node = form.querySelector(".form-error");
  node.hidden = !message;
  node.textContent = message;
}

function onSubmit(form, action) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    formError(form);
    const submit = form.querySelector("[type=submit]");
    const dialog = form.closest("dialog");
    submit.disabled = true;
    dialog.dataset.busy = "true";
    try {
      await action();
    } catch (error) {
      formError(form, error.message);
      if (error.vacancyId) {
        form.querySelector(".form-error").append(" ", button("Открыть существующую", () => showVacancy(error.vacancyId)));
      }
    } finally {
      submit.disabled = false;
      delete dialog.dataset.busy;
    }
  });
}

function salary(item) {
  const { salary_min: low, salary_max: high, salary_currency: currency } = item;
  if (low == null && high == null) return "Зарплата не указана";
  let amount;
  if (low == null) amount = "до " + number.format(high);
  else if (high == null) amount = "от " + number.format(low);
  else amount = number.format(low) + " – " + number.format(high);
  return currency ? amount + " " + currency : amount;
}

function originalLink(url) {
  try {
    const parsed = new URL(url);
    if (!["http:", "https:"].includes(parsed.protocol)) return null;
    const link = el("a", "Источник ↗");
    link.href = parsed.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  } catch {
    return null;
  }
}

const catalog = Object.values(skillGroups).flat().sort((a, b) => a.localeCompare(b, "ru"));
for (const name of catalog) byId("catalog-names").append(new Option(name));
options(byId("skill-category"), Object.fromEntries(Object.keys(skillGroups).map((name) => [name, name])));
byId("catalog-title").textContent = "Каталог навыков · " + catalog.length;

function showSkillPicks() {
  const category = byId("skill-category").value;
  const query = byId("skill-search").value.trim().toLowerCase();
  const matches = (skillGroups[category] || catalog).filter((name) => name.toLowerCase().includes(query));
  const picks = byId("skill-picks");
  picks.replaceChildren();
  byId("skill-feedback").textContent = matches.length > 30
    ? "Показано 30 из " + matches.length + ". Уточни поиск или выбери категорию."
    : matches.length ? "" : "Совпадений нет. Свой навык можно вписать в поле выше.";
  for (const name of matches.slice(0, 30)) {
    picks.append(button("+ " + name, () => {
      const field = vacancyForm.elements[byId("skill-target").value];
      const values = field.value.split(";").map((value) => value.trim()).filter(Boolean);
      if (values.some((value) => value.toLowerCase() === name.toLowerCase())) {
        byId("skill-feedback").textContent = "Уже добавлено: " + name;
        return;
      }
      field.value = [...values, name].join("; ");
      byId("skill-feedback").textContent = "Добавлено: " + name;
    }, "tag"));
  }
}

function filterBySkill(name) {
  byId("skill-filter").value = name;
  offset = 0;
  if (view === "analytics") switchView("vacancies");
  else refresh();
}

const workFormats = { remote: "Удалённо", hybrid: "Гибрид", onsite: "В офисе" };

async function showVacancy(id) {
  const dialog = byId("vacancy-details-dialog");
  const content = byId("vacancy-details-content");
  content.replaceChildren(el("p", "Загрузка…"));
  if (!dialog.open) dialog.showModal();
  const request = Symbol();
  dialog.request = request;
  try {
    const item = await api("/vacancies/" + id);
    if (!dialog.open || request !== dialog.request) return;
    const heading = el("h2", item.title);
    const paragraphs = [
      [item.company, item.location, workFormats[item.work_format]].filter(Boolean).join(" · "),
      [salary(item), item.employment_type, item.seniority].filter(Boolean).join(" · "),
      item.closing_date ? "Приём заявок до " + item.closing_date : "",
      item.archived_at ? "В архиве" : "",
    ].filter(Boolean);
    const actions = el("div", "", "card-actions");
    actions.append(button("Изменить", () => {
      dialog.close();
      if (byId("vacancy-dialog").open) byId("vacancy-dialog").close();
      openVacancy(item);
    }));
    const link = originalLink(item.url);
    if (link) actions.append(link);
    content.replaceChildren(heading, ...paragraphs.map((text) => el("p", text, "muted")));
    for (const [label, value] of [
      ["Описание", item.description], ["Личная заметка", item.personal_note],
      ["Обязательные навыки", item.required_skills.join(", ")],
      ["Желательные навыки", item.preferred_skills.join(", ")], ["Метки", item.tags.join(", ")],
    ]) {
      if (value) content.append(el("h3", label), el("p", value, "vacancy-text"));
    }
    content.append(actions);
  } catch (error) {
    if (request === dialog.request && dialog.open) content.replaceChildren(el("p", error.message, "form-error"));
  }
}

async function changeVacancyFlag(item, flag, value, control) {
  control.disabled = true;
  try {
    await api("/vacancies/" + item.id + "/flags", { method: "PATCH", json: { [flag]: value } });
    notify(flag === "archived" ? (value ? "Вакансия в архиве." : "Вакансия восстановлена.")
      : (value ? "Вакансия в избранном." : "Вакансия убрана из избранного."));
    await refresh();
  } catch (error) {
    notify(error.message, true);
    control.disabled = false;
  }
}

function vacancyCard(item) {
  const card = el("article", "", "card");
  const heading = el("div", "", "card-top");
  heading.append(el("span", tracks[item.track], "tag"));
  if (item.archived_at) heading.append(el("span", "В архиве", "tag secondary"));
  const favorite = button(item.favorite ? "★" : "☆", () => changeVacancyFlag(item, "favorite", !item.favorite, favorite));
  favorite.setAttribute("aria-label", "Избранное");
  favorite.setAttribute("aria-pressed", String(item.favorite));
  heading.append(favorite);
  if (item.application_status) heading.append(el("span", statuses[item.application_status], "tag status"));

  const details = el("div");
  details.append(el("h2", item.title), el("p", [item.company, item.location].filter(Boolean).join(" · "), "muted"));
  const tags = el("div", "", "tags");
  for (const label of item.tags) tags.append(el("span", label, "tag secondary"));
  for (const name of item.required_skills) tags.append(button(name, () => filterBySkill(name), "tag"));
  for (const name of item.preferred_skills) {
    const tag = button(name, () => filterBySkill(name), "tag secondary");
    tag.title = "Желательный навык";
    tags.append(tag);
  }

  const actions = el("div", "", "card-actions");
  actions.append(button(item.application_id ? "Открыть отклик" : "Завести отклик", () => openApplication(item), "primary"));
  actions.append(button("Карточка", () => showVacancy(item.id)));
  const archive = button(item.archived_at ? "Восстановить" : "В архив",
    () => changeVacancyFlag(item, "archived", !item.archived_at, archive));
  actions.append(archive);
  if (item.archived_at && !item.application_id) actions.append(button("Удалить", () => deleteVacancy(item)));
  const link = originalLink(item.url);
  if (link) actions.append(link);
  card.append(heading, details, el("strong", salary(item)), tags, actions);
  return card;
}

function renderVacancies(data) {
  if (!data.items.length) {
    workspace.replaceChildren(el("p", view === "applications"
      ? "Отклики не найдены. Чтобы завести отклик, открой карточку в разделе «Вакансии»."
      : "Вакансии не найдены. Добавь первую вручную или загрузи CSV.", "empty"));
    return;
  }
  const cards = el("div", "", "card-grid");
  cards.append(...data.items.map(vacancyCard));
  const pagination = el("div", "", "pagination");
  const back = button("← Назад", () => { offset -= pageSize; refresh(); });
  const next = button("Далее →", () => { offset += pageSize; refresh(); });
  back.disabled = offset === 0;
  next.disabled = offset + pageSize >= data.total;
  pagination.append(back, el("span", (offset + 1) + "–" + (offset + data.items.length) + " из " + data.total), next);
  workspace.replaceChildren(cards, pagination);
}

function bars(title, rows) {
  const panel = el("section", "", "panel");
  panel.append(el("h2", title));
  if (!rows.length) panel.append(el("p", "За этот период данных нет.", "muted"));
  const max = Math.max(1, ...rows.map((row) => row.count));
  for (const item of rows) {
    const row = el("div", "", "bar-row");
    const bar = el("progress");
    bar.max = max;
    bar.value = item.count;
    bar.setAttribute("aria-label", item.description || item.label);
    row.title = item.description || item.label;
    row.append(el("span", item.label), bar, el("strong", number.format(item.count)));
    panel.append(row);
  }
  return panel;
}

function activityChart(points) {
  const panel = el("section", "", "panel activity");
  panel.append(el("h2", "Активность поиска"));
  if (!points.length) return panel;
  const date = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", timeZone: "UTC" });
  const short = (day) => date.format(new Date(day));
  panel.append(el("p", points[0].start + " — " + points.at(-1).end + " · UTC", "muted"));
  const legend = el("p", "", "chart-legend");
  legend.append(el("span", "Добавлено вакансий", "chart-key saved"), el("span", "Отправлено откликов", "chart-key sent"));
  panel.append(legend);
  if (!points.some((point) => point.vacancies || point.applications)) {
    panel.append(el("p", "За этот период вакансий и отправленных откликов нет.", "muted"));
    return panel;
  }
  const max = Math.max(1, ...points.flatMap(({ vacancies, applications }) => [vacancies, applications]));
  const scroll = el("div", "", "chart-scroll");
  const plot = el("div", "", "chart-plot");
  plot.style.setProperty("--columns", points.length);
  plot.setAttribute("aria-hidden", "true");
  for (const point of points) {
    const group = el("div", "", "chart-group");
    const bars = el("div", "", "chart-bars");
    group.title = point.start + (point.start === point.end ? "" : " — " + point.end)
      + " · вакансии: " + point.vacancies + " · отклики: " + point.applications;
    for (const [kind, value] of [["saved", point.vacancies], ["sent", point.applications]]) {
      const column = el("span", "", "chart-column " + kind);
      column.style.height = (value / max * 100) + "%";
      bars.append(column);
    }
    group.append(bars, el("small", short(point.start)));
    plot.append(group);
  }
  scroll.append(plot);
  panel.append(scroll);

  const details = el("details");
  const table = el("table", "", "activity-table");
  const head = table.createTHead().insertRow();
  for (const label of ["Период", "Вакансии", "Отклики"]) head.append(el("th", label));
  const body = table.createTBody();
  for (const point of points) {
    const row = body.insertRow();
    row.insertCell().textContent = point.start === point.end ? point.start : point.start + " — " + point.end;
    row.insertCell().textContent = point.vacancies;
    row.insertCell().textContent = point.applications;
  }
  details.append(el("summary", "Показать значения"), table);
  panel.append(details);
  return panel;
}

function renderAnalytics(data) {
  const percent = (ratio) => ratio == null ? "—" : number.format(ratio * 100) + "%";
  const stats = [
    ["Сохранено вакансий", data.vacancies_count],
    ["Вакансии с зарплатой", percent(data.vacancies_count ? data.salary_count / data.vacancies_count : null)],
    ["Отправлено откликов", data.applications_count],
    ["Получили ответ", percent(data.response_rate)],
    ["Дошли до интервью", data.interview_count],
    ["Получили оффер", data.offer_count],
    ["Медиана до ответа", data.median_response_hours == null ? "—" : number.format(data.median_response_hours) + " ч"],
  ];
  const metrics = el("div", "", "metrics");
  for (const [name, value] of stats) {
    const metric = el("article", "", "metric");
    metric.append(el("span", name), el("strong", value));
    metrics.append(metric);
  }
  const panels = el("div", "", "report-panels");
  panels.append(
    bars("Навыки в вакансиях", data.skills.map((skill) => ({
      label: skill.name, count: skill.mentions,
      description: skill.name + " · обязательный в " + skill.required + ", желательный в " + skill.preferred,
    }))),
    bars("Текущие статусы", data.statuses.map((item) => ({ label: statuses[item.status], count: item.count }))),
  );
  workspace.replaceChildren(metrics, activityChart(data.activity), panels);
}

function openAttemptItem(item) {
  return openApplication({ id: item.vacancy_id, application_id: item.application_id || item.id, title: item.title });
}

function localDay(value, extraDays = 0) {
  const result = value ? new Date(value + "T00:00:00") : new Date();
  result.setHours(0, 0, 0, 0);
  result.setDate(result.getDate() + extraDays);
  return result;
}

const itemKinds = { task: "Задача", interview: "Интервью", note: "Заметка" };
const showTime = (date) => date ? dateTime.format(new Date(date)) : "—";

function renderToday(data) {
  const now = new Date();
  const tomorrow = localDay(null, 1);
  const groups = [
    ["Просрочено", []], ["До конца дня", []], ["Следующие 6 дней", []],
  ];
  for (const item of data.items) {
    const due = new Date(item.due_at);
    groups[due < now ? 0 : due < tomorrow ? 1 : 2][1].push(item);
  }
  workspace.replaceChildren();
  const panels = el("div", "", "today-panels");
  for (const [label, items] of groups) {
    const panel = el("section", "", "panel");
    panel.append(el("h2", label));
    if (!items.length) panel.append(el("p", "Действий нет.", "muted"));
    for (const item of items) {
      const row = el("article", "", "agenda-row");
      row.append(el("strong", item.text), el("p", itemKinds[item.kind] + " · " + showTime(item.due_at), "muted"));
      row.append(button(item.title + " · " + item.company, () => openAttemptItem(item)));
      panel.append(row);
    }
    panels.append(panel);
  }
  workspace.append(panels);
  if (data.has_more) workspace.append(el("p", "Показаны ближайшие 200 действий.", "muted"));
}

function boardTransition(item) {
  const row = el("div", "", "card-actions");
  const select = el("select");
  select.setAttribute("aria-label", "Следующий статус для " + item.title);
  options(select, { "": "Следующий статус", ...Object.fromEntries(
    item.allowed_statuses.map((status) => [status, statuses[status]])) });
  const control = button("Перевести", async () => {
    control.disabled = true;
    select.disabled = true;
    try {
      await api("/applications/" + item.id + "/status", {
        method: "PATCH", json: { status: select.value, version: item.version },
      });
      notify("Статус обновлён.");
      refresh();
    } catch (error) {
      notify(error.message, true);
      select.disabled = false;
      control.disabled = false;
      refresh();
    }
  });
  control.disabled = true;
  select.addEventListener("change", () => { control.disabled = !select.value; });
  row.append(select, control);
  return row;
}

function renderAttempts(data) {
  workspace.replaceChildren();
  if (!data.items.length) {
    workspace.append(el("p", "Откликов по этим фильтрам нет. Создай отклик из карточки вакансии.", "empty"));
    return;
  }
  if (byId("attempt-layout").value === "board") {
    const board = el("div", "", "attempt-board");
    board.setAttribute("aria-label", "Доска откликов");
    for (const [status, label] of Object.entries(statuses)) {
      if (byId("status-filter").value && status !== byId("status-filter").value) continue;
      const column = el("section", "", "panel board-column");
      column.append(el("h3", label));
      for (const item of data.items.filter((row) => row.status === status)) {
        const card = el("article", "", "agenda-row");
        card.append(el("strong", item.title), el("p", item.company, "muted"));
        if (item.next_due) card.append(el("small", showTime(item.next_due)));
        card.append(button("Открыть отклик", () => openAttemptItem(item)));
        if (item.allowed_statuses.length) card.append(boardTransition(item));
        column.append(card);
      }
      board.append(column);
    }
    workspace.append(board);
  } else {
    const wrap = el("div", "", "chart-scroll");
    const table = el("table", "", "activity-table");
    const head = table.createTHead().insertRow();
    for (const entry of ["Вакансия", "Компания", "Этап", "Следующее действие", ""]) head.append(el("th", entry));
    const body = table.createTBody();
    for (const item of data.items) {
      const row = body.insertRow();
      for (const value of [item.title, item.company, statuses[item.status], showTime(item.next_due)]) {
        row.insertCell().textContent = value;
      }
      row.insertCell().append(button("Открыть", () => openAttemptItem(item)));
    }
    wrap.append(table);
    workspace.append(wrap);
  }
  const pager = el("div", "", "pagination");
  const back = button("← Назад", () => { offset -= pageSize; refresh(); });
  const next = button("Далее →", () => { offset += pageSize; refresh(); });
  back.disabled = offset === 0;
  next.disabled = offset + pageSize >= data.total;
  pager.append(back, el("span", (offset + 1) + "–" + (offset + data.items.length) + " из " + data.total), next);
  workspace.append(pager);
}

async function refresh() {
  const requestId = ++identity;
  workspace.setAttribute("aria-busy", "true");
  const params = new URLSearchParams();
  if (byId("track").value) params.set("track", byId("track").value);
  let endpoint = "/vacancies";
  if (view === "today") {
    endpoint = "/today";
    params.set("before", localDay(null, 7).toISOString());
  } else if (view === "applications") {
    endpoint = "/applications";
    params.set("limit", pageSize);
    params.set("offset", offset);
    for (const [param, id] of [["search", "search"], ["status", "status-filter"]]) {
      if (byId(id).value) params.set(param, byId(id).value);
    }
    if (byId("due-from").value) params.set("due_from", localDay(byId("due-from").value).toISOString());
    if (byId("due-to").value) params.set("due_before", localDay(byId("due-to").value, 1).toISOString());
  } else if (view === "analytics") {
    endpoint = "/analytics/overview";
    if (byId("from-date").value) params.set("from", byId("from-date").value);
    if (byId("to-date").value) params.set("to", byId("to-date").value);
  } else {
    if (byId("skill-filter").value.trim()) params.set("skill", byId("skill-filter").value.trim());
    if (byId("has-salary").checked) params.set("has_salary", "true");
    params.set("sort", byId("sort").value);
    if (byId("favorite-filter").checked) params.set("favorite", "true");
    if (view === "vacancies") params.set("archive", byId("archive-filter").value);
    params.set("limit", pageSize);
    params.set("offset", offset);
    if (byId("search").value) params.set("search", byId("search").value);
  }
  try {
    const data = await api(endpoint + "?" + params);
    if (requestId !== identity) return;
    if (view === "today") renderToday(data);
    else if (view === "analytics") renderAnalytics(data);
    else if (!data.items.length && data.total && offset) {
      offset = Math.floor((data.total - 1) / pageSize) * pageSize;
      return refresh();
    } else if (view === "applications") renderAttempts(data);
    else renderVacancies(data);
  } catch (error) {
    if (requestId === identity) workspace.replaceChildren(el("p", error.message, "empty"));
  } finally {
    if (requestId === identity) workspace.setAttribute("aria-busy", "false");
  }
}

function switchView(next) {
  view = next;
  offset = 0;
  notify("");
  for (const node of document.querySelectorAll("[data-view]")) {
    const active = node.dataset.view === view;
    node.classList.toggle("active", active);
    if (active) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  byId("page-title").textContent = views[view][0];
  byId("page-description").textContent = views[view][1];
  byId("toolbar").hidden = view === "today";
  byId("search-group").hidden = view === "analytics";
  byId("status-group").hidden = view !== "applications";
  for (const node of document.querySelectorAll(".period")) node.hidden = view !== "analytics";
  byId("archive-group").hidden = view !== "vacancies";
  for (const node of document.querySelectorAll(".list-filter")) node.hidden = view !== "vacancies";
  for (const node of document.querySelectorAll(".attempt-filter")) node.hidden = view !== "applications";
  workspace.replaceChildren(el("p", "Загрузка…", "empty"));
  refresh();
}

function inputDate(date) {
  const local = new Date(date);
  const shifted = new Date(local.getTime() - local.getTimezoneOffset() * 60000);
  return shifted.toISOString().slice(0, 16);
}

function openVacancy(item = null) {
  vacancyBeingEdited = item;
  vacancyForm.reset();
  showSkillPicks();
  formError(vacancyForm);
  byId("vacancy-title").textContent = item ? "Изменить вакансию" : "Новая вакансия";
  if (item) {
    for (const input of vacancyForm.elements) {
      if (!(input.name in item) || item[input.name] == null) continue;
      const value = item[input.name];
      input.value = Array.isArray(value) ? value.join("; ") : value;
    }
    vacancyForm.elements.posted_at.value = item.posted_at ? inputDate(item.posted_at) : "";
  }
  byId("vacancy-dialog").showModal();
}

onSubmit(vacancyForm, async () => {
  const body = Object.fromEntries(new FormData(vacancyForm));
  body.tags = body.tags.split(";").map((tag) => tag.trim()).filter(Boolean);
  for (const key of ["work_format", "closing_date", "description", "personal_note", "employment_type", "seniority"]) {
    if (!body[key]) body[key] = null;
  }
  body.posted_at = body.posted_at ? new Date(body.posted_at).toISOString() : null;
  const item = vacancyBeingEdited;
  if (item) {
    body.source = item.source;
    body.external_id = item.external_id;
  }
  await api(item ? "/vacancies/" + item.id : "/vacancies", { method: item ? "PUT" : "POST", json: body });
  byId("vacancy-dialog").close();
  notify(item ? "Изменения сохранены." : "Вакансия добавлена.");
  refresh();
});

async function deleteVacancy(item) {
  if (!window.confirm("Удалить вакансию «" + item.title + "»?")) return;
  try {
    await api("/vacancies/" + item.id, { method: "DELETE" });
    notify("Вакансия удалена.");
    refresh();
  } catch (error) {
    notify(error.message, true);
  }
}

let applicationVersion = null;
const editor = byId("attempt-editor");
const editorForm = byId("attempt-editor-form");
let saveEditor = null;

function editorField(label, name, type, value = "", limit = 0, required = false) {
  const row = el("label", label);
  const field = el(type === "textarea" ? "textarea" : type === "select" ? "select" : "input");
  field.name = name;
  if (field.tagName === "SELECT") options(field, statuses);
  else if (field.tagName === "INPUT") field.type = type;
  field.value = value || "";
  field.required = required;
  if (limit) field.maxLength = limit;
  row.append(field);
  return row;
}

function editAttempt(title, fields, action) {
  byId("editor-title").textContent = title;
  byId("editor-fields").replaceChildren(...fields);
  formError(editorForm);
  saveEditor = action;
  editor.showModal();
}

onSubmit(editorForm, async () => {
  await saveEditor(Object.fromEntries(new FormData(editorForm)));
  editor.close();
  await openApplication(vacancyForApplication);
  refresh();
});

function showApplicationPlan(item, data) {
  const root = byId("application-plan");
  const prefix = "/applications/" + data.id;
  const actions = el("div", "", "card-actions");
  function editItem(kind, entry = null) {
    const fields = [editorField("Текст", "text", "textarea", entry?.text, 2000, true)];
    if (kind !== "note") fields.push(editorField("Дата и время", "due_at", "datetime-local",
      entry?.due_at ? inputDate(entry.due_at) : "", 0, true));
    editAttempt(itemKinds[kind], fields, (values) => api(prefix + "/items" + (entry ? "/" + entry.id : ""), {
      method: entry ? "PUT" : "POST", json: { kind, text: values.text,
        due_at: values.due_at ? new Date(values.due_at).toISOString() : null },
    }));
  }
  for (const [kind, label] of [["task", "Новая задача"], ["interview", "Интервью"], ["note", "Заметка"]]) {
    actions.append(button(label, () => editItem(kind)));
  }
  actions.append(button("Контакт и резюме", () => editAttempt("Контакт и резюме", [
    editorField("Контакт", "contact", "textarea", data.contact, 2000),
    editorField("Версия резюме", "resume_label", "text", data.resume_label, 160),
  ], (values) => api(prefix + "/profile", { method: "PATCH", json: values }))));
  root.replaceChildren(el("h3", "Работа по отклику"), actions);
  if (data.resume_label) root.append(el("p", "Резюме: " + data.resume_label, "muted"));
  if (data.contact) root.append(el("p", data.contact, "vacancy-text"));
  for (const entry of data.items) {
    const row = el("article", "", "agenda-row");
    const label = itemKinds[entry.kind] + (entry.due_at ? " · " + showTime(entry.due_at) : "");
    row.append(el("small", label + (entry.completed_at ? " · завершено" : "")), el("p", entry.text, "vacancy-text"));
    const controls = el("div", "", "card-actions");
    controls.append(button("Изменить", () => editItem(entry.kind, entry)));
    if (entry.kind !== "note") {
      const done = button(entry.completed_at ? "Снова открыть" : "Завершить", async () => {
        done.disabled = true;
        try {
          await api(prefix + "/items/" + entry.id, { method: "PATCH", json: { completed: !entry.completed_at } });
          await openApplication(item);
          refresh();
        } catch (error) {
          formError(applicationForm, error.message);
          done.disabled = false;
        }
      });
      controls.append(done);
    }
    row.append(controls);
    root.append(row);
  }
  if (data.attempts.length > 1 || data.allowed_statuses.length === 0) {
    const attempts = el("div", "", "card-actions");
    for (const [index, attempt] of [...data.attempts].reverse().entries()) {
      const control = button("Попытка " + (index + 1) + " · " + statuses[attempt.status],
        () => openApplication({ ...item, application_id: attempt.id }));
      control.disabled = attempt.id === data.id;
      attempts.append(control);
    }
    if (data.attempts.every((attempt) => ["offer", "rejected", "withdrawn"].includes(attempt.status))) {
      attempts.append(button("Новая попытка", () => openApplication({ ...item, application_id: null })));
    }
    root.prepend(attempts);
  }
}

async function openApplication(item) {
  vacancyForApplication = item;
  applicationVersion = null;
  byId("application-plan").replaceChildren();
  applicationForm.reset();
  formError(applicationForm);
  const history = byId("history");
  const fields = byId("transition-fields");
  const submit = applicationForm.querySelector("[type=submit]");
  byId("application-title").textContent = item.title;
  byId("transition-label").hidden = !item.application_id;
  fields.hidden = Boolean(item.application_id);
  submit.hidden = Boolean(item.application_id);
  history.replaceChildren(el("p", item.application_id ? "Загрузка истории…" : "Первый статус — «Сохранён».", "muted"));
  const dialog = byId("application-dialog");
  if (!dialog.open) dialog.showModal();
  if (!item.application_id) return;
  const request = Symbol();
  dialog.historyRequest = request;
  try {
    const data = await api("/applications/" + item.application_id);
    if (!dialog.open || dialog.historyRequest !== request || vacancyForApplication !== item) return;
    applicationVersion = data.version;
    showApplicationPlan(item, data);
    const events = el("ul", "", "events");
    for (const event of data.events) {
      const row = el("li");
      row.append(el("strong", statuses[event.to_status]), el("small", " · " + dateTime.format(new Date(event.changed_at))));
      row.append(el("small", " · внесено " + showTime(event.recorded_at)));
      if (event.note) row.append(el("p", event.note));
      row.append(button("Исправить событие", () => editAttempt("Исправление события", [
        editorField("Статус", "status", "select", event.to_status),
        editorField("Фактическое время", "occurred_at", "datetime-local", inputDate(event.changed_at), 0, true),
        editorField("Заметка", "note", "textarea", event.note, 2000),
        editorField("Причина исправления", "reason", "text", "", 500, true),
      ], (values) => api("/applications/" + data.id + "/events/" + event.id, {
        method: "PATCH", json: { ...values, version: data.version,
          occurred_at: values.occurred_at === inputDate(event.changed_at) ? event.changed_at
            : new Date(values.occurred_at).toISOString() },
      }))));
      events.append(row);
    }
    history.replaceChildren(el("h3", "История этапов"), events);
    if (data.revisions.length) {
      const audit = el("details");
      audit.append(el("summary", "Журнал исправлений · " + data.revisions.length));
      for (const revision of data.revisions) {
        const before = revision.previous;
        const after = revision.replacement;
        audit.append(el("p", showTime(revision.recorded_at) + " · " + revision.reason),
          el("small", "Было: " + statuses[before.to_status] + " · " + showTime(before.changed_at) + (before.note ? " · " + before.note : "")),
          el("p", "Стало: " + statuses[after.to_status] + " · " + showTime(after.changed_at) + (after.note ? " · " + after.note : "")));
      }
      history.append(audit);
    }
    const select = applicationForm.elements.status;
    select.replaceChildren();
    for (const state of data.allowed_statuses) select.add(new Option(statuses[state], state));
    fields.hidden = !data.allowed_statuses.length;
    submit.hidden = fields.hidden;
  } catch (error) {
    if (dialog.open && dialog.historyRequest === request) history.replaceChildren(el("p", error.message, "form-error"));
  }
}

onSubmit(applicationForm, async () => {
  const item = vacancyForApplication;
  const note = applicationForm.elements.note.value.trim() || null;
  const inputTime = applicationForm.elements.occurred_at.value;
  const occurred_at = inputTime ? new Date(inputTime).toISOString() : null;
  if (item.application_id) {
    await api("/applications/" + item.application_id + "/status",
      { method: "PATCH", json: { status: applicationForm.elements.status.value, note, occurred_at, version: applicationVersion } });
  } else {
    await api("/applications", { method: "POST", json: { vacancy_id: item.id, note, occurred_at } });
  }
  byId("application-dialog").close();
  notify(item.application_id ? "Статус обновлён." : "Отклик создан.");
  refresh();
});

const importSubmit = importForm.querySelector("[type=submit]");
let importPreview = null;

function clearImportPreview() {
  importPreview = null;
  importSubmit.textContent = "Проверить файл";
  byId("import-result").replaceChildren();
  formError(importForm);
}

function showImportIssues(content, errors) {
  if (!errors.length) return;
  const list = el("ul");
  for (const [row, message] of errors) list.append(el("li", "Строка " + row + " — " + message));
  content.append(list);
}

importForm.elements.file.addEventListener("change", clearImportPreview);
onSubmit(importForm, async () => {
  const input = importForm.elements.file;
  const file = input.files[0];
  const content = byId("import-result");
  input.disabled = true;
  try {
    if (importPreview?.file === file) {
      const result = await api("/import", { method: "POST", csv: file, checksum: importPreview.checksum });
      importForm.reset();
      clearImportPreview();
      content.append(el("p", "Добавлено: " + result.created + " · Пропущено: " + result.skipped + " · Ошибок: " + result.errors.length));
      showImportIssues(content, result.errors);
      refresh();
      return;
    }
    const result = await api("/import/preview", { method: "POST", csv: file });
    content.replaceChildren(el("p", "Готово к импорту: " + result.ready + " · Дубликатов: " + result.skipped + " · Ошибок: " + result.errors.length));
    if (result.examples.length) {
      const list = el("ul");
      for (const row of result.examples) list.append(el("li", row.row + " · " + row.title + " · " + row.company));
      content.append(list);
    }
    for (const row of result.duplicates) {
      const entry = el("p", "Дубликат в строке " + row.row + " · " + row.title + " ");
      if (row.vacancy_id) entry.append(button("Открыть вакансию", () => showVacancy(row.vacancy_id)));
      content.append(entry);
    }
    showImportIssues(content, result.errors);
    if (result.ready) {
      importPreview = { file, checksum: result.checksum };
      importSubmit.textContent = "Импортировать " + result.ready;
    }
  } finally {
    input.disabled = false;
  }
});

for (const node of document.querySelectorAll("[data-view]")) {
  node.addEventListener("click", () => switchView(node.dataset.view));
}
for (const node of document.querySelectorAll("[data-close]")) {
  node.addEventListener("click", () => {
    const dialog = node.closest("dialog");
    if (!dialog.dataset.busy) dialog.close();
  });
}
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.addEventListener("cancel", (event) => {
    if (dialog.dataset.busy) event.preventDefault();
  });
}
byId("add-vacancy").addEventListener("click", () => openVacancy());
byId("open-import").addEventListener("click", () => {
  importForm.reset();
  clearImportPreview();
  byId("import-dialog").showModal();
});
byId("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { offset = 0; refresh(); }, 230);
});
byId("skill-search").addEventListener("input", showSkillPicks);
byId("skill-category").addEventListener("change", showSkillPicks);
byId("period-preset").addEventListener("change", (event) => {
  const preset = event.target.value;
  if (preset === "custom") {
    byId("from-date").focus();
    return;
  }
  const today = new Date();
  const first = new Date(today);
  first.setUTCDate(first.getUTCDate() - Number(preset) + 1);
  byId("from-date").value = preset === "all" ? "" : first.toISOString().slice(0, 10);
  byId("to-date").value = preset === "all" ? "" : today.toISOString().slice(0, 10);
  refresh();
});
for (const id of ["from-date", "to-date"]) {
  byId(id).addEventListener("change", () => { byId("period-preset").value = "custom"; });
}
byId("reset-filters").addEventListener("click", () => {
  for (const id of ["search", "track", "status-filter", "skill-filter", "from-date", "to-date", "due-from", "due-to"]) byId(id).value = "";
  byId("sort").value = "recent";
  byId("period-preset").value = "all";
  byId("has-salary").checked = false;
  byId("favorite-filter").checked = false;
  byId("archive-filter").value = "active";
  offset = 0;
  refresh();
});
for (const id of ["track", "status-filter", "from-date", "to-date", "sort", "has-salary", "skill-filter", "favorite-filter", "archive-filter", "attempt-layout", "due-from", "due-to"]) {
  byId(id).addEventListener("change", () => { offset = 0; refresh(); });
}
refresh();
