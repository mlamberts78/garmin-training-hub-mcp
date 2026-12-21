"use strict";

const english = document.documentElement.lang === "en";
const dashboardLocale = english ? "en-GB" : "nl-NL";
const ui = (dutch, englishLabel) => english ? englishLabel : dutch;

const historyBack = document.querySelector("[data-history-back]");
let confirmHistoryBack = () => true;
if (historyBack) {
  const safePage = document.body.hasAttribute("data-history-target");
  const browserNavigation = window.navigation;
  const historyKey = "graHistoryPage";
  let canGoBack;
  if (browserNavigation?.currentEntry) {
    canGoBack = () => {
      const current = browserNavigation.currentEntry;
      const previous = browserNavigation.entries()[current.index - 1];
      return previous?.getState()?.[historyKey] === true || Boolean(safePage && previous?.sameDocument);
    };
    const markPage = () => {
      const state = browserNavigation.currentEntry.getState();
      if (state?.[historyKey] !== safePage) {
        browserNavigation.updateCurrentEntry({ state: { ...state, [historyKey]: safePage } });
      }
      historyBack.disabled = !canGoBack();
    };
    browserNavigation.addEventListener("currententrychange", markPage);
    window.addEventListener("pageshow", markPage);
    markPage();
  } else {
    // Older browsers cannot inspect the preceding entry. Require a same-tab handoff
    // from an app page as well as a matching referrer, without recording a URL stack.
    const backKey = "graInternalBack";
    const remember = (allowed) =>
      history.replaceState({ ...history.state, [backKey]: allowed }, "");
    let referrerMatches = false;
    try {
      const previous = sessionStorage.getItem(historyKey);
      sessionStorage.removeItem(historyKey);
      referrerMatches = Boolean(previous && document.referrer === previous);
      window.addEventListener("pagehide", () => {
        if (safePage) sessionStorage.setItem(historyKey, location.origin + location.pathname + location.search);
      });
    } catch {
      // Storage can be disabled. Unverified entries leave the button disabled.
    }
    if (history.state?.[backKey] === undefined) {
      const isNewEntry = performance.getEntriesByType("navigation")[0]?.type === "navigate";
      remember(isNewEntry && referrerMatches && history.length > 1);
    }
    canGoBack = () => history.state?.[backKey] === true;
    const updateBack = () => { historyBack.disabled = !canGoBack(); };
    window.addEventListener("pageshow", updateBack);
    window.addEventListener("hashchange", () => {
      if (safePage && history.state?.[backKey] === undefined) remember(true);
      updateBack();
    });
    updateBack();
  }
  historyBack.addEventListener("click", () => {
    if (canGoBack() && confirmHistoryBack()) history.back();
  });
}

const languageSwitch = document.querySelector(".language-switch");
languageSwitch?.addEventListener("change", () => window.location.assign(languageSwitch.value));

// On phones the sidebar opens as a bottom sheet from the "More" tab.
const navigationSheet = document.querySelector("#main-navigation");
const navigationOpen = document.querySelector("[data-navigation-open]");
const navigationScrim = document.querySelector(".nav-scrim");
function showNavigation(open) {
  if (!navigationSheet || !navigationOpen) return;
  navigationSheet.classList.toggle("sidebar-open", open);
  navigationOpen.setAttribute("aria-expanded", String(open));
  if (navigationScrim) navigationScrim.hidden = !open;
  if (open) navigationSheet.querySelector(".sidebar-close")?.focus();
}
navigationOpen?.addEventListener("click", () =>
  showNavigation(!navigationSheet.classList.contains("sidebar-open")));
for (const button of document.querySelectorAll("[data-navigation-close]")) {
  button.addEventListener("click", () => {
    showNavigation(false);
    navigationOpen?.focus();
  });
}
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !navigationSheet?.classList.contains("sidebar-open")) return;
  showNavigation(false);
  navigationOpen?.focus();
});

// Dark is the default theme. The theme button stores the choice in a cookie,
// which the server renders as data-theme so pages load without a flash.
const themeButton = document.querySelector("[data-theme-toggle]");
const darkTheme = () => document.documentElement.dataset.theme !== "light";
function labelThemeButton() {
  if (!themeButton) return;
  const label = darkTheme()
    ? ui("Lichte weergave inschakelen", "Switch to light mode")
    : ui("Donkere weergave inschakelen", "Switch to dark mode");
  themeButton.setAttribute("aria-label", label);
  themeButton.title = label;
}
labelThemeButton();
themeButton?.addEventListener("click", () => {
  const next = darkTheme() ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  document.cookie = `gra_theme=${next}; Path=/; Max-Age=31536000; SameSite=Lax`;
  // The browser chrome follows the new page background without a reload.
  const canvas = getComputedStyle(document.documentElement).getPropertyValue("--canvas").trim();
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", canvas);
  document.querySelector('meta[name="color-scheme"]')?.setAttribute("content", next);
  labelThemeButton();
  document.dispatchEvent(new Event("themechange"));
});
// Charts redraw with the colors of the new theme.
const onThemeChange = (redraw) => document.addEventListener("themechange", redraw);

// Scrollable tab rows on phones keep the current tab in view.
for (const tabs of document.querySelectorAll(".tabs")) {
  const current = tabs.querySelector("[aria-current]");
  if (!current || tabs.scrollWidth <= tabs.clientWidth) continue;
  tabs.scrollLeft += current.getBoundingClientRect().left - tabs.getBoundingClientRect().left - 16;
}

// Extensive history starts closed on phones; charts inside draw once the section opens.
if (window.matchMedia("(max-width: 40rem)").matches) {
  for (const details of document.querySelectorAll("details[data-phone-closed]")) details.open = false;
}

// Keep the calendar and navigation available while shortcuts are collapsed.
for (const menu of document.querySelectorAll(".range-picker details")) {
  document.addEventListener("click", (event) => {
    if (!menu.contains(event.target)) menu.open = false;
  });
  menu.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });
}
for (const toggle of document.querySelectorAll(".period-toggle")) {
  const picker = toggle.closest(".range-picker");
  toggle.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") !== "true";
    toggle.setAttribute("aria-expanded", String(open));
    picker.toggleAttribute("data-expanded", open);
  });
}
// Standalone filters and collapsed period pickers apply changes immediately.
for (const select of document.querySelectorAll(".period-form select, form[data-autosubmit] select")) {
  select.addEventListener("change", () => {
    const form = select.form;
    const type = form.querySelector('select[name="type"]');
    if (select.name === "sport" && type) type.value = "";
    const button = form.querySelector("button[type=submit]");
    if (form.hasAttribute("data-autosubmit") || !button) {
      form.requestSubmit();
    }
  });
}

// Chart colors follow the light or dark theme defined in dashboard.css.
const chartColor = (name) =>
  getComputedStyle(document.documentElement).getPropertyValue(`--chart-${name}`).trim();
// Phones get larger chart text so axis labels stay readable.
const phoneScreen = window.matchMedia("(max-width: 42rem)");
const chartFont = () => `${phoneScreen.matches ? 13 : 11}px ${getComputedStyle(document.body).fontFamily}`;

