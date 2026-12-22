const SVG_NS = "http://www.w3.org/2000/svg";
const RACE_PREFIX = "alttpr-ladder/";
const tooltip = document.querySelector("#chart-tooltip");
const integerFormatter = new Intl.NumberFormat("en-US");
const decimalFormatter = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});
// Narrowest width at which the season bar charts keep legible labels; narrower hosts scroll.
const MIN_CHART_WIDTH = 260;
// Each nice axis maximum as a multiple of its power of ten, with a tick count that keeps every tick round.
const NICE_SCALES = [
  [1, 5], [1.2, 4], [1.5, 5], [2, 4], [2.5, 5], [3, 3], [4, 4], [5, 5], [6, 6], [8, 4], [10, 5],
];
// Month labels thin out by divisors of 12, so January always keeps its label. Used by racer-charts.js.
const MONTH_LABEL_STEPS = [1, 2, 3, 6, 12];
const MONTH_LABEL_MIN_SPACING = 40;
// Must match BAND_MIN_SCHEDULED in scripts/build_stats.py and the heatmap legend in index.html.
const BAND_MIN_SCHEDULED = 5;
// Must match REAL_FIELD_MIN in scripts/build_stats.py.
const REAL_FIELD_MIN = 4;
// Must match NEWCOMER_WINDOW_DAYS in scripts/build_stats.py.
const NEWCOMER_WINDOW_DAYS = 28;
// Must match SEASON_WEEK_DAYS in scripts/build_stats.py.
const SEASON_WEEK_DAYS = 7;

const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
const chartBuilders = new Map();
const chartWidths = new Map();
const chartResizeObserver = new ResizeObserver((entries) => {
  requestAnimationFrame(() => entries.forEach((entry) => drawChart(entry.target)));
});

function element(tag, className = null, text = null) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== null) {
    node.textContent = text;
  }
  return node;
}

function svgElement(name, attributes = {}, text = null) {
  const node = document.createElementNS(SVG_NS, name);
  Object.entries(attributes).forEach(([key, value]) => node.setAttribute(key, value));
  if (text !== null) {
    node.textContent = text;
  }
  return node;
}

// A dataset that did not load: its status panel says so, with a button that loads the page again.
function showLoadError(status, text) {
  const retry = element("button", "mode-toggle__button load-status__retry", "Try again");
  retry.type = "button";
  retry.addEventListener("click", () => window.location.reload());
  status.classList.add("load-status--error");
  status.replaceChildren(element("span", null, text), retry);
}

function prefersReducedMotion() {
  return reducedMotionQuery.matches;
}

