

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
  skills: ["Мои навыки", "Отметь знакомые навыки и составь план обучения."],
  comparison: ["Сравнение вакансий", "Выбери от двух до пяти вакансий и сравни требования."],
  settings: ["Справочники", "Управляй направлениями, метками и версиями резюме."],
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

options(byId("status-filter"), statuses);

async function api(path, { method = "GET", json, csv, checksum, asBlob = false } = {}) {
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
  if (response.ok && asBlob) return response.blob();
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

const payLabels = {hourly: "за час", monthly: "за месяц", yearly: "за год", one_time: "разово", unspecified: "период не указан"};

function salary(item) {
  const { salary_min: low, salary_max: high, salary_currency: currency } = item;
  if (low == null && high == null) return "Зарплата не указана";
  let amount;
  if (low == null) amount = "до " + number.format(high);
  else if (high == null) amount = "от " + number.format(low);
  else amount = number.format(low) + " – " + number.format(high);
  return [amount, currency, payLabels[item.salary_period]].filter(Boolean).join(" ");
}

function originalLink(url, label = "Источник ↗") {
  try {
    const parsed = new URL(url);
    if (!["http:", "https:"].includes(parsed.protocol)) return null;
    const link = el("a", label);
    link.href = parsed.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  } catch {
    return null;
  }
}

let catalog = [];
let tagEntries = [];
let trackEntries = [];
let savedViews = [];
const compared = new Map();
const standaloneViews = ["today", "skills", "comparison", "settings"];
const skillLevels = { learning: "Изучаю", practical: "Могу применять", confident: "Уверенно применяю" };
const priorities = { low: "Низкий", normal: "Средний", high: "Высокий" };
const progressStates = { planned: "Запланировано", active: "В работе", done: "Готово" };
const skillScreen = { tab: "profile", query: "", track: "" };

function replaceOptions(select, choices) {
  const prior = select.value;
  select.replaceChildren();
  options(select, choices);
  if (Object.hasOwn(choices, prior)) select.value = prior;
}

async function loadCatalog() {
  catalog = await api("/skills");
  const names = byId("catalog-names");
  names.replaceChildren(...catalog.map((item) => new Option(item.name, item.name)));
  const categories = [...new Set(catalog.map((entry) => entry.category || "Свои и без категории"))].sort();
  replaceOptions(byId("skill-category"), { "": "Все категории", ...Object.fromEntries(categories.map((name) => [name, name])) });
  byId("catalog-title").textContent = "Каталог навыков · " + catalog.length;
}

async function loadReferenceData() {
  [trackEntries, tagEntries, savedViews] = await Promise.all([api("/tracks"), api("/tags"), api("/saved-views")]);
  for (const entry of trackEntries) tracks[entry.code] = entry.name;
  const labels = Object.fromEntries(trackEntries.map((entry) => [entry.code, entry.name + (entry.archived ? " · архив" : "")]));
  replaceOptions(byId("track"), { "": "Все направления", ...labels });
  replaceOptions(byId("tag-filter"), { "": "Все метки", ...Object.fromEntries(tagEntries.map((item) => [
    item.name, item.name + (item.archived ? " · архив" : ""),
  ])) });
  byId("tag-names").replaceChildren(...tagEntries.filter((entry) => !entry.archived).map((entry) => new Option(entry.name)));
  replaceOptions(byId("saved-view"), { "": "Выбрать", ...Object.fromEntries(savedViews.map((item) => [item.id, item.name])) });
  byId("delete-view").disabled = !byId("saved-view").value;
}

function trackOptionsForVacancy(existing) {
  replaceOptions(vacancyForm.elements.track, Object.fromEntries(
    trackEntries.filter((entry) => !entry.archived || entry.code === existing).map((entry) => [entry.code, entry.name]),
  ));
}

function toggleCompare(item, control) {
  if (compared.has(item.id)) compared.delete(item.id);
  else if (compared.size >= 5) { notify("Для сравнения можно выбрать до пяти вакансий.", true); return; }
  else compared.set(item.id, item.title);
  control.setAttribute("aria-pressed", String(compared.has(item.id)));
  control.textContent = compared.has(item.id) ? "В сравнении" : "Сравнить";
  byId("comparison-count").textContent = compared.size ? String(compared.size) : "";
}

function showSkillPicks() {
  const category = byId("skill-category").value;
  const query = byId("skill-search").value.trim().toLowerCase();
  const matches = catalog.filter((entry) => (!category || (entry.category || "Свои и без категории") === category)
    && [entry.name, ...entry.aliases].some((name) => name.toLowerCase().includes(query)));
  const picks = byId("skill-picks");
  picks.replaceChildren();
  byId("skill-feedback").textContent = matches.length > 30
    ? "Показано 30 из " + matches.length + ". Уточни поиск или выбери категорию."
    : matches.length ? "" : "Совпадений нет. Свой навык можно вписать в поле выше.";
  for (const { name } of matches.slice(0, 30)) {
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

const descriptionField = vacancyForm.elements.description;
const scanSkills = byId("scan-skills");
const scanStatus = byId("skill-scan-status");
const scanResults = byId("skill-scan-results");
const applySuggestions = byId("apply-skill-suggestions");
const skillFields = ["required_skills", "preferred_skills"];
let scanRequest = null;
let skillChoices = [];

function resetSkillScan() {
  scanRequest = null;
  skillChoices = [];
  scanStatus.textContent = "";
  scanResults.replaceChildren();
  scanSkills.disabled = !descriptionField.value.trim();
  applySuggestions.hidden = true;
  applySuggestions.disabled = true;
}

function currentVacancySkills() {
  const values = skillFields.flatMap((key) => vacancyForm.elements[key].value.split(";"));
  const names = new Set(values.map((value) => value.trim().toLowerCase()).filter(Boolean));
  for (const { name, aliases } of catalog) {
    if (aliases.some((alias) => names.has(alias))) names.add(name);
  }
  return names;
}

descriptionField.addEventListener("input", resetSkillScan);
scanSkills.addEventListener("click", async () => {
  resetSkillScan();
  const request = {};
  scanRequest = request;
  scanSkills.disabled = true;
  scanStatus.textContent = "Ищем совпадения в каталоге…";
  try {
    const matches = await api("/skills/suggestions", { method: "POST", json: { description: descriptionField.value } });
    if (scanRequest !== request || !vacancyForm.closest("dialog").open) return;
    const existing = currentVacancySkills();
    const missing = matches.filter(({ name }) => !existing.has(name));
    scanStatus.textContent = missing.length ? "Отметь навыки, которые хочешь добавить."
      : matches.length ? "Все найденные навыки уже указаны." : "В каталоге совпадений не найдено.";
    skillChoices = missing.map(({ name, context }) => {
      const label = el("label");
      const select = el("select");
      options(select, { "": "Пропустить", required_skills: "Обязательный", preferred_skills: "Желательный" });
      label.append(el("strong", name), el("small", context, "muted"), select);
      scanResults.append(label);
      return { name, select };
    });
    applySuggestions.hidden = !missing.length;
  } catch (error) {
    if (scanRequest === request) scanStatus.textContent = error.message;
  } finally {
    if (scanRequest === request) scanSkills.disabled = false;
  }
});

scanResults.addEventListener("change", () => {
  applySuggestions.disabled = !skillChoices.some(({ select }) => select.value);
});

applySuggestions.addEventListener("click", () => {
  const existing = currentVacancySkills();
  let added = 0;
  for (const key of skillFields) {
    const names = skillChoices.filter(({ name, select }) => select.value === key && !existing.has(name));
    if (!names.length) continue;
    const field = vacancyForm.elements[key];
    const values = field.value.split(";").map((value) => value.trim()).filter(Boolean);
    field.value = [...values, ...names.map(({ name }) => name)].join("; ");
    added += names.length;
  }
  resetSkillScan();
  scanStatus.textContent = added ? "Добавлено в форму: " + added + ". Сохрани вакансию, чтобы записать изменения."
    : "Выбранные навыки уже указаны.";
});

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
    actions.append(comparisonButton(item));
    const coverage = el("div", "", "muted");
    const coverageButton = button("Проверить навыки", async () => {
      coverageButton.disabled = true;
      try {
        const [result] = await api("/comparison?" + new URLSearchParams([["ids", item.id]]));
        coverage.replaceChildren(el("p", "Обязательные: " + renderedCoverage(result.required)),
          el("p", "Желательные: " + renderedCoverage(result.preferred)));
        for (const skill of result.skills.filter((entry) => !entry.level || entry.level === "learning")) {
          coverage.append(el("small", skill.name + " · " + (skill.level ? "изучаю" : "нет в профиле") + " "));
        }
      } catch (error) {
        coverage.textContent = error.message;
      } finally {
        coverageButton.disabled = false;
      }
    });
    actions.append(coverageButton);
    content.replaceChildren(heading, ...paragraphs.map((text) => el("p", text, "muted")));
    for (const [label, value] of [
      ["Описание", item.description], ["Личная заметка", item.personal_note],
      ["Обязательные навыки", item.required_skills.join(", ")],
      ["Желательные навыки", item.preferred_skills.join(", ")], ["Метки", item.tags.join(", ")],
    ]) {
      if (value) content.append(el("h3", label), el("p", value, "vacancy-text"));
    }
    content.append(actions, coverage);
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

function comparisonButton(item) {
  const control = button(compared.has(item.id) ? "В сравнении" : "Сравнить", () => toggleCompare(item, control));
  control.setAttribute("aria-pressed", String(compared.has(item.id)));
  return control;
}

function renderedCoverage(coverage) {
  return coverage.total ? coverage.matched + "/" + coverage.total + " · " + number.format(coverage.percent) + "%" : "Нет данных";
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
  actions.append(button("Карточка", () => showVacancy(item.id)), comparisonButton(item));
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
  const cards = byId("vacancy-layout").value === "table"
    ? buildTable(["Вакансия", "Компания", "Направление", "Зарплата", ""], data.items.map((item) => {
        const actions = el("div", "", "card-actions");
        actions.append(button("Открыть", () => showVacancy(item.id)), comparisonButton(item));
        return [item.title, item.company, tracks[item.track] || item.track, salary(item), actions];
      }))
    : el("div", "", "card-grid");
  if (cards.classList.contains("card-grid")) cards.append(...data.items.map(vacancyCard));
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
    const label = item.action ? button(item.label, item.action, "bare-link") : el("span", item.label);
    row.append(label, bar, el("strong", number.format(item.count)));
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

const percent = (ratio) => ratio == null ? "—" : number.format(ratio * 100) + "%";
const ratio = (count, total) => total ? count + "/" + total + " · " + percent(count / total) : "—";
let salaryCurrency = "";
let salaryPeriod = "";
let detailRequest = 0;

function downloadLink(label, path, params) {
  const link = el("a", label, "button-link");
  link.href = "/api/v1" + path + (params ? "?" + params : "");
  link.download = "";
  return link;
}

function analyticsPeriod(params) {
  return (params.get("from") || "За всё время") + " — "
    + (params.get("to") || new Date().toISOString().slice(0, 10)) + " (UTC)"
    + (params.has("track") ? " · " + (tracks[params.get("track")] || params.get("track")) : "");
}

function boundaryLabel(bin, isLast) {
  if (bin.lower === bin.upper) return number.format(bin.lower);
  const exact = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 });
  return exact.format(bin.lower) + (isLast ? " – " : " – до ") + exact.format(bin.upper);
}

function showDetails(title, context, metric, scope, extra = {}) {
  const modal = byId("analytics-details-dialog");
  const content = byId("drill-content");
  byId("drill-title").textContent = title;
  if (!modal.open) modal.showModal();
  const params = new URLSearchParams(scope);
  params.delete("currency");
  params.delete("pay_period");
  for (const [key, value] of Object.entries({ metric, ...extra })) params.set(key, value);
  const exportParams = new URLSearchParams(params);
  exportParams.set("format", "csv");
  async function load(offset = 0) {
    const current = ++detailRequest;
    content.replaceChildren(el("p", "Загрузка…", "muted"));
    const paging = new URLSearchParams(params);
    paging.set("offset", offset);
    paging.set("limit", 25);
    try {
      const result = await api("/analytics/details?" + paging);
      if (current !== detailRequest || !modal.open) return;
      content.replaceChildren(el("p", context, "muted"),
        el("p", analyticsPeriod(params), "muted"),
        downloadLink("Скачать выборку CSV", "/analytics/details", exportParams));
      if (!result.items.length) {
        content.append(el("p", "В выборке нет записей.", "empty"));
        return;
      }
      const attempts = ["sent", "response", "interview", "offer", "status"].includes(metric);
      const data = result.items.map((row) => {
        const open = button("Открыть", () => attempts
          ? openAttemptItem(row) : showVacancy(row.vacancy_id));
        return [row.title, row.company, tracks[row.track] || row.track,
          showTime(row.applied_at || row.created_at),
          row.response_hours == null ? (row.status ? statuses[row.status] : salary(row)) : number.format(row.response_hours) + " ч", open];
      });
      const measure = metric === "status" ? "Статус" : attempts ? "Время до ответа" : "Зарплата";
      if (attempts && metric !== "status") {
        for (const [index, row] of result.items.entries()) if (row.response_hours == null) data[index][4] = "—";
      }
      content.append(buildTable(["Вакансия", "Компания", "Направление", "Дата", measure, ""], data));
      const pager = el("div", "", "card-actions");
      const prev = button("← Назад", () => load(offset - 25));
      const next = button("Далее →", () => load(offset + 25));
      prev.disabled = offset === 0;
      next.disabled = !result.has_more;
      pager.append(prev, el("span", (offset + 1) + "–" + (offset + data.length)), next);
      content.append(pager);
    } catch (error) {
      if (current === detailRequest && modal.open) content.replaceChildren(el("p", error.message, "empty"));
    }
  }
  load();
}

function renderSalary(report) {
  const panel = el("section", "", "panel salary-panel");
  panel.append(el("h2", "Зарплатные вилки"));
  if (!report.currencies.length) {
    panel.append(el("p", "В выборке нет зарплат с указанной валютой.", "muted"));
    return panel;
  }
  if (!report.currencies.some((entry) => entry.currency === salaryCurrency)) salaryCurrency = "";
  const selection = customSelect("Валюта", "salary-currency",
    { "": "Автоматически", ...Object.fromEntries(report.currencies.map((entry) => [entry.currency, entry.currency])) }, salaryCurrency);
  selection.querySelector("select").addEventListener("change", (event) => {
    salaryCurrency = event.target.value;
    salaryPeriod = "";
    refresh();
  });
  const periods = report.currencies.find((entry) => entry.currency === report.currency)?.periods || {};
  if (!Object.hasOwn(periods, salaryPeriod)) salaryPeriod = "";
  const periodControl = customSelect("Период оплаты", "report-pay-period",
    { "": "Автоматически", ...Object.fromEntries(Object.keys(periods).map((code) => [code, payLabels[code]])) }, salaryPeriod);
  periodControl.querySelector("select").addEventListener("change", (event) => {
    salaryPeriod = event.target.value;
    refresh();
  });
  const sample = periods[report.period];
  panel.append(selection, periodControl, el("p", sample ? report.currency + " · " + payLabels[report.period] + " · с зарплатой: " + sample.vacancies
    + " · полных вилок: " + sample.full_ranges : "Для этой валюты нет вакансий.", "muted"));
  if (report.median_midpoint == null) {
    panel.append(el("p", "Для медианы нужны обе границы вилки.", "muted"));
    return panel;
  }
  panel.append(el("strong", "Медиана середины вилки: " + number.format(report.median_midpoint) + " " + report.currency));
  const counts = report.bins.map((bin, i) => ({ label: boundaryLabel(bin, i === report.bins.length - 1), count: bin.count }));
  panel.append(bars("Распределение полных вилок", counts));
  const details = el("details");
  details.append(el("summary", "Показать значения"), buildTable(["Интервал", "Вакансии"], counts.map((entry) => [entry.label, entry.count])));
  panel.append(details);
  return panel;
}

function renderAnalytics(data, params) {
  const total = data.applications_count;
  const stats = [
    ["Сохранено вакансий", data.vacancies_count, "vacancies", "Вакансии по дате добавления"],
    ["Вакансии с зарплатой", ratio(data.salary_count, data.vacancies_count), "salary", "Есть хотя бы одна граница / сохранённые вакансии"],
    ["Отправлено откликов", total, "sent", "Попытки, впервые отправленные в периоде"],
    ["Получили ответ", ratio(data.responses_count, total), "response", "Попытки с ответом к концу периода / отправленные"],
    ["Дошли до интервью", ratio(data.interview_count, total), "interview", "Зафиксированное интервью к концу периода / отправленные"],
    ["Получили оффер", ratio(data.offer_count, total), "offer", "Зафиксированный оффер к концу периода / отправленные"],
    ["Медиана до ответа", data.median_response_hours == null ? "—" : number.format(data.median_response_hours) + " ч",
      "response", "Медиана среди " + data.responses_count + " попыток с ответом"],
  ];
  const metrics = el("div", "", "metrics");
  for (const [name, value, metricId, formula] of stats) {
    const metric = el("article", "", "metric");
    metric.append(button(name, () => showDetails(name, formula, metricId, params), "bare-link"),
      el("strong", value), el("small", formula, "muted"));
    metrics.append(metric);
  }
  const panels = el("div", "", "report-panels");
  panels.append(
    bars("Навыки в вакансиях", data.skills.map((skill) => ({
      label: skill.name, count: skill.mentions,
      description: skill.name + " · обязательный в " + skill.required + ", желательный в " + skill.preferred,
      action: () => showDetails(skill.name, "Вакансии с этим навыком", "skill", params, { skill: skill.name }),
    }))),
    bars("Текущие статусы", data.statuses.map((item) => ({
      label: statuses[item.status], count: item.count,
      action: () => showDetails(statuses[item.status], "Текущий статус попыток, созданных в периоде", "status", params, { status: item.status }),
    }))),
    renderSalary(data.salary),
  );
  const directions = el("section", "", "panel activity");
  directions.append(el("h2", "Сравнение направлений"));
  if (!data.directions.length) directions.append(el("p", "За этот период данных нет.", "muted"));
  else directions.append(buildTable(["Направление", "Вакансии", "С зарплатой", "Ответы", "Интервью", "Офферы", "Топ навыков"],
    data.directions.map((entry) => {
      const scope = new URLSearchParams(params);
      scope.set("track", entry.code);
      const detailButton = (label, metric) => button(label, () => showDetails(
        entry.name, "Выборка по направлению", metric, scope), "bare-link");
      const skills = el("div");
      for (const skill of entry.skills) skills.append(button(skill.name + " · " + skill.mentions, () =>
        showDetails(skill.name, "Вакансии с этим навыком", "skill", scope, { skill: skill.name }), "bare-link"));
      return [entry.name, detailButton(entry.vacancies, "vacancies"), detailButton(ratio(entry.with_salary, entry.vacancies), "salary"),
        detailButton(ratio(entry.responses, entry.applications), "response"),
        detailButton(ratio(entry.interviews, entry.applications), "interview"),
        detailButton(ratio(entry.offers, entry.applications), "offer"), skills];
    })));
  const exportParams = new URLSearchParams(params);
  if (data.salary.currency) exportParams.set("currency", data.salary.currency);
  if (data.salary.period) exportParams.set("pay_period", data.salary.period);
  byId("analytics-export").href = "/api/v1/analytics/export?" + exportParams;
  workspace.replaceChildren(el("p", analyticsPeriod(params), "muted analytics-period"),
    metrics, activityChart(data.activity), directions, panels);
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

function interviewCalendarLink(item) {
  return downloadLink("В календарь (.ics)", "/applications/" + item.application_id + "/items/" + item.id + "/calendar.ics");
}

function upcomingInterviewExport(before) {
  const toolbar = el("div", "", "toolbar");
  const reminder = customSelect("Напоминание", "interview-reminder",
    { 15: "За 15 минут", 30: "За 30 минут", 60: "За час" }, "");
  const select = reminder.querySelector("select");
  select.prepend(new Option("Без напоминания", "", true, true));
  const control = button("Скачать ближайшие интервью (.ics)", async () => {
    control.disabled = true;
    notify("");
    try {
      const params = new URLSearchParams({ before });
      if (select.value) params.set("reminder", select.value);
      const file = await api("/today/interviews.ics?" + params, { asBlob: true });
      const url = URL.createObjectURL(file);
      const link = el("a");
      link.href = url;
      link.download = "careerlens-interviews.ics";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      if (control.isConnected) notify(error.message, true);
    } finally {
      control.disabled = false;
    }
  });
  toolbar.append(reminder, control);
  return toolbar;
}

function renderToday(data, before) {
  const now = new Date();
  const tomorrow = localDay(null, 1);
  const groups = [
    ["Просрочено", []], ["До конца дня", []], ["Следующие 6 дней", []],
  ];
  for (const item of data.items) {
    const due = new Date(item.due_at);
    groups[due < now ? 0 : due < tomorrow ? 1 : 2][1].push(item);
  }
  workspace.replaceChildren(upcomingInterviewExport(before));
  const panels = el("div", "", "today-panels");
  for (const [label, items] of groups) {
    const panel = el("section", "", "panel");
    panel.append(el("h2", label));
    if (!items.length) panel.append(el("p", "Действий нет.", "muted"));
    for (const item of items) {
      const row = el("article", "", "agenda-row");
      row.append(el("strong", item.text), el("p", itemKinds[item.kind] + " · " + showTime(item.due_at), "muted"));
      const actions = el("div", "", "card-actions");
      actions.append(button(item.title + " · " + item.company, () => openAttemptItem(item)));
      if (item.kind === "interview") actions.append(interviewCalendarLink(item));
      row.append(actions);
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
  if (view === "skills" || view === "comparison" || view === "settings") {
    try {
      if (view === "settings") {
        const resumes = await api("/resume-versions");
        if (requestId === identity) renderSettings(resumes);
      } else if (view === "skills") {
        const data = await api("/skills/gaps?" + new URLSearchParams(skillScreen.track ? { track: skillScreen.track } : {}));
        if (requestId === identity) renderSkills(data);
      } else {
        const ids = [...compared.keys()];
        const data = ids.length < 2 ? [] : await api("/comparison?" + new URLSearchParams(ids.map((id) => ["ids", id])));
        if (requestId === identity) renderComparison(data);
      }
    } catch (error) {
      if (requestId === identity) workspace.replaceChildren(el("p", error.message, "empty"));
      if (view === "comparison" && requestId === identity) {
        workspace.append(button("Сбросить выбор", () => {
          compared.clear(); byId("comparison-count").textContent = ""; refresh();
        }));
      }
    } finally {
      if (requestId === identity) workspace.setAttribute("aria-busy", "false");
    }
    return;
  }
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
    if (salaryCurrency) params.set("currency", salaryCurrency);
    if (salaryPeriod) params.set("pay_period", salaryPeriod);
  } else {
    if (byId("skill-filter").value.trim()) params.set("skill", byId("skill-filter").value.trim());
    if (byId("has-salary").checked) params.set("has_salary", "true");
    params.set("sort", byId("sort").value);
    if (byId("favorite-filter").checked) params.set("favorite", "true");
    if (byId("tag-filter").value) params.set("tag", byId("tag-filter").value);
    if (view === "vacancies") params.set("archive", byId("archive-filter").value);
    if (byId("search").value) params.set("search", byId("search").value);
    byId("vacancy-export").href = "/api/v1/vacancies/export?" + params;
    params.set("limit", pageSize);
    params.set("offset", offset);
  }
  try {
    const data = await api(endpoint + "?" + params);
    if (requestId !== identity) return;
    if (view === "today") renderToday(data, params.get("before"));
    else if (view === "analytics") renderAnalytics(data, params);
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
  byId("toolbar").hidden = standaloneViews.includes(view);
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
  trackOptionsForVacancy(item?.track);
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
  resetSkillScan();
  byId("vacancy-dialog").showModal();
}

onSubmit(vacancyForm, async () => {
  const body = Object.fromEntries(new FormData(vacancyForm));
  body.tags = body.tags.split(";").map((tag) => tag.trim()).filter(Boolean);
  for (const key of ["work_format", "closing_date", "description", "personal_note", "employment_type", "seniority", "salary_period"]) {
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
  await Promise.all([loadCatalog(), loadReferenceData()]);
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
let afterEditor = null;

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

function editAttempt(title, fields, action, after = () => openApplication(vacancyForApplication)) {
  byId("editor-title").textContent = title;
  byId("editor-fields").replaceChildren(...fields);
  formError(editorForm);
  saveEditor = action;
  afterEditor = after;
  editor.showModal();
}

onSubmit(editorForm, async () => {
  await saveEditor(Object.fromEntries(new FormData(editorForm)));
  editor.close();
  await afterEditor?.();
  refresh();
});

function resumeName(resume) {
  return resume.name + (resume.archived ? " · архив" : "");
}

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
  const profile = button("Контакт и резюме", async () => {
    profile.disabled = true;
    formError(applicationForm);
    try {
      const resumes = await api("/resume-versions?include_archived=false");
      if (!profile.isConnected || !applicationForm.closest("dialog").open) return;
      const choices = { "": "Без версии из справочника" };
      for (const resume of resumes) choices[resume.id] = resumeName(resume);
      if (data.resume && !Object.hasOwn(choices, data.resume.id)) {
        choices[data.resume.id] = data.resume.name + " · текущая версия";
      }
      const fields = [
        editorField("Контакт", "contact", "textarea", data.contact, 2000),
        customSelect("Версия резюме", "resume_version_id", choices, data.resume_version_id || ""),
        editorField("Метка резюме без ссылки", "resume_label", "text", data.resume_label, 160),
      ];
      if (!resumes.length) fields.push(el("p", "Добавь версию резюме в разделе «Справочники».", "muted"));
      editAttempt("Контакт и резюме", fields, (values) => api(prefix + "/profile", {
        method: "PATCH", json: { ...values, resume_version_id: values.resume_version_id || null },
      }));
    } catch (error) {
      if (profile.isConnected) formError(applicationForm, error.message);
    } finally {
      profile.disabled = false;
    }
  });
  actions.append(profile);
  root.replaceChildren(el("h3", "Работа по отклику"), actions);
  if (data.resume) {
    const link = originalLink(data.resume.url, resumeName(data.resume) + " ↗");
    if (link) {
      const line = el("p", "Резюме: ", "muted");
      line.append(link);
      root.append(line);
    }
  } else if (data.resume_label) root.append(el("p", "Резюме: " + data.resume_label, "muted"));
  if (data.contact) root.append(el("p", data.contact, "vacancy-text"));
  for (const entry of data.items) {
    const row = el("article", "", "agenda-row");
    const label = itemKinds[entry.kind] + (entry.due_at ? " · " + showTime(entry.due_at) : "");
    row.append(el("small", label + (entry.completed_at ? " · завершено" : "")), el("p", entry.text, "vacancy-text"));
    const controls = el("div", "", "card-actions");
    controls.append(button("Изменить", () => editItem(entry.kind, entry)));
    if (entry.kind === "interview" && !entry.completed_at) controls.append(interviewCalendarLink(entry));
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
      await loadCatalog();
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
  salaryCurrency = "";
  salaryPeriod = "";
  byId("has-salary").checked = false;
  byId("favorite-filter").checked = false;
  byId("archive-filter").value = "active";
  byId("tag-filter").value = "";
  byId("saved-view").value = "";
  byId("delete-view").disabled = true;
  offset = 0;
  refresh();
});
for (const id of ["track", "status-filter", "from-date", "to-date", "sort", "has-salary", "skill-filter", "favorite-filter", "archive-filter", "attempt-layout", "due-from", "due-to", "tag-filter", "vacancy-layout"]) {
  byId(id).addEventListener("change", () => { offset = 0; refresh(); });
}
function buildTable(headers, data) {
  const wrap = el("div", "", "chart-scroll workspace-table");
  const table = el("table", "", "activity-table");
  const header = table.createTHead().insertRow();
  for (const name of headers) header.append(el("th", name));
  const body = table.createTBody();
  for (const values of data) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
    }
  }
  wrap.append(table);
  return wrap;
}

function customSelect(label, name, values, current) {
  const field = el("label", label);
  const select = el("select");
  select.name = name;
  options(select, values);
  select.value = current;
  field.append(select);
  return field;
}

function editLearning(entry) {
  editAttempt("План обучения · " + entry.name, [
    customSelect("Приоритет", "priority", priorities, entry.priority || "normal"),
    customSelect("Прогресс", "progress", progressStates, entry.progress || "planned"),
    editorField("Заметка", "note", "textarea", entry.learning_note, 2000),
  ], (values) => api("/skills/" + entry.id + "/learning", { method: "PUT", json: values }), loadCatalog);
}

function editSkillProfile(entry) {
  editAttempt("Навык · " + entry.name, [
    customSelect("Уровень", "level", skillLevels, entry.profile_level || "learning"),
    editorField("Заметка или ссылка на практику", "note", "textarea", entry.profile_note, 2000),
  ], (values) => api("/skills/" + entry.id + "/profile", { method: "PUT", json: values }), loadCatalog);
}

async function applyWorkspaceChange(action, after) {
  try {
    await action();
    await after();
    refresh();
  } catch (error) {
    notify(error.message, true);
  }
}

function renderSkills(gaps) {
  const toolbar = el("div", "", "toolbar");
  for (const [tab, title] of [["profile", "Профиль"], ["catalog", "Каталог"], ["gaps", "Пробелы"], ["plan", "План обучения"]]) {
    const control = button(title, () => { skillScreen.tab = tab; refresh(); });
    control.setAttribute("aria-pressed", String(skillScreen.tab === tab));
    toolbar.append(control);
  }
  const query = el("input");
  query.type = "search";
  query.placeholder = "Название, категория или синоним";
  query.setAttribute("aria-label", "Поиск навыков");
  query.value = skillScreen.query;
  toolbar.append(query);
  if (skillScreen.tab === "catalog") toolbar.append(button("Добавить свой навык", () => {
    editAttempt("Свой навык", [editorField("Название", "name", "text", "", 100, true)],
      (values) => api("/skills", { method: "POST", json: values }), loadCatalog);
  }));
  if (skillScreen.tab === "gaps") {
    const filter = customSelect("Направление", "gap-track",
      { "": "Все направления", ...Object.fromEntries(trackEntries.map((entry) => [entry.code, entry.name])) }, skillScreen.track);
    filter.querySelector("select").addEventListener("change", (event) => {
      skillScreen.track = event.target.value; refresh();
    });
    toolbar.append(filter);
  }
  const result = el("div");
  function paint() {
    const term = skillScreen.query.trim().toLowerCase();
    const matches = (entry) => [entry.name, entry.category || "", ...entry.aliases].some((value) => value.toLowerCase().includes(term));
    const entries = catalog.filter((entry) => matches(entry) && (
      skillScreen.tab === "catalog" || (skillScreen.tab === "profile" ? entry.profile_level : entry.progress)));
    result.replaceChildren();
    if (skillScreen.tab === "gaps") {
      const skillsById = new Map(catalog.map((entry) => [entry.id, entry]));
      for (const gap of gaps) {
        const entry = skillsById.get(gap.skill_id);
        if (!entry || !matches(entry)) continue;
        const row = el("details", "", "panel gap-row");
        row.append(el("summary", gap.name + " · " + gap.total + " вакансий · обязательно в " + gap.required_count));
        const list = el("div", "", "card-actions");
        for (const item of gap.vacancies) list.append(button(item.title + " · " + item.company, () => showVacancy(item.id)));
        row.append(list, button(entry.progress ? "Открыть в плане" : "Добавить в план", () => editLearning(entry)));
        result.append(row);
      }
    } else if (entries.length) {
      result.append(buildTable(["Навык", "Состояние", "Заметка", ""], entries.map((entry) => {
        const controls = el("div", "", "card-actions");
        const learning = skillScreen.tab === "plan";
        controls.append(button(learning ? "Изменить план" : "Указать уровень",
          () => learning ? editLearning(entry) : editSkillProfile(entry)));
        if (skillScreen.tab === "catalog") controls.append(button("В план", () => editLearning(entry)));
        if (learning || skillScreen.tab === "profile") controls.append(button("Убрать", () => applyWorkspaceChange(
          () => api("/skills/" + entry.id + (learning ? "/learning" : "/profile"), { method: "DELETE" }), loadCatalog)));
        const state = learning ? priorities[entry.priority] + " · " + progressStates[entry.progress] : skillLevels[entry.profile_level] || "—";
        return [entry.name, state, (learning ? entry.learning_note : entry.profile_note) || entry.category || "—", controls];
      })));
    }
    if (!result.childElementCount) result.append(el("p", "Здесь пока нет записей. Навыки можно добавить из каталога.", "empty"));
  }
  query.addEventListener("input", () => { skillScreen.query = query.value; paint(); });
  workspace.replaceChildren(toolbar, result);
  paint();
}

function renderComparison(vacancies) {
  workspace.replaceChildren();
  const picks = el("div", "", "card-actions");
  for (const [id, title] of compared) picks.append(button("× " + title, () => {
    compared.delete(id);
    byId("comparison-count").textContent = compared.size ? String(compared.size) : "";
    refresh();
  }));
  picks.append(button("К вакансиям", () => switchView("vacancies")));
  workspace.append(picks);
  if (compared.size < 2) {
    workspace.append(el("p", "Нажми «Сравнить» на двух или более вакансиях.", "empty"));
    return;
  }
  const skills = new Map();
  for (const vacancy of vacancies) for (const entry of vacancy.skills) skills.set(entry.skill_id, entry.name);
  const catalogById = new Map(catalog.map((entry) => [entry.id, entry]));
  const data = [
    ["Компания", ...vacancies.map((v) => v.company)],
    ["Направление", ...vacancies.map((v) => tracks[v.track] || v.track)],
    ["Формат", ...vacancies.map((v) => [workFormats[v.work_format], v.location].filter(Boolean).join(" · ") || "—")],
    ["Зарплата", ...vacancies.map(salary)],
    ["Обязательные", ...vacancies.map((v) => renderedCoverage(v.required))],
    ["Желательные", ...vacancies.map((v) => renderedCoverage(v.preferred))],
  ];
  for (const [id, name] of [...skills].sort((a, b) => a[1].localeCompare(b[1], "ru"))) {
    const cell = el("div");
    cell.append(el("strong", name));
    const item = catalogById.get(id);
    if (item && (!item.profile_level || item.profile_level === "learning")) {
      cell.append(button(item.progress ? "В плане" : "Добавить навык в план", () => editLearning(item)));
    }
    data.push([cell, ...vacancies.map((v) => {
      const entry = v.skills.find((skill) => skill.skill_id === id);
      return entry ? [entry.requirement === "required" ? "Обязательный" : "Желательный",
        skillLevels[entry.level] || "нет в профиле"].join(" · ") : "—";
    })]);
  }
  workspace.append(buildTable(["Параметр", ...vacancies.map((v) => v.title)], data));
}

function renderSettings(resumes) {
  const columns = el("div", "", "today-panels");
  const reload = loadReferenceData;
  const checkbox = (checked) => customSelect("Состояние", "archived",
    { false: "Активно", true: "В архиве" }, String(checked));
  function trackEditor(entry = null) {
    const fields = [editorField("Название", "name", "text", entry?.name, 100, true), checkbox(entry?.archived || false)];
    if (!entry) {
      const code = editorField("Код для CSV, например qa_engineer", "code", "text", "", 40, true);
      code.querySelector("input").pattern = "[a-z][a-z0-9_]{0,39}";
      fields.unshift(code);
    }
    editAttempt("Направление", fields, (values) => api("/tracks/" + (entry?.code || values.code), {
      method: "PUT", json: { name: values.name, archived: values.archived === "true" },
    }), reload);
  }
  function tagEditor(entry = null) {
    editAttempt("Метка", [editorField("Название", "name", "text", entry?.name, 40, true), checkbox(entry?.archived || false)],
      (values) => api("/tags" + (entry ? "?" + new URLSearchParams({ previous: entry.name }) : ""), {
        method: "PUT", json: { name: values.name, archived: values.archived === "true" },
      }), reload);
  }
  for (const [title, list, edit] of [["Направления", trackEntries, trackEditor], ["Метки", tagEntries, tagEditor]]) {
    const panel = el("section", "", "panel");
    panel.append(el("h2", title), button("Добавить", () => edit()));
    for (const item of list) {
      const row = el("div", "", "agenda-row");
      row.append(el("strong", item.name + (item.archived ? " · архив" : "")));
      if (item.code) row.append(el("small", item.code));
      row.append(button("Изменить", () => edit(item)));
      panel.append(row);
    }
    columns.append(panel);
  }
  const resumePanel = el("section", "", "panel");
  resumePanel.append(el("h2", "Версии резюме"), button("Добавить резюме", () => editAttempt("Новая версия резюме", [
    editorField("Название версии", "name", "text", "", 160, true),
    editorField("Ссылка на резюме", "url", "url", "", 2083, true),
  ], (values) => api("/resume-versions", { method: "POST", json: values }), null)));
  if (!resumes.length) resumePanel.append(el("p", "Сохрани ссылку, чтобы выбирать эту версию в откликах.", "muted"));
  for (const resume of resumes) {
    const row = el("div", "", "agenda-row");
    const link = originalLink(resume.url, resumeName(resume) + " ↗");
    const archive = button(resume.archived ? "Вернуть из архива" : "Архивировать", async () => {
      archive.disabled = true;
      try {
        await api("/resume-versions/" + resume.id, { method: "PATCH", json: { archived: !resume.archived } });
        if (view === "settings") refresh();
      } catch (error) {
        if (view === "settings") notify(error.message, true);
      } finally {
        archive.disabled = false;
      }
    });
    row.append(link || el("strong", resumeName(resume)), archive);
    resumePanel.append(row);
  }
  columns.append(resumePanel);
  workspace.replaceChildren(columns);
}

const savedFields = {
  search: "search", track: "track", skill: "skill-filter", tag: "tag-filter", sort: "sort",
  archive: "archive-filter", favorite: "favorite-filter", has_salary: "has-salary", layout: "vacancy-layout",
};

byId("saved-view").addEventListener("change", (event) => {
  const selection = savedViews.find((row) => row.id === event.target.value);
  byId("delete-view").disabled = !selection;
  if (!selection) return;
  for (const [key, id] of Object.entries(savedFields)) {
    const field = byId(id);
    if (field.type === "checkbox") field.checked = selection.filters[key];
    else field.value = selection.filters[key];
  }
  offset = 0;
  refresh();
});

byId("save-view").addEventListener("click", () => {
  let created;
  editAttempt("Новая подборка", [editorField("Название", "name", "text", "", 80, true)], async (values) => {
    const filters = Object.fromEntries(Object.entries(savedFields).map(([key, id]) => {
      const field = byId(id);
      return [key, field.type === "checkbox" ? field.checked : field.value];
    }));
    created = await api("/saved-views", { method: "POST", json: { name: values.name, filters } });
  }, async () => {
    await loadReferenceData();
    byId("saved-view").value = created.id;
    byId("delete-view").disabled = false;
  });
});

byId("delete-view").addEventListener("click", () => {
  const selection = savedViews.find((row) => row.id === byId("saved-view").value);
  if (selection && window.confirm("Удалить подборку «" + selection.name + "»?")) {
    applyWorkspaceChange(() => api("/saved-views/" + selection.id, { method: "DELETE" }), loadReferenceData);
  }
});

Promise.all([loadCatalog(), loadReferenceData()]).then(refresh).catch((error) => {
  workspace.setAttribute("aria-busy", "false");
  workspace.replaceChildren(el("p", error.message, "empty"), button("Повторить", () => window.location.reload()));
});