function withAlpha(color, alpha) {
  if (!/^#[0-9a-f]{6}$/i.test(color)) return color;
  const value = parseInt(color.slice(1), 16);
  return `rgba(${value >> 16}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`;
}

// A soft gradient under each connected run of a line: runs are lists of [x, y] points.
function fillArea(context, runs, top, bottom, color) {
  // Before the stylesheet applies the chart colors are empty; WebKit then rejects the color
  // stop, which would stop every later chart. The fill follows on the redraw after layout.
  if (!/^#[0-9a-f]{6}$/i.test(color)) return;
  const gradient = context.createLinearGradient(0, top, 0, bottom);
  gradient.addColorStop(0, withAlpha(color, 0.22));
  gradient.addColorStop(1, withAlpha(color, 0.02));
  context.fillStyle = gradient;
  for (const run of runs) {
    if (run.length < 2) continue;
    context.beginPath();
    context.moveTo(run[0][0], bottom);
    for (const [px, py] of run) context.lineTo(px, py);
    context.lineTo(run.at(-1)[0], bottom);
    context.closePath();
    context.fill();
  }
}

// Dashed horizontal grid line with its axis label, the style of the Investment Hub charts.
function gridLine(context, label, left, right, row) {
  context.setLineDash([3, 3]);
  context.beginPath();
  context.moveTo(left, row);
  context.lineTo(right, row);
  context.stroke();
  context.setLineDash([]);
  context.fillText(label, left - 6, row + 4);
}

// The selected moment: a dashed pointer line and a ringed point on each series.
function drawPointer(context, cursor, top, bottom, dots) {
  context.save();
  context.setLineDash([4, 4]);
  context.lineWidth = 1;
  context.strokeStyle = chartColor("text");
  context.beginPath();
  context.moveTo(cursor, top);
  context.lineTo(cursor, bottom);
  context.stroke();
  context.setLineDash([]);
  context.lineWidth = 2;
  context.strokeStyle = chartColor("surface");
  for (const [py, color] of dots) {
    context.fillStyle = color;
    context.beginPath();
    context.arc(cursor, py, 4.5, 0, Math.PI * 2);
    context.fill();
    context.stroke();
  }
  context.restore();
}

const vo2Profile = document.querySelector("#vo2-profile");
if (vo2Profile) {
  document.querySelector("[data-vo2-profile-open]").addEventListener("click", () => vo2Profile.showModal());
  vo2Profile.querySelector("[data-vo2-profile-close]").addEventListener("click", () => vo2Profile.close());
}

for (const button of document.querySelectorAll("button[data-confirm]")) {
  button.form.addEventListener("submit", (event) => {
    if (event.submitter === button && !window.confirm(button.dataset.confirm)) event.preventDefault();
  });
}

for (const form of document.querySelectorAll("[data-workout-builder]")) {
  const definition = JSON.parse(form.dataset.workoutBuilder);
  const fields = form.querySelectorAll("[data-field]");
  for (const field of fields) {
    if (definition[field.dataset.field] != null) field.value = definition[field.dataset.field];
  }
  const steps = form.querySelector("[data-steps]");
  const stepTemplate = form.querySelector("[data-step-template]");
  const repeatTemplate = form.querySelector("[data-repeat-template]");
  const sport = form.querySelector('[data-field="sport_type"]');
  const environment = form.querySelector('[data-field="activity_type"]');
  const sports = JSON.parse(form.dataset.workoutSports);
  const limits = JSON.parse(form.dataset.targetLimits);
  const localNotice = form.querySelector("[data-local-workout]");

  function filterOptions(select, supported) {
    for (const option of select.options) {
      option.hidden = Boolean(option.value) && !supported.includes(option.value);
      option.disabled = option.hidden;
      if (option.hidden && option.selected) select.value = "";
    }
  }

  const decimalLabel = value => String(value).replace(".", english ? "." : ",");
  const isPace = type => type === "pace" || type === "rowing_pace";
  const supportsPace = () => sports[sport.value].target_types.includes("pace");

  function parseClock(value) {
    const match = /^(\d+):([0-5]\d)$/.exec(value.trim());
    return match ? Number(match[1]) * 60 + Number(match[2]) : NaN;
  }

  function decimal(value) {
    return /^\d+(?:[.,]\d{1,3})?$/.test(value.trim()) ? Number(value.replace(",", ".")) : NaN;
  }

  function stepDuration(type, value) {
    if (type === "lap_button") return null;
    return type === "distance" ? Math.round(decimal(value) * 1000) : parseClock(value);
  }

  function targetValue(type, input) {
    if (isPace(type)) return parseClock(input.value);
    return type === "speed" ? decimal(input.value) : /^\d+$/.test(input.value.trim()) ? Number(input.value) : NaN;
  }

  // The slowest pace corresponds to the lowest speed. Keep whole seconds on round trips.
  function reciprocal(value) {
    return value > 0 ? 3600 / value : NaN;
  }

  function addStep(container, item = { kind: "run", duration: { type: "time", value: 300 } }) {
    const node = stepTemplate.content.firstElementChild.cloneNode(true);
    const durationType = node.querySelector("[data-duration-type]");
    const durationValue = node.querySelector("[data-duration-value]");
    const targetType = node.querySelector("[data-target-type]");
    const targetLow = node.querySelector("[data-target-low]");
    const targetHigh = node.querySelector("[data-target-high]");
    const equivalent = node.querySelector("[data-target-equivalent]");
    node.querySelector("[data-step-kind]").value = item.kind;
    node.querySelector("[data-step-intensity]").value = item.intensity ?? "";
    durationType.value = item.duration.type;
    const amount = item.duration.value;
    durationValue.value = amount == null ? "" : durationType.value === "distance"
      ? decimalLabel(amount / 1000) : clockLabel(amount);
    targetType.value = item.target?.type ?? "";
    let previous = targetType.value;
    function formatBound(value) {
      if (value == null || !Number.isFinite(Number(value))) return value ?? "";
      return isPace(targetType.value) ? clockLabel(value) : decimalLabel(value);
    }
    targetLow.value = formatBound(item.target?.low);
    targetHigh.value = formatBound(item.target?.high);

    function validate() {
      const amount = stepDuration(durationType.value, durationValue.value);
      const distance = durationType.value === "distance";
      durationValue.setCustomValidity(amount === null || (amount > 0 && amount <= 100000) ? "" :
        distance ? ui("Vul 0,001 tot 100 km in.", "Enter 0.001 to 100 km.") :
          ui("Gebruik min:ss, bijvoorbeeld 5:00.", "Use min:ss, for example 5:00."));
      const type = targetType.value;
      const low = targetValue(type, targetLow);
      const high = targetValue(type, targetHigh);
      const convertible = supportsPace() && ["pace", "speed"].includes(type);
      const [min, max] = convertible && type === "speed" ?
        [reciprocal(limits.pace[1]), reciprocal(limits.pace[0])] : limits[type] ?? [0, 0];
      const valid = value => value >= min && value <= max;
      const error = ui("Gebruik", "Use") + " " + formatBound(min) + " – " + formatBound(max) +
        (isPace(type) ? " (min:ss)" : type === "speed" ? " km/h" : "");
      targetLow.setCustomValidity(!type || valid(low) ? "" : error);
      targetHigh.setCustomValidity(!type ? "" : !valid(high) ? error : low > high ?
        ui("De tweede waarde moet minstens gelijk zijn aan de eerste.", "The second value must be at least the first.") : "");
      equivalent.hidden = !convertible || !valid(low) || !valid(high) || low > high;
      if (!equivalent.hidden) {
        const format = type === "pace" ? n => decimalLabel(n.toFixed(2)) : clockLabel;
        const values = [high, low].map(n => format(reciprocal(n)));
        equivalent.textContent = [...new Set(values)].join(" – ") + (type === "pace" ? " km/h" : " /km");
      }
    }

    function updateDuration() {
      const distance = durationType.value === "distance";
      durationValue.disabled = durationType.value === "lap_button";
      durationValue.inputMode = distance ? "decimal" : "text";
      durationValue.placeholder = distance ? decimalLabel(1.5) : "5:00";
      node.querySelector("[data-duration-label]").textContent = distance ? ui("Afstand", "Distance") + " (km)" : ui("Duur", "Duration") + " (min:ss)";
      durationValue.parentElement.hidden = durationValue.disabled;
      validate();
    }

    function updateTarget() {
      const type = targetType.value;
      if (previous !== type) {
        const swap = supportsPace() && [previous, type].includes("pace") && [previous, type].includes("speed");
        const values = [targetHigh, targetLow].map(input => reciprocal(targetValue(previous, input)));
        [targetLow, targetHigh].forEach((input, i) => {
          input.value = swap && Number.isFinite(values[i]) ?
            formatBound(type === "speed" ? Number(values[i].toFixed(3)) : Math.round(values[i])) : "";
        });
        previous = type;
      }
      const unit = {pace: "min:ss", rowing_pace: "min:ss", speed: "km/h", heart_rate: "bpm",
        power: "W", cadence: sport.value === "cycling" ? "rpm" : "spm", stroke_rate: "spm"}[type];
      const labels = isPace(type) ? [ui("Snelste", "Fastest"), ui("Langzaamste", "Slowest")] :
        ["Minimum", "Maximum"];
      [targetLow, targetHigh].forEach((input, i) => {
        input.disabled = !type;
        input.required = Boolean(type);
        input.parentElement.hidden = !type;
        input.inputMode = isPace(type) ? "text" : type === "speed" ? "decimal" : "numeric";
        input.placeholder = isPace(type) ? "m:ss" : "";
        input.previousElementSibling.textContent = type ? `${labels[i]} (${unit})` : "";
      });
      validate();
    }
    durationType.addEventListener("change", () => {
      durationValue.value = "";
      updateDuration();
    });
    targetType.addEventListener("change", updateTarget);
    node.addEventListener("input", validate);
    updateDuration();
    updateTarget();
    updateStepSport(node);
    container.append(node);
  }

  function addRepeat(item = {
    repetitions: 3, skip_last_recovery: true,
    steps: [{kind: "run", duration: {type: "time", value: 240}}, {kind: "recovery", duration: {type: "time", value: 120}}],
  }) {
    const node = repeatTemplate.content.firstElementChild.cloneNode(true);
    const children = node.querySelector("[data-repeat-steps]");
    node.querySelector("[data-count]").value = item.repetitions;
    node.querySelector("[data-skip]").checked = item.skip_last_recovery;
    item.steps.forEach(step => addStep(children, step));
    node.querySelector("[data-add-child]").addEventListener("click", () => addStep(children));
    steps.append(node);
  }

  function serializeStep(node) {
    const field = name => node.querySelector(`[data-${name}]`);
    const kind = field("step-kind").value;
    const type = field("duration-type").value;
    const targetType = field("target-type").value;
    const intensity = field("step-intensity").value;
    const low = targetValue(targetType, field("target-low"));
    const high = targetValue(targetType, field("target-high"));
    const target = targetType === "speed" && supportsPace()
      ? {type: "pace", low: Math.round(reciprocal(high)), high: Math.round(reciprocal(low))}
      : {type: targetType, low, high};
    return {
      kind,
      duration: {type, value: stepDuration(type, field("duration-value").value)},
      target: targetType ? target : null,
      ...(intensity ? {intensity} : {}),
    };
  }

  for (const item of definition.steps ?? []) {
    if (item.kind === "repeat") addRepeat(item);
    else addStep(steps, item);
  }
  if (!steps.children.length) addStep(steps);
  function updateStepSport(node) {
    const target = node.querySelector("[data-target-type]");
    const types = sports[sport.value].target_types;
    filterOptions(target, supportsPace() ? [...types, "speed"] : types);
    node.querySelector('[data-step-kind] option[value="run"]').textContent = sport.selectedOptions[0].textContent;
    target.dispatchEvent(new Event("change"));
  }
  function updateSport() {
    const capabilities = sports[sport.value];
    filterOptions(environment, capabilities.activity_types);
    environment.disabled = !capabilities.activity_types.length;
    localNotice.hidden = capabilities.structured_garmin_publication;
    steps.querySelectorAll(".builder-step").forEach(updateStepSport);
  }
  updateSport();
  sport.addEventListener("change", updateSport);
  form.querySelector("[data-add-step]").addEventListener("click", () => addStep(steps));
  form.querySelector("[data-add-repeat]").addEventListener("click", () => addRepeat());
  steps.addEventListener("click", event => {
    const button = event.target.closest("button");
    const row = button?.closest(".builder-step, .builder-repeat");
    if (!row) return;
    if (button.hasAttribute("data-remove")) row.remove();
    if (button.hasAttribute("data-up") && row.previousElementSibling) row.previousElementSibling.before(row);
    if (button.hasAttribute("data-down") && row.nextElementSibling) row.before(row.nextElementSibling);
  });
  function serializeWorkout() {
    const workout = Object.fromEntries([...fields].map(field => [field.dataset.field, field.value]));
    if (!workout.scheduled_date) delete workout.scheduled_date;
    if (!workout.activity_type) delete workout.activity_type;
    workout.steps = [...steps.children].map(node => {
      const children = node.querySelector("[data-repeat-steps]");
      if (!children) return serializeStep(node);
      return {
        kind: "repeat",
        repetitions: Number(node.querySelector("[data-count]").value),
        skip_last_recovery: node.querySelector("[data-skip]").checked,
        steps: [...children.children].map(serializeStep),
      };
    });
    return JSON.stringify(workout);
  }

  const initialWorkout = serializeWorkout();
  function warnOnUnload(event) {
    event.preventDefault();
    event.returnValue = true;
  }
  function trackWorkoutEdits() {
    if (serializeWorkout() !== initialWorkout) window.addEventListener("beforeunload", warnOnUnload);
    else window.removeEventListener("beforeunload", warnOnUnload);
  }
  form.addEventListener("input", trackWorkoutEdits);
  form.addEventListener("change", trackWorkoutEdits);
  form.addEventListener("click", (event) => {
    if (event.target.closest('button[type="button"]')) trackWorkoutEdits();
  });
  window.addEventListener("pageshow", trackWorkoutEdits);
  confirmHistoryBack = () => {
    if (serializeWorkout() === initialWorkout) return true;
    if (!window.confirm(ui("Je hebt niet-opgeslagen wijzigingen. Wil je deze pagina verlaten?",
      "You have unsaved changes. Leave this page?"))) return false;
    window.removeEventListener("beforeunload", warnOnUnload);
    // Restore the guard if the browser leaves the editor open after a traversal.
    window.setTimeout(trackWorkoutEdits, 1000);
    return true;
  };
  form.addEventListener("submit", () => {
    form.elements.workout.value = serializeWorkout();
    window.removeEventListener("beforeunload", warnOnUnload);
  });
}

function clockLabel(seconds) {
  const whole = Math.round(seconds);
  const minutes = Math.floor(whole / 60);
  return `${minutes}:${String(whole % 60).padStart(2, "0")}`;
}

function dateTimeFormat(timeZone) {
  return new Intl.DateTimeFormat(dashboardLocale, {
    day: "numeric", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short", timeZone,
  });
}

function showTooltip(canvas, message, x = 0) {
  const tooltip = canvas.nextElementSibling;
  tooltip.hidden = message === null;
  if (message === null) return;
  if (tooltip.textContent !== message) tooltip.textContent = message;
  const width = canvas.clientWidth;
  const tooltipWidth = tooltip.offsetWidth;
  const side = x > width / 2 ? x - tooltipWidth - 8 : x + 8;
  tooltip.style.left = `${Math.max(0, Math.min(side, width - tooltipWidth))}px`;
}

function chartCursor(canvas) {
  const cursor = document.createElement("span");
  cursor.className = "chart-cursor";
  cursor.hidden = true;
  cursor.setAttribute("aria-hidden", "true");
  canvas.parentElement.append(cursor);
  return cursor;
}

function positionCursor(cursor, x, top, bottom, dots) {
  cursor.hidden = false;
  cursor.style.left = `${x}px`;
  cursor.style.top = `${top}px`;
  cursor.style.height = `${bottom - top}px`;
  while (cursor.children.length < dots.length) cursor.append(document.createElement("span"));
  for (const [index, dot] of Array.from(cursor.children).entries()) {
    dot.hidden = index >= dots.length;
    if (dot.hidden) continue;
    const [y, color] = dots[index];
    dot.style.top = `${y - top}px`;
    dot.style.backgroundColor = color;
  }
}

const MONTHS_SHORT = english
  ? ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
  : ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"];
const WEEKDAYS_SHORT = english ? ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"] : ["zo", "ma", "di", "wo", "do", "vr", "za"];
const DAY_MS = 86400000;

function isoWeek(ms) {
  const thursday = new Date(ms);
  thursday.setUTCDate(thursday.getUTCDate() + 3 - ((thursday.getUTCDay() + 6) % 7));
  return Math.floor((thursday - Date.UTC(thursday.getUTCFullYear(), 0, 1)) / (7 * DAY_MS)) + 1;
}

function monthLabel(ms, withYear) {
  const day = new Date(ms);
  return withYear ? `${MONTHS_SHORT[day.getUTCMonth()]} ${day.getUTCFullYear()}` : MONTHS_SHORT[day.getUTCMonth()];
}

function strideFor(count, capacity, options = [1, 2, 3, 4, 6, 8, 12, 13, 26, 52]) {
  return options.find((stride) => Math.ceil(count / stride) <= capacity) ?? options.at(-1);
}

// Calendar ticks for daily or weekly series: { index, main, sub } with UTC day timestamps.
function dateTicks(days, capacity) {
  if (!days.length) return [];
  const gaps = days.slice(1).map((day, index) => (day - days[index]) / DAY_MS).sort((a, b) => a - b);
  const typicalGap = gaps.length > 0 ? gaps[Math.floor(gaps.length / 2)] : 0;
  const weekly = typicalGap >= 6 && typicalGap <= 8;
  if (typicalGap >= 365) {
    const years = days.map((day, index) => ({ index, day, main: String(new Date(day).getUTCFullYear()), sub: "" }));
    const stride = strideFor(years.length, capacity, [1, 2, 5, 10]);
    return years.filter((_, position) => (years.length - 1 - position) % stride === 0);
  }
  const span = (days.at(-1) - days[0]) / DAY_MS;
  let candidates;
  let showSub = "change";
  if (weekly && span <= 370) {
    candidates = days.map((day, index) => ({ index, day, main: `wk ${isoWeek(day)}`, sub: monthLabel(day) }));
  } else if (span <= 14) {
    candidates = days.map((day, index) => {
      const value = new Date(day);
      return { index, day, main: `${WEEKDAYS_SHORT[value.getUTCDay()]} ${value.getUTCDate()}`, sub: monthLabel(day) };
    });
  } else if (span <= 120) {
    showSub = "always";
    candidates = days.flatMap((day, index) => new Date(day).getUTCDay() === 1
      ? [{ index, day, main: `wk ${isoWeek(day)}`, sub: `${new Date(day).getUTCDate()} ${monthLabel(day)}` }]
      : []);
  } else {
    // Long weekly series label the first week of each month, like monthly series.
    candidates = days.flatMap((day, index) => {
      const value = new Date(day);
      const first = weekly ? index === 0 || new Date(days[index - 1]).getUTCMonth() !== value.getUTCMonth() : value.getUTCDate() === 1;
      return first ? [{ index, day, main: monthLabel(day), sub: String(value.getUTCFullYear()) }] : [];
    });
    const stride = strideFor(candidates.length, capacity, [1, 2, 3, 6, 12]);
    return candidates
      .filter((tick) => new Date(tick.day).getUTCMonth() % stride === 0)
      .map((tick, position, kept) => ({
        ...tick,
        sub: position === 0 || new Date(tick.day).getUTCMonth() < stride || kept[position - 1].sub !== tick.sub ? tick.sub : "",
      }));
  }
  const stride = strideFor(candidates.length, capacity);
  const kept = candidates.filter((_, position) => (candidates.length - 1 - position) % stride === 0);
  return kept.map((tick, position) => ({
    ...tick,
    sub: showSub === "always" || position === 0 || kept[position - 1].sub !== tick.sub ? tick.sub : "",
  }));
}

// Draws two-line axis labels, keeping them inside the plot and skipping collisions.
function drawAxisTicks(context, ticks, x, left, right, baseline) {
  context.beginPath();
  context.moveTo(left, baseline);
  context.lineTo(right, baseline);
  context.stroke();
  context.textAlign = "center";
  let previousEnd = -Infinity;
  for (const tick of ticks) {
    const widths = [tick.main, tick.sub || ""].map((value) => context.measureText(value).width);
    const half = Math.max(...widths) / 2;
    const center = Math.min(Math.max(x(tick.index), left + half), right - half);
    if (center - half < previousEnd + 6) continue;
    previousEnd = center + half;
    context.fillText(tick.main, center, baseline + 16);
    if (tick.sub) context.fillText(tick.sub, center, baseline + 29);
  }
}

function elapsedLabel(seconds, step) {
  if (step < 60) return seconds < 60 ? `${Math.round(seconds)} s` : clockLabel(seconds);
  if (seconds < 3600 && seconds % 60 === 0) return `${seconds / 60} min`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  const minutes = Math.round(seconds / 60);
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")} ${ui("u", "h")}`;
}

const chartDialog = document.createElement("dialog");
chartDialog.className = "chart-dialog";
chartDialog.innerHTML = `<button type="button" class="secondary chart-close">${ui("Sluiten", "Close")}</button>`;
let expandedChart = null;
let chartCount = 0;
chartDialog.querySelector(".chart-close").addEventListener("click", () => chartDialog.close());
chartDialog.addEventListener("close", () => {
  if (!expandedChart) return;
  const { node, placeholder, button, reading, readingPlaceholder } = expandedChart;
  expandedChart = null;
  readingPlaceholder?.replaceWith(reading);
  placeholder.replaceWith(node);
  node.classList.remove("chart-expanded");
  button.focus();
});

function addExpandButton(node, heading) {
  if (!heading || typeof chartDialog.showModal !== "function") return;
  chartCount += 1;
  heading.id ||= `chart-title-${chartCount}`;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "secondary chart-expand";
  button.textContent = "⤢";
  const title = heading.textContent.replace(/\s+/g, " ").trim();
  button.setAttribute("aria-label", ui(`${title} vergroten`, `Enlarge ${title}`));
  button.title = button.getAttribute("aria-label");
  button.addEventListener("click", () => {
    if (!chartDialog.isConnected) document.body.append(chartDialog);
    const placeholder = document.createComment("expanded chart");
    const reading = node.closest("[data-linked-health-charts]")?.querySelector(".composition-reading:not([hidden])");
    const readingPlaceholder = reading ? document.createComment("shared chart reading") : null;
    if (readingPlaceholder) {
      reading.before(readingPlaceholder);
      chartDialog.append(reading);
    }
    node.before(placeholder);
    chartDialog.append(node);
    node.classList.add("chart-expanded");
    chartDialog.setAttribute("aria-labelledby", heading.id);
    expandedChart = { node, placeholder, button, reading, readingPlaceholder };
    chartDialog.showModal();
  });
  node.append(button);
}

function openLinkedActivityAnalysis() {
  const analysis = document.querySelector("#chatgpt-analysis details");
  if (analysis && location.hash === "#chatgpt-analysis") analysis.open = true;
}
window.addEventListener("hashchange", openLinkedActivityAnalysis);
openLinkedActivityAnalysis();

for (const chart of document.querySelectorAll("[data-workout-pace]")) {
  const {bars, average} = JSON.parse(chart.dataset.workoutPace);
  const canvas = chart.querySelector("canvas");
  const context = canvas.getContext("2d");
  if (!context) continue;

  const recorded = bars.flatMap(({pace}) => pace === null ? [] : [pace]);
  const fastest = Math.min(...recorded);
  const slowest = Math.max(...recorded);
  const step = [5, 10, 15, 20, 30, 60, 120, 300, 600, 1200, 3600]
    .find((seconds) => (slowest - fastest) / seconds <= 4) ?? 3600;
  const minimum = Math.max(0, Math.floor((fastest - step / 2) / step) * step);
  const maximum = Math.ceil((slowest + step / 2) / step) * step;
  const weights = bars.every(({distance}) => distance > 0) ? bars.map(({distance}) => distance)
    : bars.every(({seconds}) => seconds > 0) ? bars.map(({seconds}) => seconds)
      : bars.map(() => 1);
  const edges = weights.reduce((sum, weight) => {
    sum.push(sum.at(-1) + weight);
    return sum;
  }, [0]);
  const km = new Intl.NumberFormat(dashboardLocale, {maximumFractionDigits: 2});
  const left = 43;
  const top = 10;
  const right = 10;
  let selected = -1;
  const x = (edge) => left + (canvas.clientWidth - left - right) * edge / edges.at(-1);
  const center = (index) => (x(edges[index]) + x(edges[index + 1])) / 2;

  function draw() {
    const height = canvas.clientHeight;
    const width = canvas.clientWidth;
    if (width <= left + right || height <= top + 23) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.scale(scale, scale);
    const bottom = height - 23;
    const y = (pace) => top + (bottom - top) * (pace - minimum) / (maximum - minimum);
    context.font = chartFont();
    context.textAlign = "right";
    context.fillStyle = chartColor("text");
    context.strokeStyle = chartColor("grid");
    for (let pace = minimum; pace <= maximum; pace += step) {
      gridLine(context, clockLabel(pace), left, width - right, y(pace));
    }
    const colors = ["pace-slow", "pace-mid", "pace-fast"].map(chartColor);
    bars.forEach(({pace}, index) => {
      if (pace === null) return;
      const start = x(edges[index]);
      const width = x(edges[index + 1]) - start;
      const shade = fastest === slowest ? 1 : Math.min(2, Math.floor(3 * (slowest - pace) / (slowest - fastest)));
      const barWidth = Math.max(width * .65, width - 2);
      const barTop = y(pace);
      context.fillStyle = colors[shade];
      context.fillRect(start, barTop, barWidth, bottom - barTop);
      if (index === selected) {
        context.strokeStyle = chartColor("text");
        context.strokeRect(start, barTop, barWidth, bottom - barTop);
      }
    });
    if (average !== null) {
      const position = y(average);
      context.beginPath();
      context.strokeStyle = chartColor("text");
      context.lineWidth = 2;
      context.setLineDash([5, 4]);
      context.moveTo(left, position);
      context.lineTo(width - right, position);
      context.stroke();
      context.setLineDash([]);
    }
    context.fillStyle = chartColor("text");
    context.strokeStyle = chartColor("grid");
    drawAxisTicks(context, bars.map(({number}, index) => ({index, main: String(number)})),
      center, left, width - right, bottom);
  }

  function select(index) {
    if (selected !== index) {
      selected = index;
      draw();
    }
    if (index < 0) return showTooltip(canvas, null);
    const {number, pace, label, distance} = bars[index];
    const reading = pace === null ? ui("Geen tempo gemeten", "No recorded pace") : `${clockLabel(pace)} min/km`;
    const lap = `${ui("Ronde", "Lap")} ${number}`;
    showTooltip(canvas, [lap, label, reading, distance > 0 ? `${km.format(distance / 1000)} km` : ""]
      .filter(Boolean).join(" · "), center(index));
  }

  function inspect(event) {
    const cursor = event.clientX - canvas.getBoundingClientRect().left;
    const index = edges.findIndex((edge, index) => index > 0 && x(edge) >= cursor) - 1;
    select(cursor < left ? 0 : index < 0 ? bars.length - 1 : index);
  }

  canvas.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "touch") inspect(event);
  });
  canvas.addEventListener("click", inspect);
  canvas.addEventListener("pointerleave", (event) => {
    if (event.pointerType !== "touch") select(-1);
  });
  canvas.addEventListener("focus", () => select(0));
  canvas.addEventListener("blur", () => select(-1));
  canvas.addEventListener("keydown", (event) => {
    if (event.key === "Escape") select(-1);
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const index = event.key === "Home" ? 0 : event.key === "End" ? bars.length - 1
      : selected + (event.key === "ArrowRight" ? 1 : -1);
    select(Math.min(bars.length - 1, Math.max(0, index)));
  });
  new ResizeObserver(draw).observe(canvas);
  onThemeChange(draw);
}