// Mode ids are snake_case; labels read in sentence case, like "All modes".
function formatModeName(mode) {
  const words = mode.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function fullHour(hour) {
  if (hour === 0) return "12 AM";
  if (hour === 12) return "12 PM";
  return hour < 12 ? `${hour} AM` : `${hour - 12} PM`;
}

function niceScale(value) {
  if (!Number.isFinite(value) || value <= 0) return { maximum: 1, tickCount: 5 };
  const magnitude = 10 ** Math.floor(Math.log10(value));
  const normalized = value / magnitude;
  const [step, tickCount] = NICE_SCALES.find(([candidate]) => normalized <= candidate + 1e-9);
  return { maximum: Number((step * magnitude).toPrecision(6)), tickCount };
}

// The bounding width keeps its fraction. clientWidth rounds, and rounding up drew a chart up to half a
// pixel wider than its host, which then showed a scrollbar. Hidden and detached hosts measure 0: a
// detached host's computed padding is empty, which would make its width NaN.
function hostWidth(host) {
  if (!host.isConnected) return 0;
  const style = getComputedStyle(host);
  return host.getBoundingClientRect().width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
}

// Charts draw at their host's pixel width so SVG text keeps its stated size in every panel.
function drawChart(host) {
  const available = hostWidth(host);
  if (available <= 0) return; // Hidden or not in the page yet; the resize observer draws it once it is shown.
  const { build, minWidth } = chartBuilders.get(host);
  const width = Math.max(minWidth, Math.floor(available));
  if (chartWidths.get(host) === width) return;
  chartWidths.set(host, width);
  host.replaceChildren(build(width));
}

function mountChart(host, build, minWidth = MIN_CHART_WIDTH) {
  chartBuilders.set(host, { build, minWidth });
  chartWidths.delete(host);
  chartResizeObserver.observe(host);
  drawChart(host);
}

function formatAverage(value) {
  return value === null ? "--" : decimalFormatter.format(value);
}

// Whole numbers print as integers, anything else with one decimal.
function formatCount(value) {
  return Number.isInteger(value) ? integerFormatter.format(value) : decimalFormatter.format(value);
}

function formatPercent(value) {
  return `${integerFormatter.format(Math.round(value * 100))}%`;
}

function pluralize(count, one, many = `${one}s`) {
  return `${integerFormatter.format(count)} ${count === 1 ? one : many}`;
}

// Sits above the anchor; with no room there it drops below anchorBottom instead of covering it,
// and either way stays inside the viewport.
function positionTooltip(clientX, clientY, anchorBottom = clientY + 8) {
  const margin = 12;
  const width = tooltip.offsetWidth;
  const height = tooltip.offsetHeight;
  const left = Math.min(window.innerWidth - width - margin, Math.max(margin, clientX + 10));
  const above = clientY - height - 12;
  const preferred = above >= margin ? above : anchorBottom + 12;
  const top = Math.max(margin, Math.min(preferred, window.innerHeight - height - margin));
  tooltip.style.left = `${left}px`;
  tooltip.style.top = `${top}px`;
}

function showTooltip(target, text, event = null) {
  tooltip.textContent = text;
  tooltip.hidden = false;
  if (event && "clientX" in event) {
    positionTooltip(event.clientX, event.clientY);
    return;
  }
  const bounds = target.getBoundingClientRect();
  positionTooltip(bounds.left + bounds.width / 2, bounds.top, bounds.bottom);
}

function hideTooltip() {
  tooltip.hidden = true;
  touchTooltipOwner = null;
}

// Escape dismisses the tooltip wherever it came from, so it never has to be moused away.
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    hideTooltip();
  }
});

// Touch: a tap shows what a mouse would see on hover. Only touch and pen pointers take this path,
// so with a mouse every tooltip behaves exactly as before.
// The element whose tooltip a tap opened (for a chart, the chart), or null. A touch outside it, or
// any scroll, closes that tooltip: it is fixed to the screen and would otherwise point at nothing.
let touchTooltipOwner = null;
// After a tap the browser replays it as mouse and focus events. Within this window those events
// belong to the tap, so the hover and focus handlers leave the tooltip to the touch path.
const TAP_ECHO_MS = 1000;
let lastTouchAt = -Infinity;

function isTouchPointer(event) {
  return event.pointerType === "touch" || event.pointerType === "pen";
}

function tapEchoing() {
  return performance.now() - lastTouchAt < TAP_ECHO_MS;
}

// Shows the tooltip above target for a tap; owner is the element a later touch must stay inside.
function showTouchTooltip(target, text, owner = target) {
  showTooltip(target, text);
  touchTooltipOwner = owner;
}

// Capture phase: this runs before any handler that opens a new tooltip for the same touch, so it
// never closes the tooltip that touch is about to open.
function noteTouch(event) {
  if (!isTouchPointer(event)) {
    return;
  }
  lastTouchAt = performance.now();
  if (event.type === "pointerdown" && touchTooltipOwner && !touchTooltipOwner.contains(event.target)) {
    hideTooltip();
  }
}
document.addEventListener("pointerdown", noteTouch, true);
document.addEventListener("pointerup", noteTouch, true);
document.addEventListener("scroll", () => {
  if (touchTooltipOwner) {
    hideTooltip();
  }
}, { capture: true, passive: true });

function bindTooltip(target, text) {
  const resolveText = typeof text === "function" ? text : () => text;
  target.addEventListener("mouseenter", (event) => {
    if (!tapEchoing()) {
      showTooltip(target, resolveText(), event);
    }
  });
  target.addEventListener("mousemove", (event) => {
    if (!tapEchoing()) {
      positionTooltip(event.clientX, event.clientY);
    }
  });
  target.addEventListener("mouseleave", () => {
    if (!tapEchoing()) {
      hideTooltip();
    }
  });
  target.addEventListener("focus", () => {
    if (!tapEchoing()) {
      showTooltip(target, resolveText());
    }
  });
  target.addEventListener("blur", () => {
    if (!tapEchoing()) {
      hideTooltip();
    }
  });
  // A link or button keeps its own action on tap, without a tooltip in the way. A second tap on
  // the same element closes its tooltip.
  target.addEventListener("pointerup", (event) => {
    if (!isTouchPointer(event) || target.closest("a[href], button, summary")) {
      return;
    }
    if (touchTooltipOwner === target && !tooltip.hidden) {
      hideTooltip();
    } else {
      showTouchTooltip(target, resolveText());
    }
  });
}

// Dashboard panels (05 Primetime, 06 Participation) and published-version reload check.
(() => {
  const BAND_LABELS = { prime: "primetime", normal: "normal", quiet: "quiet" };
  const BAND_BY_CODE = [null, "quiet", "normal", "prime"];
  const WEEKDAY_LABELS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  const utcFormatter = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "UTC",
    timeZoneName: "short",
  });
  const easternFormatter = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/New_York",
    timeZoneName: "short",
  });
  const relativeFormatter = new Intl.RelativeTimeFormat("en", { numeric: "always" });

  function compactHour(hour) {
    if (hour === 0) return "12a";
    if (hour === 12) return "12p";
    return hour < 12 ? `${hour}a` : `${hour - 12}p`;
  }

  function hourRange(hour) {
    return `${fullHour(hour)}-${fullHour((hour + 1) % 24)}`;
  }

  // "just now" under a minute, then whole minutes, hours or days, rounded down.
  function timeAgo(isoString) {
    const minutes = Math.floor((Date.now() - Date.parse(isoString)) / 60000);
    if (minutes < 1) return "just now";
    if (minutes < 60) return relativeFormatter.format(-minutes, "minute");
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return relativeFormatter.format(-hours, "hour");
    return relativeFormatter.format(-Math.floor(hours / 24), "day");
  }

  function startRateText(startedCount, scheduledCount) {
    return `${integerFormatter.format(startedCount)} of ${integerFormatter.format(scheduledCount)} scheduled races started (${formatPercent(startedCount / scheduledCount)})`;
  }

  function hydrateWeekdayHourly(cells) {
    return cells.map(([scheduled_count, started_count, average_racers, bandCode], index) => {
      const weekday = Math.floor(index / 24);
      return {
        weekday,
        weekday_label: WEEKDAY_LABELS[weekday],
        hour: index % 24,
        scheduled_count,
        started_count,
        average_racers,
        band: BAND_BY_CODE[bandCode],
      };
    });
  }

  function validateData(data) {
    if (
      !data
      || data.schema_version !== 16
      || !Array.isArray(data.weekday_hourly) || data.weekday_hourly.length !== 168
      || !Array.isArray(data.seasons) || data.seasons.length === 0
      || !Array.isArray(data.periods) || data.periods.length === 0
      || data.periods.some((period) => typeof period.id !== "string" || !Array.isArray(period.weekday_hourly) || period.weekday_hourly.length !== 168)
      || !Array.isArray(data.monthly) || data.monthly.length === 0
      || !data.source
    ) {
      throw new Error("The generated race dataset has an unsupported shape.");
    }
  }

  function renderPrimetimeHeatmap(container, items) {
    const grid = element("div", "primetime-heatmap");
    grid.setAttribute("role", "group");
    grid.setAttribute("aria-label", "Average racers per scheduled race by weekday and Eastern start hour");

    grid.append(element("div", "heatmap-corner", "Eastern"));
    for (let hour = 0; hour < 24; hour += 1) {
      grid.append(element("div", "heatmap-hour", compactHour(hour)));
    }

    for (let weekday = 0; weekday < 7; weekday += 1) {
      const rowItems = items.slice(weekday * 24, (weekday + 1) * 24);
      grid.append(element("div", "heatmap-weekday", rowItems[0]?.weekday_label.slice(0, 3).toUpperCase() ?? "--"));

      rowItems.forEach((item) => {
        const place = `${item.weekday_label}, ${hourRange(item.hour)}`;
        const cell = element("div", `heatmap-cell ${item.band ? `heatmap-cell--${item.band}` : "heatmap-cell--unbanded"}`);
        cell.tabIndex = 0;
        cell.setAttribute("role", "img");
        let label;
        if (item.scheduled_count === 0) {
          cell.textContent = "·";
          label = `${place}: no scheduled races`;
        } else {
          const detail = `${formatAverage(item.average_racers)} racers per scheduled race; ${startRateText(item.started_count, item.scheduled_count)}`;
          cell.textContent = formatAverage(item.average_racers);
          label = item.band
            ? `${place}: ${BAND_LABELS[item.band]}. ${detail}`
            : `${place}: no band, fewer than ${BAND_MIN_SCHEDULED} scheduled races. ${detail}`;
        }
        cell.setAttribute("aria-label", label);
        bindTooltip(cell, label);
        grid.append(cell);
      });
    }

    container.replaceChildren(grid);
  }

  function seasonBarChart(seasons, options, width) {
    const height = 350;
    const margin = { top: 30, right: 14, bottom: 48, left: 50 };
    const plotWidth = width - margin.left - margin.right;
    const plotHeight = height - margin.top - margin.bottom;
    const values = seasons.map((item) => options.value(item));
    const { maximum, tickCount } = options.scale
      ?? niceScale(Math.max(...values.map((value) => value ?? 0)));
    const svg = svgElement("svg", {
      class: "chart-svg",
      width,
      height,
      viewBox: `0 0 ${width} ${height}`,
      role: "img",
      "aria-labelledby": `${options.id}-title ${options.id}-description`,
    });
    svg.append(
      svgElement("title", { id: `${options.id}-title` }, options.title),
      svgElement("desc", { id: `${options.id}-description` }, options.description),
    );

    for (let tick = 0; tick <= tickCount; tick += 1) {
      const value = (maximum * tick) / tickCount;
      const y = margin.top + plotHeight - (value / maximum) * plotHeight;
      svg.append(
        svgElement("line", {
          class: tick === 0 ? "baseline" : "grid-line",
          x1: margin.left,
          x2: width - margin.right,
          y1: y,
          y2: y,
        }),
        svgElement(
          "text",
          { class: "axis-label", x: margin.left - 8, y: y + 4, "text-anchor": "end" },
          options.axisFormatter(value),
        ),
      );
    }

    const bandWidth = plotWidth / seasons.length;
    const barWidth = bandWidth * 0.62;
    seasons.forEach((item, index) => {
      const value = values[index];
      const bandX = margin.left + index * bandWidth;
      const x = bandX + (bandWidth - barWidth) / 2;
      const label = options.tooltip(item);
      const group = svgElement("g", {
        class: "chart-mark",
        tabindex: "0",
        role: "img",
        "aria-label": label,
      });
      if (value === null) {
        // No value: the whole band still answers hover, focus and touch, and a dash marks the gap.
        group.append(
          svgElement("rect", { class: "bar-hit", x: bandX, y: margin.top, width: bandWidth, height: plotHeight }),
          svgElement(
            "text",
            { class: "axis-label", x: x + barWidth / 2, y: margin.top + plotHeight - 6, "text-anchor": "middle" },
            "–",
          ),
          svgElement("rect", {
            class: "focus-ring",
            x: x - 2,
            y: margin.top,
            width: barWidth + 4,
            height: plotHeight,
            rx: 2,
          }),
        );
      } else {
        const barHeight = (value / maximum) * plotHeight;
        const y = margin.top + plotHeight - barHeight;
        group.append(
          svgElement("rect", {
            class: item.is_complete ? "bar bar--series" : "bar bar--muted",
            x,
            y,
            width: barWidth,
            height: Math.max(0, barHeight),
            rx: 1,
          }),
          svgElement("rect", {
            class: "focus-ring",
            x: x - 2,
            y: Math.max(margin.top, y - 2),
            width: barWidth + 4,
            height: Math.max(4, barHeight + 4),
            rx: 2,
          }),
        );
      }
      bindTooltip(group, label);
      svg.append(group);
      svg.append(svgElement(
        "text",
        { class: "axis-label", x: x + barWidth / 2, y: height - 25, "text-anchor": "middle" },
        String(item.season),
      ));
    });

    svg.append(
      svgElement(
        "text",
        { class: "axis-label", x: margin.left + plotWidth / 2, y: height - 5, "text-anchor": "middle" },
        "SEASON",
      ),
    );
    return svg;
  }

  function renderTable(container, headers, rows) {
    const table = element("table");
    const head = element("thead");
    const headRow = element("tr");
    headers.forEach((header) => {
      const cell = element("th", null, header);
      cell.scope = "col";
      headRow.append(cell);
    });
    head.append(headRow);

    const body = element("tbody");
    rows.forEach((row) => {
      const tableRow = element("tr");
      row.forEach((value) => tableRow.append(element("td", null, value)));
      body.append(tableRow);
    });
    table.append(head, body);
    container.replaceChildren(table);
  }

  function ratio(part, whole) {
    return whole ? part / whole : null;
  }

  function activePerWeek(item) {
    return ratio(item.racer_week_total * SEASON_WEEK_DAYS, item.season_day_count);
  }

  function inProgressSuffix(item) {
    return item.is_complete ? "" : " (in progress)";
  }

  function soFar(item) {
    return item.is_complete ? "" : " so far";
  }

  function newcomerText(item) {
    if (item.newcomer_count === 0) return "no newcomers";
    const newcomers = pluralize(item.newcomer_count, "newcomer");
    if (item.newcomer_matured_count === 0) return `${newcomers}, none has had ${NEWCOMER_WINDOW_DAYS} days yet`;
    return `${newcomers}, ${integerFormatter.format(item.newcomer_retained_count)} of the ${integerFormatter.format(item.newcomer_matured_count)} who have had ${NEWCOMER_WINDOW_DAYS} days raced again`;
  }

  function reachText(item) {
    const title = `Season ${item.season}${inProgressSuffix(item)}`;
    const racers = `${integerFormatter.format(item.racer_count)} racers${item.is_complete ? " in the season" : " so far"}`;
    if (item.season_day_count === 0) {
      return `${title}: no whole day${item.is_complete ? "" : " yet"}; ${racers}`;
    }
    const range = item.full_week_count === 0
      ? `no full week${item.is_complete ? "" : " yet"}`
      : `full weeks ${integerFormatter.format(item.weekly_racers_min)} to ${integerFormatter.format(item.weekly_racers_max)} across ${pluralize(item.full_week_count, "full week")}`;
    return `${title}: ${formatAverage(activePerWeek(item))} active racers per week over ${pluralize(item.season_day_count, "day")}${soFar(item)} (${range}); ${racers}`;
  }

  function realFieldText(item) {
    const title = `Season ${item.season}${inProgressSuffix(item)}`;
    if (item.scheduled_count === 0) return `${title}: no scheduled races counted`;
    const share = formatPercent(item.real_field_count / item.scheduled_count);
    const tense = item.is_complete ? "had" : "have had";
    return `${title}: ${share} of scheduled races ${tense} ${REAL_FIELD_MIN}+ racers${soFar(item)} (${integerFormatter.format(item.real_field_count)} of ${integerFormatter.format(item.scheduled_count)})`;
  }

  function returningText(item) {
    const title = `Season ${item.season}${inProgressSuffix(item)}`;
    if (item.previous_racer_count === null) return `${title}: no earlier season; ${newcomerText(item)}`;
    const share = formatPercent(item.returning_count / item.previous_racer_count);
    const verb = item.is_complete ? "returned" : "have returned so far";
    return `${title}: ${share} of season ${item.season - 1}'s racers ${verb} (${integerFormatter.format(item.returning_count)} of ${integerFormatter.format(item.previous_racer_count)}); ${newcomerText(item)}`;
  }

  function entriesPerDayText(item) {
    const title = `Season ${item.season}${inProgressSuffix(item)}`;
    if (item.scheduled_day_count === 0) return `${title}: no scheduled days`;
    return `${title}: ${formatAverage(item.scheduled_day_entrant_total / item.scheduled_day_count)} race entries per scheduled day (${integerFormatter.format(item.scheduled_day_entrant_total)} over ${pluralize(item.scheduled_day_count, "scheduled day")}${soFar(item)})`;
  }

  function firedPerDayText(item) {
    const title = `Season ${item.season}${inProgressSuffix(item)}`;
    if (item.scheduled_day_count === 0) return `${title}: no scheduled days`;
    return `${title}: ${formatAverage(item.fired_race_count / item.scheduled_day_count)} races fired per scheduled day (${integerFormatter.format(item.fired_race_count)} over ${pluralize(item.scheduled_day_count, "scheduled day")}${soFar(item)})`;
  }

  function fieldSizeText(item) {
    const title = `Season ${item.season}${inProgressSuffix(item)}`;
    if (item.fired_race_count === 0) return `${title}: no fired races`;
    return `${title}: ${formatAverage(item.fired_entrant_total / item.fired_race_count)} racers per fired race (${integerFormatter.format(item.fired_entrant_total)} entries over ${pluralize(item.fired_race_count, "fired race")}${soFar(item)})`;
  }

  function startedText(item) {
    const title = `Season ${item.season}${inProgressSuffix(item)}`;
    if (item.scheduled_count === 0) return `${title}: no scheduled races counted`;
    return `${title}: ${startRateText(item.started_count, item.scheduled_count)}`;
  }

  function entriesText(item) {
    return `Season ${item.season}${inProgressSuffix(item)}: ${integerFormatter.format(item.entrant_total)} race entries over ${integerFormatter.format(item.race_count)} races (${formatAverage(ratio(item.entrant_total, item.race_count))} per race)`;
  }

  function renderChartGroup(selector, seasons, specs) {
    const grid = document.querySelector(selector);
    const cards = specs.map((spec) => {
      const card = element("div");
      const heading = element("div", "heatmap-heading");
      heading.append(element("h4", null, spec.heading), element("p", null, spec.subhead));
      const host = element("div", "chart-host");
      host.id = `${spec.id}-chart`;
      card.append(heading, host);
      return { card, host, spec };
    });
    grid.replaceChildren(...cards.map(({ card }) => card));
    cards.forEach(({ host, spec }) => {
      mountChart(host, (width) => seasonBarChart(seasons, spec, width));
    });
  }

  function renderParticipation(data) {
    const seasons = data.seasons;
    const formatInt = (value) => integerFormatter.format(value);
    renderChartGroup("#participation-racers-grid", seasons, [
      {
        id: "participation-reach",
        heading: "Active racers per week",
        subhead: "Average week, partial weeks included",
        title: "Active racers per week by season",
        description: "Vertical bars show the average number of distinct racers per week of each season, with a partial week counted by its days. The season in progress is drawn muted.",
        value: activePerWeek,
        axisFormatter: formatInt,
        tooltip: reachText,
      },
      {
        id: "participation-returning",
        heading: "Returning racers",
        subhead: "Share of last season's racers",
        title: "Share of the previous season's racers who returned by season",
        description: "Vertical bars show the share of the previous season's racers who raced again in each season. The season in progress is drawn muted.",
        value: (item) => (item.previous_racer_count ? item.returning_count / item.previous_racer_count : null),
        scale: { maximum: 1, tickCount: 5 },
        axisFormatter: formatPercent,
        tooltip: returningText,
      },
      {
        id: "participation-entries-day",
        heading: "Race entries per day",
        subhead: "Per scheduled day",
        title: "Race entries per scheduled day by season",
        description: "Vertical bars show the average race entries per scheduled day of each season. The season in progress is drawn muted.",
        value: (item) => ratio(item.scheduled_day_entrant_total, item.scheduled_day_count),
        axisFormatter: formatCount,
        tooltip: entriesPerDayText,
      },
      {
        id: "participation-entries",
        heading: "Race entries",
        subhead: "Total per season",
        title: "Race entries by season",
        description: "Vertical bars show the race entries of each season's finished races. The season in progress is drawn muted.",
        value: (item) => item.entrant_total,
        axisFormatter: formatInt,
        tooltip: entriesText,
      },
    ]);
    renderChartGroup("#participation-races-grid", seasons, [
      {
        id: "participation-fired",
        heading: "Races fired per day",
        subhead: "Per scheduled day",
        title: "Races fired per scheduled day by season",
        description: "Vertical bars show the average races fired per scheduled day of each season. The season in progress is drawn muted.",
        value: (item) => ratio(item.fired_race_count, item.scheduled_day_count),
        axisFormatter: formatCount,
        tooltip: firedPerDayText,
      },
      {
        id: "participation-started",
        heading: "Races that started",
        subhead: "Share of scheduled races",
        title: "Share of scheduled races that started by season",
        description: "Vertical bars show the share of each season's scheduled races that started. The season in progress is drawn muted.",
        value: (item) => ratio(item.started_count, item.scheduled_count),
        scale: { maximum: 1, tickCount: 5 },
        axisFormatter: formatPercent,
        tooltip: startedText,
      },
      {
        id: "participation-field-size",
        heading: "Racers per fired race",
        subhead: "Average field size",
        title: "Racers per fired race by season",
        description: "Vertical bars show the average racers in each fired race of each season. The season in progress is drawn muted.",
        value: (item) => ratio(item.fired_entrant_total, item.fired_race_count),
        axisFormatter: formatCount,
        tooltip: fieldSizeText,
      },
      {
        id: "participation-fields",
        heading: `Races with ${REAL_FIELD_MIN}+ racers`,
        subhead: "Share of scheduled races",
        title: `Share of scheduled races with ${REAL_FIELD_MIN}+ racers by season`,
        description: `Vertical bars show the share of each season's scheduled races that started with ${REAL_FIELD_MIN} or more racers. The season in progress is drawn muted.`,
        value: (item) => ratio(item.real_field_count, item.scheduled_count),
        scale: { maximum: 1, tickCount: 5 },
        axisFormatter: formatPercent,
        tooltip: realFieldText,
      },
    ]);

    const percentOf = (part, whole) => (whole ? `${formatPercent(part / whole)} (${formatInt(part)} of ${formatInt(whole)})` : "--");
    renderTable(
      document.querySelector("#participation-racer-table"),
      ["Season", "Racers", "Active per week", "Weekly range", "Full weeks", "Returning", "Newcomers", "Raced again", "Race entries", "Entries/day"],
      seasons.map((item) => [
        `${item.season}${inProgressSuffix(item)}`,
        formatInt(item.racer_count),
        formatAverage(activePerWeek(item)),
        item.full_week_count === 0 ? "--" : `${formatInt(item.weekly_racers_min)} to ${formatInt(item.weekly_racers_max)}`,
        formatInt(item.full_week_count),
        percentOf(item.returning_count, item.previous_racer_count),
        formatInt(item.newcomer_count),
        item.newcomer_matured_count === 0 ? "--" : `${formatInt(item.newcomer_retained_count)} of ${formatInt(item.newcomer_matured_count)}`,
        formatInt(item.entrant_total),
        formatAverage(ratio(item.scheduled_day_entrant_total, item.scheduled_day_count)),
      ]),
    );
    renderTable(
      document.querySelector("#participation-race-table"),
      ["Season", "Scheduled", "Started", "Start rate", "Races", "Scheduled days", "Fired races", "Fired/day", "Racers per fired race", `${REAL_FIELD_MIN}+ racer races`],
      seasons.map((item) => [
        `${item.season}${inProgressSuffix(item)}`,
        formatInt(item.scheduled_count),
        formatInt(item.started_count),
        item.scheduled_count ? formatPercent(item.started_count / item.scheduled_count) : "--",
        formatInt(item.race_count),
        formatInt(item.scheduled_day_count),
        formatInt(item.fired_race_count),
        formatAverage(ratio(item.fired_race_count, item.scheduled_day_count)),
        formatAverage(ratio(item.fired_entrant_total, item.fired_race_count)),
        percentOf(item.real_field_count, item.scheduled_count),
      ]),
    );
    renderTable(
      document.querySelector("#participation-month-table"),
      ["Month", "Coverage", "Avg entries", "Median", "95% range", "Races", "Race entries", "Scheduled days", "Entries/day", "Fired/day"],
      data.monthly.map((month) => [
        month.label,
        month.is_complete ? "Complete" : "Partial",
        formatAverage(month.average_racers),
        formatAverage(month.median_racers),
        month.ci95_low === null ? "--" : `${formatAverage(month.ci95_low)} to ${formatAverage(month.ci95_high)}`,
        formatInt(month.race_count),
        formatInt(month.entrant_total),
        formatInt(month.scheduled_day_count),
        formatAverage(month.entries_per_day),
        formatAverage(month.fired_per_day),
      ]),
    );
  }

  function allDataSelection(data) {
    return { id: "all", label: "All data", weekday_hourly: data.weekday_hourly };
  }

  function renderCountedThrough(isoString) {
    const node = document.querySelector("#schedule-counted-through");
    node.hidden = isoString === null;
    if (isoString === null) return;
    node.textContent = `Scheduled races counted through ${easternFormatter.format(new Date(isoString))}`;
  }

  function renderSelection(selection) {
    document.querySelector("#active-period-label").textContent = selection.label;
    renderPrimetimeHeatmap(document.querySelector("#primetime-heatmap"), selection.weekday_hourly);
  }

  function renderPeriodControls(data) {
    const container = document.querySelector("#period-toggle");
    const selections = [allDataSelection(data), ...data.periods];
    const buttons = selections.map((selection) => {
      const button = element(
        "button",
        "period-toggle__button",
        `${selection.label}${selection.id !== "all" && !selection.is_complete ? " · partial" : ""}`,
      );
      button.type = "button";
      button.dataset.periodId = selection.id;
      button.setAttribute("aria-pressed", String(selection.id === "all"));
      button.addEventListener("click", () => {
        buttons.forEach((item) => item.setAttribute("aria-pressed", String(item === button)));
        renderSelection(selection);
      });
      return button;
    });
    container.replaceChildren(...buttons);
  }

  function renderSnapshotAge(isoString) {
    const node = document.querySelector("#generated-at");
    node.dateTime = isoString;
    bindTooltip(node, utcFormatter.format(new Date(isoString)));
    const update = () => {
      node.textContent = timeAgo(isoString);
    };
    update();
    // Data commits don't reload an open page, so the age keeps counting.
    setInterval(update, 60000);
  }

  function renderDashboard(data) {
    renderSnapshotAge(data.generated_at);
    renderPeriodControls(data);
    renderCountedThrough(data.source.schedule_counted_through);
    renderSelection(allDataSelection(data));
    renderParticipation(data);
  }

  async function load() {
    const status = document.querySelector("#load-status");
    const dashboard = document.querySelector("#dashboard");
    try {
      const response = await fetch("data/race-stats.json", { cache: "no-cache" });
      if (!response.ok) {
        throw new Error(`Race data request failed with HTTP ${response.status}.`);
      }
      const data = await response.json();
      validateData(data);
      data.weekday_hourly = hydrateWeekdayHourly(data.weekday_hourly);
      data.periods.forEach((period) => {
        period.weekday_hourly = hydrateWeekdayHourly(period.weekday_hourly);
      });
      renderDashboard(data);
      status.hidden = true;
      dashboard.hidden = false;
    } catch (error) {
      console.error(error);
      showLoadError(status, "The ladder data could not be loaded. Give it a moment, then try again.");
    }
  }

  // Reload check against published version.json when a deploy ships while the tab stays open.
  const VERSION_ENDPOINT = "version.json";
  const VERSION_POLL_MS = 30 * 60 * 1000;
  const MIN_CHECK_GAP_MS = 5 * 60 * 1000;
  const RELOAD_FLAG = "racetimevibes:reloaded-for";
  const versionMeta = document.querySelector('meta[name="app-version"]');
  const loadedVersion = versionMeta ? versionMeta.content.trim() : "";
  let lastCheckAt = -Infinity;
  let pendingVersion = "";

  function alreadyReloadedFor(version) {
    try {
      return window.sessionStorage.getItem(RELOAD_FLAG) === version;
    } catch {
      return false;
    }
  }

  function reloadFor(version) {
    try {
      window.sessionStorage.setItem(RELOAD_FLAG, version);
    } catch (error) {
      console.warn("Version reload guard unavailable.", error);
    }
    window.location.reload();
  }

  async function checkForUpdate({ deferWhileVisible = false } = {}) {
    if (!loadedVersion) return;
    const now = performance.now();
    if (now - lastCheckAt < MIN_CHECK_GAP_MS) return;
    lastCheckAt = now;
    try {
      const response = await fetch(VERSION_ENDPOINT, { cache: "no-store" });
      if (!response.ok) throw new Error(`Version request failed with HTTP ${response.status}.`);
      const payload = await response.json();
      const latest = typeof payload.version === "string" ? payload.version.trim() : "";
      if (!latest || latest === loadedVersion || alreadyReloadedFor(latest)) return;
      if (deferWhileVisible && !document.hidden) {
        pendingVersion = latest;
        return;
      }
      reloadFor(latest);
    } catch (error) {
      console.warn(error);
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (pendingVersion && document.hidden) {
      reloadFor(pendingVersion);
      return;
    }
    if (!document.hidden) checkForUpdate();
  });
  window.setInterval(() => checkForUpdate({ deferWhileVisible: true }), VERSION_POLL_MS);
  checkForUpdate();
  load();
})();