// Planned workout profiles: hover, tap or use the arrow keys to read a block's step details.
for (const profile of document.querySelectorAll("[data-workout-profile]")) {
  const svg = profile.querySelector("svg");
  const blocks = [...svg.querySelectorAll("rect")];
  let selected = -1;
  function select(index) {
    blocks[selected]?.classList.remove("selected");
    selected = index;
    if (index < 0) return showTooltip(svg, null);
    const block = blocks[index];
    block.classList.add("selected");
    const box = block.getBoundingClientRect();
    showTooltip(svg, block.dataset.label, box.left + box.width / 2 - svg.getBoundingClientRect().left);
  }
  // The nearest block keeps narrow steps reachable with a finger.
  function inspect(event) {
    const index = blocks.findIndex((block) => block.getBoundingClientRect().right >= event.clientX);
    select(index < 0 ? blocks.length - 1 : index);
  }
  svg.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "touch") inspect(event);
  });
  svg.addEventListener("click", inspect);
  svg.addEventListener("pointerleave", (event) => {
    if (event.pointerType !== "touch") select(-1);
  });
  svg.addEventListener("focus", () => select(Math.max(selected, 0)));
  svg.addEventListener("blur", () => select(-1));
  svg.addEventListener("keydown", (event) => {
    if (event.key === "Escape") select(-1);
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const index = event.key === "Home" ? 0 : event.key === "End" ? blocks.length - 1
      : selected + (event.key === "ArrowRight" ? 1 : -1);
    select(Math.min(blocks.length - 1, Math.max(0, index)));
  });
}

for (const timeline of document.querySelectorAll("[data-timeline]")) {
  const { interval, points, laps, start, timezone, intervals, distance, length } = JSON.parse(timeline.dataset.timeline);
  const output = timeline.querySelector("output");
  const tracks = Array.from(timeline.querySelectorAll("canvas"));
  const specs = Object.fromEntries(tracks.map(({dataset}) => [dataset.track, dataset]));
  const isPace = (track) => specs[track].unit.startsWith("/");
  const formatters = Object.fromEntries(tracks.map(({dataset: {track, decimals}}) => [
    track, new Intl.NumberFormat(dashboardLocale, {maximumFractionDigits: Number(decimals)}),
  ]));
  const reading = (track, value) => isPace(track) ? clockLabel(value) : formatters[track].format(value);
  const timestamp = dateTimeFormat(timezone);
  const origin = Date.parse(start);
  const end = points.at(-1)[0] + interval;
  const axisEnd = length ?? end;
  const distanceByOffset = new Map(points.map(([offset], index) => [offset, distance[index]]));
  const coordinate = (offset) => length ? distanceByOffset.get(offset) : offset;
  const km = new Intl.NumberFormat(dashboardLocale, {maximumFractionDigits: 2});
  const elevationOverlay = timeline.querySelector("[data-elevation-overlay]");
  const elevations = points.map((point) => point[4]).filter((value) => value !== null);
  const baseHeight = Math.min(...elevations);
  const elevationRange = Math.max(40, Math.max(...elevations) - baseHeight);
  const metricColors = ["", "track-4", "track-2", "track-5", "elevation", "track-9",
    "track-6", "track-6", "track-6", "track-6"];
  const margin = { left: 50, right: 12, top: 10, bottom: 23 };
  let selected = null;
  let selectedSample = null;
  let revision = 0;
  let frame = 0;
  let move;
  const visible = new Set();
  const plots = new Map(tracks.map((canvas) => [canvas, {cursor: chartCursor(canvas)}]));

  function label(track, value) {
    if (value === null) return ui("niet beschikbaar", "not available");
    return `${reading(track, value)} ${specs[track].unit}`;
  }

  function drawSelection(canvas) {
    const {cursor, x, y, bottom, color} = plots.get(canvas);
    cursor.hidden = selected === null || !x;
    if (cursor.hidden) return;
    const value = selectedSample?.[Number(canvas.dataset.track)];
    const dots = value == null ? [] : [[y(value), color]];
    positionCursor(cursor, x(coordinate(selected)), margin.top, bottom, dots);
  }

  function draw(canvas) {
    if (!visible.has(canvas)) return;
    const plot = plots.get(canvas);
    const track = Number(canvas.dataset.track);
    const bounds = canvas.getBoundingClientRect();
    if (bounds.width <= margin.left + margin.right || bounds.height <= margin.top + margin.bottom) return;
    const scale = window.devicePixelRatio || 1;
    if (plot.width === bounds.width && plot.height === bounds.height &&
        plot.scale === scale && plot.revision === revision) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const pixelsWide = Math.round(bounds.width * scale);
    const pixelsHigh = Math.round(bounds.height * scale);
    if (canvas.width !== pixelsWide) canvas.width = pixelsWide;
    if (canvas.height !== pixelsHigh) canvas.height = pixelsHigh;
    context.setTransform(scale, 0, 0, scale, 0, 0);
    context.clearRect(0, 0, bounds.width, bounds.height);
    context.lineWidth = 1;
    context.lineCap = "butt";
    context.lineJoin = "miter";

    const width = bounds.width - margin.left - margin.right;
    const height = bounds.height - margin.top - margin.bottom;
    const startX = margin.left;
    const bottom = margin.top + height;
    const observed = points.map((point) => point[track]).filter((value) => value !== null);
    const lower = Math.min(...observed);
    const upper = Math.max(...observed);
    const minimumPadding = isPace(track) ? 5 : 2 * 10 ** -Number(specs[track].decimals);
    const padding = Math.max(minimumPadding, (upper - lower) * 0.1);
    const min = track === 4 ? lower - padding : Math.max(0, lower - padding);
    const max = upper + padding;
    const x = (position) => startX + width * position / axisEnd;
    const y = (value) => {
      const fraction = (value - min) / (max - min);
      return margin.top + height * (isPace(track) ? fraction : 1 - fraction);
    };

    function line(x1, y1, x2, y2) {
      context.beginPath();
      context.moveTo(x1, y1);
      context.lineTo(x2, y2);
      context.stroke();
    }

    if (!length) {
      for (const [begin, finish, work] of intervals) {
        context.fillStyle = chartColor(work ? "work" : "rest");
        context.fillRect(x(begin), margin.top, Math.max(0, x(Math.min(end, finish)) - x(begin)), height);
      }
    }
    context.font = chartFont();
    context.fillStyle = chartColor("text");
    context.strokeStyle = chartColor("grid");
    context.textAlign = "right";
    for (const value of [min, (min + max) / 2, max]) {
      gridLine(context, reading(track, value), startX, startX + width, y(value));
    }
    const capacity = Math.max(2, Math.floor(width / 64));
    const steps = length ? [25, 50, 100, 250, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]
      : [15, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600, 5400, 7200, 10800];
    const step = steps.find((value) => axisEnd / value <= capacity) ?? Math.ceil(axisEnd / capacity);
    const ticks = [];
    for (let position = 0; position <= axisEnd; position += step) {
      ticks.push({ index: position, main: length ? `${km.format(position / 1000)} km` : elapsedLabel(position, step), sub: "" });
    }
    drawAxisTicks(context, ticks, x, startX, startX + width, bottom);

    context.strokeStyle = chartColor("marker");
    context.setLineDash([3, 4]);
    for (const lap of length ? [] : laps) {
      if (lap >= 0 && lap <= end) line(x(lap), margin.top, x(lap), bottom);
    }
    context.setLineDash([]);

    function connectedRuns(index, ordinate) {
      const runs = [];
      let previous = null;
      for (const point of points) {
        if (point[index] === null) {
          previous = null;
          continue;
        }
        if (previous === null || point[0] - previous[0] > interval) runs.push([]);
        runs.at(-1).push([x(coordinate(point[0])), ordinate(point[index])]);
        previous = point;
      }
      return runs;
    }

    if (elevationOverlay?.checked && [1, 2, 3, 5].includes(track)) {
      const elevationY = (value) => bottom - height * (0.08 + 0.30 * (value - baseHeight) / elevationRange);
      fillArea(context, connectedRuns(4, elevationY), bottom - height * 0.38, bottom, chartColor("elevation"));
    }
    const color = chartColor(metricColors[track]);
    const runs = connectedRuns(track, y);
    fillArea(context, runs, margin.top, bottom, color);
    context.strokeStyle = color;
    context.fillStyle = color;
    context.lineWidth = 2;
    context.lineJoin = "round";
    for (const run of runs) {
      if (run.length === 1) {
        context.beginPath();
        context.arc(run[0][0], run[0][1], 2.5, 0, Math.PI * 2);
        context.fill();
        continue;
      }
      context.beginPath();
      context.moveTo(...run[0]);
      for (const [px, py] of run.slice(1)) context.lineTo(px, py);
      context.stroke();
    }

    Object.assign(plot, {width: bounds.width, height: bounds.height, scale, revision, x, y, bottom, color});
    drawSelection(canvas);
  }

  function select(canvas, seconds) {
    const position = Math.max(0, Math.min(end, Math.round(seconds)));
    const sample = points.findLast((point) => point[0] <= position);
    const recorded = sample && position < sample[0] + interval;
    const offset = recorded ? sample[0] : position;
    const atDistance = length ? ` · ${km.format(coordinate(offset) / 1000)} km` : "";
    const when = `${timestamp.format(origin + offset * 1000)} · ${clockLabel(offset)} ${ui("verstreken", "elapsed")}${atDistance}`;
    const track = Number(canvas.dataset.track);
    const detail = recorded ? `${specs[track].label}: ${label(track, sample[track])}` : ui("Geen meetpunten", "No readings");
    if (selected !== offset) {
      selected = offset;
      selectedSample = recorded ? sample : null;
      visible.forEach(drawSelection);
      output.textContent = recorded
        ? `${when} · ${tracks.filter((view) => view.getClientRects().length).map((view) => {
          const index = Number(view.dataset.track);
          return `${specs[index].label} ${label(index, sample[index])}`;
        }).join(" · ")}`
        : `${when} · ${detail}`;
    }
    const x = margin.left + (canvas.clientWidth - margin.left - margin.right) * coordinate(offset) / axisEnd;
    for (const view of tracks) {
      if (view !== canvas) showTooltip(view, null);
    }
    showTooltip(canvas, `${when}\n${detail}`, x);
  }

  function clear(canvas) {
    cancelMove();
    showTooltip(canvas, null);
    if (selected === null) return;
    selected = null;
    selectedSample = null;
    output.textContent = "";
    visible.forEach(drawSelection);
  }

  function cancelMove() {
    cancelAnimationFrame(frame);
    frame = 0;
  }

  const visibility = new IntersectionObserver((entries) => {
    for (const {target, isIntersecting} of entries) {
      if (isIntersecting) {
        visible.add(target);
        draw(target);
        drawSelection(target);
      } else {
        visible.delete(target);
      }
    }
  });
  for (const canvas of tracks) {
    function inspect(clientX) {
      const bounds = canvas.getBoundingClientRect();
      const fraction = (clientX - bounds.left - margin.left)
        / (bounds.width - margin.left - margin.right);
      if (length) {
        const target = length * fraction;
        const nearest = distance.reduce((best, value, index) =>
          Math.abs(value - target) < Math.abs(distance[best] - target) ? index : best, 0);
        select(canvas, points[nearest][0]);
      } else {
        select(canvas, end * fraction);
      }
    }
    let touch = null;
    canvas.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "touch") touch = event.pointerId;
    });
    canvas.addEventListener("pointermove", (event) => {
      if (event.pointerType === "touch" && touch !== event.pointerId) return;
      const clientX = event.clientX;
      move = () => inspect(clientX);
      if (!frame) {
        frame = requestAnimationFrame(() => {
          frame = 0;
          move();
        });
      }
    });
    canvas.addEventListener("pointercancel", () => {
      cancelMove();
      touch = null;
    });
    canvas.addEventListener("pointerup", (event) => {
      if (event.pointerType === "touch") {
        cancelMove();
        inspect(event.clientX);
      }
      touch = null;
    });
    canvas.addEventListener("pointerleave", (event) => {
      if (event.pointerType !== "touch") clear(canvas);
    });
    canvas.addEventListener("focus", () => select(canvas, selected ?? points[0][0]));
    canvas.addEventListener("blur", () => clear(canvas));
    canvas.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        clear(canvas);
        return;
      }
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      cancelMove();
      if (event.key === "Home" || event.key === "End") {
        select(canvas, event.key === "Home" ? points[0][0] : points.at(-1)[0]);
      } else {
        const direction = event.key === "ArrowRight" ? 1 : -1;
        const current = points.findIndex(([offset]) => offset === selected);
        const next = points[Math.min(points.length - 1, Math.max(0, current + direction))][0];
        select(canvas, length ? next : (selected === null ? points[0][0] : selected + direction * interval));
      }
    });
  }
  timeline.hidden = false;
  const observer = new ResizeObserver((entries) => entries.forEach(({target}) => draw(target.querySelector("canvas"))));
  for (const canvas of tracks) {
    const card = canvas.closest(".activity-track");
    addExpandButton(card, card.querySelector("h3"));
    observer.observe(card);
    visibility.observe(canvas);
  }
  function redraw() {
    revision += 1;
    visible.forEach(draw);
  }
  elevationOverlay?.addEventListener("change", redraw);
  onThemeChange(redraw);
}

function stackColor(index) {
  return index < 4 ? chartColor(`stack-${index + 1}`) : `hsl(${(index * 137.508) % 360} 62% 51%)`;
}

function weeklyTicks(axis, maximum) {
  if (axis === "percent") return [0, 25, 50, 75, 100];
  if (axis === "days") return [0, 1, 2, 3, 4, 5, 6, 7];
  const target = Math.max(maximum / 4, ["distance", "time", "split"].includes(axis) ? 0.1 : 1);
  const magnitude = 10 ** Math.floor(Math.log10(target));
  const step = [1, 2, 5, 10].find((factor) => factor * magnitude >= target) * magnitude;
  return Array.from({length: Math.max(2, Math.ceil(maximum / step)) + 1}, (_, i) => i * step);
}

const healthCharts = Array.from(document.querySelectorAll("[data-health-chart]"), (chart) =>
  [chart, JSON.parse(chart.dataset.healthChart)]);
const linkedHealthCharts = new Map();
const healthVisibility = new WeakMap();
const visibleHealthCharts = new IntersectionObserver((entries) => {
  for (const {target, isIntersecting} of entries) healthVisibility.get(target)(isIntersecting);
});
for (const [chart, { points }] of healthCharts) {
  const container = chart.closest("[data-linked-health-charts]");
  if (!container) continue;
  if (!linkedHealthCharts.has(container)) {
    const reading = container.querySelector(".composition-reading");
    linkedHealthCharts.set(container, {
      reading, days: new Set(), listeners: [], readers: new Map(), selected: null,
    });
  }
  const group = linkedHealthCharts.get(container);
  points.forEach((value, index) => {
    if (value !== null) group.days.add(index);
  });
}
for (const group of linkedHealthCharts.values()) {
  group.indices = Array.from(group.days).sort((a, b) => a - b);
}

for (const [chart, data] of healthCharts) {
  const {
    points, label, unit, start, end, timestamps, timezone,
    links = [], overlays = [], overlayLabels = [], markers = [], stacks = [], dates = [],
    scatter = false, resolution = "day", counts = [], compositionMetric, weeklyAxis, incomplete = [],
    zoneCoverage = [], ongoing, stackLabels, hrvBand,
  } = data;
  const zoneStates = zoneCoverage.length ? zoneCoverage.map(([included, activities], index) => {
    if (!activities) return incomplete.includes(index) ? "unknown" : "no_runs";
    if (!included) return "missing";
    return incomplete.includes(index) ? "partial" : "complete";
  }) : null;
  const canvas = chart.querySelector("canvas");
  if (!canvas) continue;
  const readings = [points, ...overlays, ...(hrvBand ?? [])].flat().filter(Number.isFinite);
  const weeklyHrv = hrvBand && (overlays[0] ?? points);
  const baselineLabel = ui("Basislijn", "Baseline");
  const insideLabel = ui("Binnen bereik", "In range");
  const outsideLabel = ui("Buiten bereik", "Outside range");
  function hrvState(index) {
    const limits = hrvBand[index];
    if (!limits) return "unknown";
    return weeklyHrv[index] < limits[0] || weeklyHrv[index] > limits[1] ? "outside" : "inside";
  }
  if (hrvBand) {
    const legend = document.createElement("div");
    legend.className = "hrv-legend";
    function item(name, title) {
      const entry = document.createElement("span");
      entry.className = name;
      entry.textContent = title;
      return entry;
    }
    const hasBand = hrvBand.some(Boolean);
    if (overlays.length) legend.append(item("night", ui("Nacht", "Night")));
    if (hasBand) legend.append(item("baseline", baselineLabel));
    if (weeklyHrv.some(Number.isFinite)) {
      const key = document.createElement("div");
      key.className = "hrv-legend";
      if (overlays.length) key.append(ui("7 dagen", "7 days"));
      if (hasBand) key.append(item("inside", insideLabel), item("outside", outsideLabel));
      if (weeklyHrv.some((value, i) => value !== null && !hrvBand[i])) {
        key.append(item("unknown", ui("Zonder basislijn", "No baseline")));
      }
      legend.append(key);
    }
    chart.append(legend);
  }
  const group = linkedHealthCharts.get(chart.closest("[data-linked-health-charts]"));
  const weekReading = chart.querySelector(".week-reading");
  const indices = group?.indices ?? points.flatMap((value, index) =>
    weeklyAxis || zoneStates || value !== null || overlays.some((series) => series[index] !== null) ? [index] : []);
  if (!indices.length && !group) continue;
  const maximum = readings.length ? Math.max(...readings) : 1;
  const ticks = weeklyAxis ? weeklyTicks(weeklyAxis, maximum) : null;
  const low = ticks || stacks.length || !readings.length ? 0 : Math.min(...readings);
  const high = ticks ? ticks.at(-1) : maximum;
  const padding = ticks ? 0 : Math.max(0.1, (high - low) * 0.1);
  const left = 44;
  const rightMargin = 10;
  const steps = Math.max(1, points.length - 1);
  const date = new Intl.DateTimeFormat(dashboardLocale, { dateStyle: "medium", timeZone: "UTC" });
  const timestamp = timestamps ? dateTimeFormat(timezone) : null;
  const startDay = timestamps ? null : Date.parse(`${start}T00:00:00Z`);
  const number = new Intl.NumberFormat(dashboardLocale, { maximumFractionDigits: weeklyAxis ? 1 : 2, useGrouping: false });
  const phases = english ? ["Deep sleep", "Light sleep", "REM sleep", "Awake"]
    : ["Diepe slaap", "Lichte slaap", "REM-slaap", "Wakker"];
  let selected = null;
  let touchSelection = null;
  let visible = false;
  let plot;
  let dirty = true;
  let moveFrame = 0;
  let nextIndex;
  const cursor = chartCursor(canvas);

  function plotX(index, width) {
    return left + (width - left - rightMargin) * index / steps;
  }

  function readingLabel(value) {
    if (weeklyAxis === "days" && value === 1) return ui("1 dag", "1 day");
    if (weeklyAxis === "time" || weeklyAxis === "split") {
      const minutes = Math.round(value * 60);
      return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")} ${ui("uur", "h")}`;
    }
    if (unit.startsWith("min/")) return `${clockLabel(value)} /${unit.slice(4)}`;
    if (unit === "h") {
      const minutes = Math.round(value * 60);
      return `${Math.floor(minutes / 60)} ${ui("u", "h")} ${String(minutes % 60).padStart(2, "0")} min`;
    }
    return unit ? `${number.format(value)} ${unit}` : number.format(value);
  }

  function bucketLabel(index, includeCount = true) {
    const day = dates.length ? Date.parse(dates[index]) : startDay + index * DAY_MS;
    if (weeklyAxis) {
      const current = index === steps ? ui(" · nu", " · current") : "";
      return `Week ${isoWeek(day)} · ${date.formatRange(day, day + 6 * DAY_MS)}${current}`;
    }
    let label = date.format(day);
    if (resolution === "week") label = `${ui("Week", "Week")} ${isoWeek(day)} · ${ui("vanaf", "from")} ${label}`;
    if (resolution === "month") label = monthLabel(day, true);
    if (resolution === "year") label = String(new Date(day).getUTCFullYear());
    if (includeCount && counts.length) label += ` · ${counts[index]} ${counts[index] === 1 ? ui("meting", "reading") : ui("metingen", "readings")}`;
    return label;
  }

  // Zone shares name how many runs and how much running time they are based on.
  function coverageLabel(index) {
    if (!zoneCoverage[index]) return null;
    const [included, activities, coverage] = zoneCoverage[index];
    if (zoneStates[index] === "unknown") return ui("Dekking onbekend", "Unknown coverage");
    if (!activities) return ui("Geen hardloopactiviteiten", "No runs");
    const runs = ui(`${included} van ${activities} activiteiten`, `${included} of ${activities} activities`);
    if (!included) return `${ui("Geen zonegegevens", "No zone data")} · ${runs}`;
    const share = coverage === null ? ui("onbekend", "unknown") : `${number.format(coverage)}%`;
    return `${runs} · ${ui("dekking", "coverage")} ${share}`;
  }

  function tooltipText(index) {
    const when = timestamp ? timestamp.format(Date.parse(timestamps[index])) : bucketLabel(index);
    if (stackLabels) {
      const parts = stackLabels.map((name, i) => {
        const value = stacks[index]?.[i];
        return `${name}: ${value == null ? "—" : readingLabel(value)}`;
      });
      if (incomplete.includes(index)) parts.push(ui("Onvolledig", "Partial"));
      return [when, ...parts].join("\n");
    }
    if (stacks.length) {
      return [when, ...stacks[index].map((value, phase) => `${phases[phase]}: ${readingLabel(value)}`)].filter((line) => line !== null).join("\n");
    }
    const values = [];
    if (points[index] !== null) {
      values.push(`${label}: ${readingLabel(points[index])}`);
    }
    overlays.forEach((series, overlay) => {
      if (series[index] !== null) values.push(`${overlayLabels[overlay]}: ${readingLabel(series[index])}`);
    });
    if (hrvBand?.[index]) {
      const [lower, upper] = hrvBand[index];
      values.push(baselineLabel + ": " + number.format(lower) + "–" + readingLabel(upper));
      if (weeklyHrv[index] !== null) values.push(hrvState(index) === "inside" ? insideLabel : outsideLabel);
    }
    const coverage = coverageLabel(index);
    if (coverage) values.push(coverage);
    if (incomplete.includes(index)) values.push(ui("Onvolledig", "Partial"));
    if (ongoing && index === points.length - 1) values.push(ui("Lopende periode", "Current period"));
    return [when, ...values].join("\n");
  }

  function draw() {
    if (!visible) return;
    const { width, height } = canvas.getBoundingClientRect();
    if (width <= left + rightMargin) return;
    const scale = window.devicePixelRatio || 1;
    if (!dirty && plot?.width === width && plot.height === height && plot.scale === scale) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const pixelsWide = Math.round(width * scale);
    const pixelsHigh = Math.round(height * scale);
    if (canvas.width !== pixelsWide) canvas.width = pixelsWide;
    if (canvas.height !== pixelsHigh) canvas.height = pixelsHigh;
    context.setTransform(scale, 0, 0, scale, 0, 0);
    context.clearRect(0, 0, width, height);
    context.lineWidth = 1;
    context.lineCap = "butt";
    context.lineJoin = "miter";
    const intraday = Boolean(timestamps);
    const bottom = height - (intraday ? 24 : 36);
    const right = width - rightMargin;
    const x = (index) => plotX(index, width);
    const y = (value) => bottom - (bottom - 10) * (value - low + padding) / (high - low + 2 * padding);
    context.font = chartFont();
    context.fillStyle = chartColor("text");
    context.strokeStyle = chartColor("grid");
    context.textAlign = "right";
    const middle = high - low > 0 && (bottom - 10) > 70 ? [(low + high) / 2] : [];
    const range = high - low;
    const rounded = new Intl.NumberFormat(dashboardLocale, {
      maximumFractionDigits: range >= 10 ? 0 : range >= 1 ? 1 : 2, useGrouping: false,
    });
    for (const tick of ticks ?? (readings.length ? new Set([low, ...middle, high]) : [])) {
      const format = !ticks && middle.includes(tick) ? rounded : number;
      gridLine(context, unit.startsWith("min/") ? clockLabel(tick) : format.format(tick), left + 1, right, y(tick));
    }
    const capacity = Math.max(2, Math.floor((right - left) / 56));
    if (intraday) {
      const hours = strideFor(24, capacity, [1, 2, 3, 4, 6, 12]);
      const ticks = [];
      for (let hour = 0; hour <= 24; hour += hours) {
        ticks.push({ index: steps * hour / 24, main: `${String(hour).padStart(2, "0")}:00`, sub: "" });
      }
      drawAxisTicks(context, ticks, x, left, right, bottom);
    } else {
      const days = dates.length
        ? dates.map((value) => Date.parse(value))
        : points.map((_, index) => startDay + index * DAY_MS);
      drawAxisTicks(context, dateTicks(days, capacity), x, left, right, bottom);
    }
    if (!readings.length) {
      context.textAlign = "center";
      context.fillText(ui("Geen metingen in deze periode", "No readings in this period"), (left + right) / 2, bottom / 2);
    }

    context.strokeStyle = chartColor("marker");
    context.setLineDash([3, 4]);
    for (const [index] of markers) {
      context.beginPath();
      context.moveTo(x(index), 9);
      context.lineTo(x(index), bottom);
      context.stroke();
    }
    // Scatter charts show independent observations as points and never bridge trend gaps.
    // Lines bridge days without a reading with a dotted segment; a lone reading shows as a point.
    function plotSeries(values, color, baseline, showPoints, connect = true, area = false) {
      const runs = [];
      let previous = null;
      values.forEach((value, index) => {
        if (value === null) return;
        const linked = connect && previous !== null &&
          (index - previous === 1 || !(timestamps || scatter || weeklyAxis || zoneStates));
        if (!linked) runs.push([]);
        runs.at(-1).push(index);
        previous = index;
      });
      if (area) fillArea(context, runs.map((run) => run.map((index) => [x(index), y(values[index])])), 10, bottom, color);
      context.strokeStyle = color;
      context.fillStyle = color;
      context.lineWidth = scatter && !showPoints ? 3 : area ? 2 : 1.5;
      context.lineJoin = "round";
      context.lineCap = "round";
      for (const run of runs) {
        run.slice(1).forEach((index, position) => {
          const before = run[position];
          context.setLineDash(index - before > 1 ? [2, 4] : baseline ? [5, 3] : []);
          context.beginPath();
          context.moveTo(x(before), y(values[before]));
          context.lineTo(x(index), y(values[index]));
          context.stroke();
        });
        context.setLineDash([]);
        if (weeklyAxis || zoneStates) {
          for (const index of run) {
            context.beginPath();
            context.arc(x(index), y(values[index]), area ? 3.5 : 3, 0, Math.PI * 2);
            if (((weeklyAxis || ongoing) && index === points.length - 1) || (!zoneStates && incomplete.includes(index))) {
              context.fillStyle = chartColor("surface");
              context.fill();
              context.stroke();
              context.fillStyle = color;  // Later points in the series stay filled.
            } else {
              context.fill();
            }
          }
        } else if (showPoints && scatter) {
          // Individual runs stay visible but subdued, so the trend line carries the message.
          context.globalAlpha = 0.55;
          for (const index of run) {
            context.beginPath();
            context.arc(x(index), y(values[index]), 2.5, 0, Math.PI * 2);
            context.fill();
          }
          context.globalAlpha = 1;
        } else if (run.length === 1) {
          context.beginPath();
          context.arc(x(run[0]), y(values[run[0]]), 3, 0, Math.PI * 2);
          context.fill();
        }
      }
    }
    const overlayColors = overlays.map((_, index) => chartColor(index === 0 ? "overlay" : "marker"));
    const color = chartColor("line");
    const drawOverlays = () => overlays.forEach((values, index) =>
      plotSeries(values, overlayColors[index], index !== 0 && !scatter, false));
    if (!scatter && !hrvBand) drawOverlays();
    if (stacks.length) {
      const barWidth = Math.max(2, Math.min(20, (right - left) / points.length * 0.7));
      const colors = Array.from({length: stackLabels?.length ?? 4}, (_, i) => stackColor(i));
      stacks.forEach((stage, index) => {
        if (!stage) return;
        let total = 0;
        stage.forEach((value, phase) => {
          if (value == null) return;
          context.fillStyle = colors[phase];
          context.fillRect(x(index) - barWidth / 2, y(total + value), barWidth, y(total) - y(total + value));
          total += value;
        });
      });
    } else if (hrvBand) {
      // Draw each contiguous range separately, including isolated days.
      context.fillStyle = withAlpha(chartColor("marker"), 0.46);
      for (let first = 0; first < hrvBand.length; first++) {
        if (!hrvBand[first]) continue;
        let last = first;
        while (hrvBand[last + 1]) last++;
        const startX = Math.max(left, x(first - 0.5));
        const endX = Math.min(right, x(last + 0.5));
        context.beginPath();
        context.moveTo(startX, y(hrvBand[first][1]));
        for (let i = first; i <= last; i++) context.lineTo(x(i), y(hrvBand[i][1]));
        context.lineTo(endX, y(hrvBand[last][1]));
        context.lineTo(endX, y(hrvBand[last][0]));
        for (let i = last; i >= first; i--) context.lineTo(x(i), y(hrvBand[i][0]));
        context.lineTo(startX, y(hrvBand[first][0]));
        context.fill();
        first = last;
      }
      if (overlays.length) plotSeries(points, chartColor("track-4"), false, false);
      const radius = Math.max(1.4, Math.min(5, (right - left) / steps * 0.35));
      const colors = {inside: color, outside: chartColor("hrv-outside"), unknown: chartColor("text")};
      weeklyHrv.forEach((value, index) => {
        if (value === null) return;
        const state = hrvState(index);
        context.fillStyle = colors[state];
        context.beginPath();
        if (state === "outside") context.rect(x(index) - radius, y(value) - radius, 2 * radius, 2 * radius);
        else context.arc(x(index), y(value), radius, 0, Math.PI * 2);
        context.fill();
      });
    } else {
      plotSeries(points, color, false, scatter, !scatter, !scatter);
    }
    if (zoneStates) {
      context.strokeStyle = color;
      zoneStates.forEach((state, index) => {
        const cx = x(index);
        if (state === "partial") {
          context.strokeRect(cx - 5, y(points[index]) - 5, 10, 10);
        } else if (state === "missing" || state === "no_runs") {
          // Keep absence markers off the numeric baseline.
          context.beginPath();
          const dy = state === "missing" ? 3 : 0;
          context.moveTo(cx - 3, bottom + 7 - dy);
          context.lineTo(cx + 3, bottom + 7 + dy);
          if (dy) {
            context.moveTo(cx - 3, bottom + 7 + dy);
            context.lineTo(cx + 3, bottom + 7 - dy);
          }
          context.stroke();
        }
      });
    }
    if (scatter) drawOverlays();  // The trend stays visible on top of the observations.
    plot = {width, height, scale, x, y, bottom, overlayColors, color};
    dirty = false;
    drawSelection();
  }

  function drawSelection() {
    if (weekReading && visible) {
      const index = selected ?? steps;
      const value = points[index] === null ? ui("Geen meting", "No reading") : readingLabel(points[index]);
      const values = points[index] === null && zoneCoverage[index] ? [] : [value];
      if (overlays[0]?.[index] != null) values.push(`${overlayLabels[0]} ${readingLabel(overlays[0][index])}`);
      const coverage = coverageLabel(index);
      if (coverage) values.push(coverage);
      if (incomplete.includes(index)) values.push(ui("Onvolledig", "Partial"));
      if (stackLabels) {
        weekReading.textContent = bucketLabel(index) + "\n";
        stackLabels.forEach((name, i) => {
          const value = stacks[index]?.[i];
          const item = document.createElement("span");
          item.className = "sport-share";
          item.style.setProperty("--share-color", stackColor(i));
          item.textContent = `${name} ${value == null ? "—" : readingLabel(value)}`;
          weekReading.append(item);
        });
        if (incomplete.includes(index)) weekReading.append(ui("Onvolledig", "Partial"));
      } else {
        weekReading.textContent = `${bucketLabel(index)}\n${values.join(" · ")}`;
      }
    }
    if (!visible || !plot || selected === null) {
      cursor.hidden = true;
      if (!group && !weekReading) showTooltip(canvas, null);
      return;
    }
    const x = plot.x(selected);
    const dots = stacks.length || hrvBand ? [] : [
      ...overlays.flatMap((series, index) =>
        series[selected] === null ? [] : [[plot.y(series[selected]), plot.overlayColors[index]]]),
      ...(points[selected] === null ? [] : [[plot.y(points[selected]), plot.color]]),
    ];
    positionCursor(cursor, x, 9, plot.bottom, dots);
    if (!group && !weekReading) showTooltip(canvas, tooltipText(selected), x);
  }

  function updateSelection(index) {
    if (selected === index) return;
    selected = index;
    drawSelection();
  }
  if (group) {
    group.listeners.push(updateSelection);
    group.formatDate ??= (index) => bucketLabel(index, false);
    group.readers.set(compositionMetric, (index) =>
      points[index] == null ? ui("Geen meting", "No reading") : readingLabel(points[index]));
  }

  function inspect(index) {
    if (group) {
      group.select(index ?? indices.at(-1));
    } else {
      updateSelection(index);
    }
  }

  // The nearest reading anywhere along the axis; links only open close to their point.
  function hit(event) {
    const bounds = canvas.getBoundingClientRect();
    const offset = event.clientX - bounds.left;
    let index = null;
    let distance = Infinity;
    for (const point of indices) {
      const separation = Math.abs(plotX(point, bounds.width) - offset);
      if (separation < distance) {
        index = point;
        distance = separation;
      }
    }
    const marker = markers.find(([position]) => Math.abs(plotX(position, bounds.width) - offset) < 8);
    return { index, link: marker?.[1] ?? (distance < 13 ? links[index] : undefined) };
  }

  if (links.length || markers.length) canvas.classList.add("clickable-chart");
  // A finger sliding sideways moves the selection; a vertical swipe still scrolls the page.
  let touch = null;
  function cancelMove() {
    cancelAnimationFrame(moveFrame);
    moveFrame = 0;
  }
  canvas.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "touch") touch = { id: event.pointerId, x: event.clientX, moved: false };
  });
  canvas.addEventListener("pointercancel", () => {
    cancelMove();
    touch = null;
  });
  canvas.addEventListener("pointermove", (event) => {
    if (event.pointerType === "touch") {
      if (touch?.id !== event.pointerId) return;
      if (!touch.moved && Math.abs(event.clientX - touch.x) < 4) return;
      touch.moved = true;
    }
    touchSelection = null;
    nextIndex = hit(event).index;
    if (!moveFrame) {
      moveFrame = requestAnimationFrame(() => {
        moveFrame = 0;
        inspect(nextIndex);
      });
    }
  });
  canvas.addEventListener("pointerleave", (event) => {
    cancelMove();
    if (!group && event.pointerType !== "touch") inspect(null);
  });
  canvas.addEventListener("pointerup", (event) => {
    cancelMove();
    const slid = touch?.moved;
    touch = null;
    if (event.button !== 0) return;
    const { index, link } = hit(event);
    if (slid) {
      touchSelection = index;
      inspect(index);
      return;
    }
    if (event.pointerType === "touch" && index !== null && touchSelection !== index) {
      touchSelection = index;
      inspect(index);
      return;
    }
    if (link) window.location.assign(link);
  });
  canvas.addEventListener("focus", () => inspect(selected ?? indices[0] ?? null));
  canvas.addEventListener("blur", () => {
    cancelMove();
    touchSelection = null;
    if (!group) inspect(null);
  });
  canvas.addEventListener("keydown", (event) => {
    cancelMove();
    if (event.key === "Escape") {
      touchSelection = null;
      inspect(null);
    } else if (event.key === "Enter" && selected !== null && links[selected]) {
      window.location.assign(links[selected]);
    } else if (indices.length && ["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      if (event.key === "Home" || event.key === "End") {
        inspect(indices.at(event.key === "Home" ? 0 : -1));
      } else {
        const direction = event.key === "ArrowRight" ? 1 : -1;
        const current = indices.indexOf(selected);
        inspect(indices[Math.max(0, Math.min(indices.length - 1, current + direction))]);
      }
    }
  });

  chart.hidden = false;
  addExpandButton(chart, chart.querySelector("h3"));
  healthVisibility.set(chart, (intersecting) => {
    visible = intersecting;
    if (visible) draw();
    drawSelection();
  });
  visibleHealthCharts.observe(chart);
  new ResizeObserver(draw).observe(chart);
  onThemeChange(() => {
    dirty = true;
    draw();
  });
}

for (const group of linkedHealthCharts.values()) {
  const date = group.reading.querySelector("[data-composition-date]");
  const values = group.reading.querySelectorAll("[data-composition-value]");
  group.select = (index) => {
    if (index == null || group.selected === index) return;
    group.selected = index;
    date.textContent = group.formatDate(index);
    for (const value of values) {
      value.textContent = group.readers.get(value.dataset.compositionValue)?.(index)
        ?? ui("Geen meting", "No reading");
    }
    group.reading.hidden = false;
    group.listeners.forEach((update) => update(index));
  };
  group.select(group.indices.at(-1));
}
