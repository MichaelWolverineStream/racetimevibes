const PoolRoom = (() => {
  // Must match HALL_ROWS in feed.js: the featured racer's Hall of Fame honour is a spot in a card's top 5.
  const CARD_ROWS = 5;
  // A run shorter than this is never marked as still going.
  const MIN_LIVE_STREAK = 2;
  const STREAK_KINDS = [
    { kind: "daily", label: "Days in a row", unit: ["day", "days"] },
    { kind: "win", label: "Wins in a row", unit: ["win", "wins"] },
    { kind: "podium", label: "Podiums in a row", unit: ["podium", "podiums"] },
    { kind: "finish", label: "Finishes in a row", unit: ["finish", "finishes"] },
  ];
  const PODIUM_FINAL = { 1: "Champion", 2: "Runner-up", 3: "Third" };
  const PODIUM_SO_FAR = { 1: "1st so far", 2: "2nd so far", 3: "3rd so far" };

  // `season` is a season number, or null for all time.
  const state = { season: null };
  const parts = { you: [] };

  function modeDot(modeIndex) {
    const modeName = participants.modes[modeIndex];
    const dot = UI.modeDot(modeName);
    dot.tabIndex = 0;
    dot.setAttribute("aria-label", modeLabel(modeName));
    bindTooltip(dot, modeLabel(modeName));
    return dot;
  }

  // Sits in a streak row's mode-dot column, which a streak row leaves empty.
  function livePip() {
    const pip = element("span", "pool-live");
    pip.tabIndex = 0;
    pip.setAttribute("role", "img");
    pip.setAttribute("aria-label", "Still going");
    bindTooltip(pip, "Still going");
    return pip;
  }

  // One list row: rank, racer, optional muted suffix, value, then a mode dot, a live pip or nothing.
  function listRow(rank, playerIndex, { suffix = null, value, tip = null, modeIndex = null, live = false, others = [] }) {
    const row = UI.markRacers(element("li", "pool-row"), [playerIndex, ...others]);
    row.appendChild(element("span", "pool-row__rank", String(rank)));
    const who = UI.racerCell(playerIndex, 22);
    if (suffix) {
      who.append(" ", suffix);
    }
    row.appendChild(who);
    const valueNode = element("span", "pool-row__value");
    valueNode.append(value);
    if (tip) {
      valueNode.tabIndex = 0;
      bindTooltip(valueNode, tip);
    }
    row.appendChild(valueNode);
    if (modeIndex !== null) {
      row.appendChild(modeDot(modeIndex));
    } else if (live) {
      row.appendChild(livePip());
    } else {
      row.appendChild(element("span", "ui-mode-dot ui-mode-dot--none"));
    }
    return row;
  }

  function rankedList(rows) {
    const list = element("ol", "pool-list");
    list.append(...(rows.length ? rows : [element("li", "pool-row pool-row--empty", "None yet")]));
    return list;
  }

  function card(title, className = "") {
    const node = element("section", `pool-card ${className}`.trim());
    node.appendChild(element("h4", "pool-card__label", title));
    return node;
  }

  function sectionHeading(text) {
    const heading = element("div", "heatmap-heading pool-heading");
    heading.appendChild(element("h3", null, text));
    return heading;
  }

  // Champions

  // Season dates are Eastern dates already, so they format in UTC; an upcoming slot is a moment, so it formats in Eastern Time.
  const seasonDateFormatter = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  const slotDateFormatter = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "America/New_York" });

  function seasonDay(isoDate) {
    return new Date(`${isoDate}T00:00:00Z`);
  }

  // Every season with a race, oldest first, then the next season once it has a name but no race yet.
  function timelineSeasons() {
    const seasons = participants.seasons.map((season) => ({ ...season, upcoming: false }));
    const next = seasons.at(-1).n + 1;
    return seasonName(next) ? [...seasons, { n: next, upcoming: true }] : seasons;
  }

  function seasonDates(season) {
    if (season.upcoming) {
      const slot = participants.upcoming.find((row) => row[3] === season.n);
      return slot ? `Starts ${slotDateFormatter.format(new Date(slot[0] * 1000))}` : "Not started";
    }
    if (!season.ended) {
      return `Since ${seasonDateFormatter.format(seasonDay(season.first))}`;
    }
    return seasonDateFormatter.formatRange(seasonDay(season.first), seasonDay(season.last));
  }

  function showSeasonOnLeaderboard(season) {
    selectLeaderboardSeason(season);
    const title = document.getElementById("leaderboard-title");
    title.scrollIntoView({ block: "start" });
    title.focus({ preventScroll: true });
  }

  // A season with a race opens its leaderboard; an upcoming one has none yet, so its title is plain text.
  function seasonTitleNode(season) {
    const name = seasonName(season.n);
    const text = seasonTitle(season.n);
    if (season.upcoming) {
      return [element("span", "pool-season__title", text)];
    }
    const button = element("button", "pool-season__title", text);
    button.type = "button";
    button.addEventListener("click", () => showSeasonOnLeaderboard(season.n));
    if (name?.kind !== "retro") {
      return [button];
    }
    // The short name is the visible label; the full name describes it, for the tooltip and for screen readers.
    const full = element("span", "visually-hidden", `${name.full}, named in retrospect`);
    full.id = `pool-season-${season.n}-full`;
    button.setAttribute("aria-describedby", full.id);
    bindTooltip(button, full.textContent);
    return [button, full];
  }

  // The overall top 3: final once the season has ended, standings so far while it runs.
  function podiumBlock(season) {
    const places = seasonPodium(season.n);
    if (!places.length) {
      return [];
    }
    const roles = season.ended ? PODIUM_FINAL : PODIUM_SO_FAR;
    const block = element("div", "pool-podium");
    block.appendChild(element("span", "pool-season__role", season.ended ? "Podium" : "Leading"));
    const list = element("ol", "pool-podium__list");
    list.append(...places.map(([rank, playerIndex]) => {
      const row = UI.markRacers(element("li", `pool-podium__row pool-podium__row--${rank}`), [playerIndex]);
      const pip = element("span", "pool-podium__pip", String(rank));
      pip.setAttribute("aria-hidden", "true");
      bindTooltip(pip, roles[rank]);
      row.append(pip, element("span", "visually-hidden", `${roles[rank]}: `), UI.racerCell(playerIndex, rank === 1 ? 22 : 18));
      return row;
    }));
    block.appendChild(list);
    return [block];
  }

  function namedBy(season) {
    const namers = seasonNamers(season.n);
    if (!namers.length) {
      return [];
    }
    const line = element("div", "pool-season__people");
    line.appendChild(element("span", "pool-season__role", "Named by"));
    line.append(...namers.map((playerIndex) => UI.markRacers(UI.racerCell(playerIndex, 18), [playerIndex])));
    return [line];
  }

  function seasonCard(season) {
    const kind = seasonName(season.n)?.kind ?? "unnamed";
    const node = element("li", `pool-season pool-season--${kind}`);
    if (season.upcoming) {
      node.classList.add("pool-season--upcoming");
    }
    const head = element("div", "pool-season__head");
    head.appendChild(element("span", "pool-season__number", `Season ${season.n}`));
    if (season.upcoming || !season.ended) {
      head.appendChild(element("span", "pool-season__status", season.upcoming ? "Upcoming" : "Current"));
    }
    node.append(head, ...seasonTitleNode(season), element("span", "pool-season__dates", seasonDates(season)));
    if (!season.upcoming) {
      node.append(...podiumBlock(season));
    }
    node.append(...namedBy(season));
    if (!season.upcoming) {
      const host = element("span", "pool-season__you");
      parts.you.push({ host, season });
      fillYou(host, season);
      node.appendChild(host);
    }
    return node;
  }

  // "You · #14" in a season card; "so far" while it runs. Empty without a viewer, a rating that season, or when the
  // viewer is on the podium, whose row is marked already. Filled in place, so the timeline is never rebuilt.
  function fillYou(host, season) {
    const me = meIndex();
    const rank = me === null ? undefined : ratingRank(me, ALL_MODES, season.n);
    if (rank === undefined || rank <= 3) {
      host.replaceChildren();
      return;
    }
    const rating = ratingFor(participants.players[me], ALL_MODES, season.n);
    const note = rating && rating.finishes < participants.rating.provisional_finishes ? " · provisional" : "";
    host.replaceChildren(element("span", "pool-season__you-name", "You"), ` · #${rank}${season.ended ? "" : " so far"}${note}`);
  }

  function syncYou() {
    parts.you.forEach(({ host, season }) => fillYou(host, season));
  }

  function seasonTimeline() {
    const list = element("ol", "pool-seasons");
    list.append(...timelineSeasons().map(seasonCard));
    return list;
  }

  // Awards

  function photoCard(boards) {
    const rows = boards.photo.slice(0, CARD_ROWS).map(([raceIndex, winner, runnerUp, margin], index) => (
      listRow(index + 1, winner, {
        suffix: UI.raceLink(raceIndex, `over ${participants.players[runnerUp].name}`, "pool-muted-link"),
        value: `${margin.toFixed(2)}s`,
        modeIndex: participants.races[raceIndex].m,
        others: [runnerUp],
      })
    ));
    const node = card("Photo finishes");
    node.appendChild(rankedList(rows));
    return node;
  }

  function blowoutCard(boards) {
    const rows = boards.blowouts.slice(0, CARD_ROWS).map(([raceIndex, winner, runnerUp, margin], index) => (
      listRow(index + 1, winner, {
        suffix: UI.raceLink(raceIndex, `over ${participants.players[runnerUp].name}`, "pool-muted-link"),
        value: formatDuration(margin),
        modeIndex: participants.races[raceIndex].m,
        others: [runnerUp],
      })
    ));
    const node = card(`Biggest wins · ${participants.blowout_min_field}+ racers`);
    node.appendChild(rankedList(rows));
    return node;
  }

  function bigFieldCard(boards) {
    const rows = boards.big_field.slice(0, CARD_ROWS).map(([raceIndex, winner, size], index) => (
      listRow(index + 1, winner, {
        suffix: UI.raceLink(raceIndex, formatRaceDate(participants.races[raceIndex].d), "pool-muted-link"),
        value: pluralize(size, "racer"),
        modeIndex: participants.races[raceIndex].m,
      })
    ));
    const node = card("Biggest field won");
    node.appendChild(rankedList(rows));
    return node;
  }

  function mostRacesCard(boards) {
    const rows = boards.most_races.slice(0, CARD_ROWS).map(([player, count], index) => (
      listRow(index + 1, player, { value: pluralize(count, "race") })
    ));
    const node = card("Most races");
    node.appendChild(rankedList(rows));
    return node;
  }

  function rivalsCard(boards) {
    const rows = boards.rivals.slice(0, CARD_ROWS).map(([first, second, count], index) => {
      const partner = participants.players[second];
      const link = element("a", "pool-muted-link", `& ${partner.name}`);
      link.href = playerHash(partner.id, ALL_MODES);
      return listRow(index + 1, first, { suffix: link, value: pluralize(count, "race"), others: [second] });
    });
    const node = card("Most-met rivals");
    node.appendChild(rankedList(rows));
    return node;
  }

  function streakBounds(kind, start, end) {
    return kind === "daily"
      ? [start, end]
      : [participants.races[start].d, participants.races[end].d];
  }

  // A daily streak is active through yesterday in Eastern Time; any other kind while its last race is recent.
  function isStreakActive(kind, end) {
    const endDate = kind === "daily" ? end : participants.races[end].d;
    const earliest = kind === "daily" ? shiftIsoDate(todayInZone(), -1) : daysAgoCutoff(RECENT_DAYS);
    return endDate >= earliest;
  }

  // A board row is still going when it ends where the racer's current run ends, and that run is active.
  function isLive(kind, playerIndex, length, end) {
    const current = participants.players[playerIndex].streaks[kind].current;
    return length >= MIN_LIVE_STREAK && current?.[2] === end && isStreakActive(kind, end);
  }

  function streakList({ kind, label, unit }, boards, markLive) {
    const rows = boards.streaks[kind].best.slice(0, CARD_ROWS).map(([player, length, start, end], index) => {
      const [from, to] = streakBounds(kind, start, end);
      const span = from === to ? formatRaceDate(from) : `${formatRaceDate(from)} – ${formatRaceDate(to)}`;
      return listRow(index + 1, player, {
        value: pluralize(length, unit[0], unit[1]),
        tip: span,
        live: markLive && isLive(kind, player, length, end),
      });
    });
    const group = element("div", "pool-streak");
    group.appendChild(element("h5", "pool-card__sublabel", label));
    group.appendChild(rankedList(rows));
    return group;
  }

  function streaksCard(boards, markLive) {
    const node = card("Streaks", "pool-card--wide pool-card--tall");
    const lists = element("div", "pool-streaks");
    lists.append(...STREAK_KINDS.map((spec) => streakList(spec, boards, markLive)));
    node.appendChild(lists);
    return node;
  }

  // Only a board that reaches today can hold a run that is still going: all time, or a season still running.
  function boardsReachToday(season) {
    return season === null || participants.seasons.some((item) => item.n === season && !item.ended);
  }

  function renderAwards() {
    const season = state.season;
    const boards = season === null ? participants.records : participants.records.seasons[season];
    const markLive = boardsReachToday(season);
    parts.cards.replaceChildren(
      photoCard(boards),
      blowoutCard(boards),
      bigFieldCard(boards),
      mostRacesCard(boards),
      streaksCard(boards, markLive),
      rivalsCard(boards),
    );
  }

  // Every season with a race, newest first, then all time.
  function seasonPicker() {
    const picker = element("div", "pool-picker");
    const label = element("label", "control-label", "Season");
    label.htmlFor = "pool-room-season";
    const select = element("select");
    select.id = "pool-room-season";
    UI.bindSeasonSelect(select, state.season, (season) => {
      state.season = season;
      renderAwards();
    });
    picker.append(label, select);
    return picker;
  }

  function init() {
    const section = document.querySelector("#pool-room");
    const body = document.querySelector("#pool-room-body");
    if (!section || !body) {
      return;
    }
    // With no schedule there are no seasons: no champions, and the awards are all time.
    const hasSeasons = participants.seasons.length > 0;
    state.season = currentSeason();
    parts.cards = element("div", "pool-grid");
    const awardsHeading = sectionHeading("Awards");
    if (hasSeasons) {
      awardsHeading.appendChild(seasonPicker());
    }
    body.replaceChildren(
      ...(hasSeasons ? [sectionHeading("Champions"), seasonTimeline()] : []),
      awardsHeading,
      parts.cards,
    );
    section.hidden = false;
    renderAwards();
    document.addEventListener(ME_EVENT, syncYou);
  }

  return { init };
})();

const Records = (() => {
  const CHART_ID = "records-progress";
  // The height must match .records-chart-host in pool-room.css.
  const CHART_LAYOUT = {
    height: 220,
    margin: { top: 14, right: 14, bottom: 24, left: 40 },
    axisTitles: false,
    maxTimeIntervals: 4,
  };
  // Narrow enough that two columns never scroll sideways, down to the 620px breakpoint.
  const CHART_MIN_WIDTH = 220;
  // Room below the current record, as a share of the preset's total improvement, so the latest run never sits on the axis.
  const AXIS_FLOOR_ROOM = 0.1;
  // Room either side of a preset's dates, as a share of the days it was raced.
  const AXIS_DATE_ROOM = 0.03;

  const state = {
    mode: null,
    presetSort: { key: "races", direction: "desc" },
  };
  const parts = {};
  // Each mode's progression panels, built the first time the mode is picked and reused after that.
  const progressPanels = new Map();
  let stepsByPreset = null;
  let spansByPreset = null;

  function mostRacedMode() {
    const counts = new Map();
    participants.races.forEach((race) => counts.set(race.m, (counts.get(race.m) ?? 0) + 1));
    return participants.modes.reduce((best, mode, index) => (
      (counts.get(index) ?? 0) > (counts.get(best) ?? 0) ? index : best
    ), 0);
  }

  function card(title, className = "") {
    const node = element("section", `pool-card ${className}`.trim());
    node.appendChild(element("h5", "pool-card__label", title));
    return node;
  }

  // The Hall of Records is a section of the Pool Room, under its h3; its own parts are h4s.
  function sectionHeading(text, note = null) {
    const heading = element("div", "heatmap-heading pool-heading");
    heading.appendChild(element("h3", null, text));
    if (note) {
      heading.appendChild(element("p", null, note));
    }
    return heading;
  }

  function subheading(text) {
    const heading = element("div", "heatmap-heading records-subheading");
    heading.appendChild(element("h4", null, text));
    return heading;
  }

  // The mode's presets in the violins' ranking: most races first, then by name.
  function presetsInMode(modeIndex) {
    const presets = participants.presets;
    return presets
      .map((_, index) => index)
      .filter((index) => presets[index].m === modeIndex)
      .sort((left, right) => presets[right].races - presets[left].races || presets[left].n.localeCompare(presets[right].n));
  }

  function isCharted(presetIndex) {
    return participants.presets[presetIndex].races >= participants.preset_min_races;
  }

  function presetSteps(presetIndex) {
    stepsByPreset ??= new Map(participants.records.presets.map(({ p, steps }) => [p, steps]));
    return stepsByPreset.get(presetIndex) ?? [];
  }

  // The day numbers of a preset's first and last race.
  function presetSpan(presetIndex) {
    if (!spansByPreset) {
      spansByPreset = new Map();
      participants.races.forEach((race) => {
        if (race.p === null) {
          return;
        }
        const day = dayNumber(race.d);
        const span = spansByPreset.get(race.p);
        spansByPreset.set(race.p, span ? { first: span.first, last: day } : { first: day, last: day });
      });
    }
    return spansByPreset.get(presetIndex);
  }

  // Mode rail

  function renderRail() {
    parts.rail.replaceChildren(
      ...participants.modes.map((modeName, modeIndex) => {
        const count = presetsInMode(modeIndex).length;
        const button = element("button", "mode-toggle__button records-rail__button");
        button.type = "button";
        button.setAttribute("aria-pressed", String(modeIndex === state.mode));
        button.setAttribute("aria-label", `${modeLabel(modeName)}, ${pluralize(count, "preset")}`);
        button.append(
          UI.modeDot(modeName),
          element("span", "records-rail__label", modeLabel(modeName)),
          element("span", "records-rail__count", String(count)),
        );
        button.addEventListener("click", () => {
          state.mode = modeIndex;
          renderModeScoped();
        });
        return button;
      }),
    );
  }

  // Current records

  function boardCell(content, className = null) {
    const cell = element("td", className);
    cell.append(content);
    return cell;
  }

  function boardRow(presetIndex) {
    const preset = participants.presets[presetIndex];
    const steps = presetSteps(presetIndex);
    const row = element("tr");
    const name = element("span", "records-board__preset", preset.n);
    if (!isCharted(presetIndex)) {
      row.classList.add("records-board__row--few");
      name.tabIndex = 0;
      bindTooltip(name, `${pluralize(preset.races, "race")}: too few to chart (${participants.preset_min_races}+)`);
    }
    row.appendChild(boardCell(name));
    if (!steps.length) {
      const empty = boardCell("No timed finish yet", "align-left records-board__empty");
      empty.colSpan = 4;
      row.appendChild(empty);
      return row;
    }
    const [raceIndex, holder, seconds] = steps.at(-1);
    // The global marked-row rule for tables (styles.css) does the rest.
    UI.markRacers(row, [holder]);
    const breaks = steps.length - 1;
    const broken = element("span", "records-board__breaks", `×${breaks}`);
    broken.tabIndex = 0;
    bindTooltip(broken, breaks
      ? `Broken ${pluralize(breaks, "time")} since the first recorded time`
      : "Not broken since the first recorded time");
    row.append(
      boardCell(UI.time(seconds), "records-board__time"),
      boardCell(UI.racerCell(holder, 22), "align-left"),
      boardCell(UI.raceLink(raceIndex, formatRaceDate(participants.races[raceIndex].d), "pool-muted-link"), "align-left"),
      boardCell(broken),
    );
    return row;
  }

  function renderBoard(presetIndexes) {
    parts.boardTitle.textContent = `Current records · ${modeLabel(participants.modes[state.mode])}`;
    if (!presetIndexes.length) {
      parts.board.replaceChildren(element("p", "table-empty", "No presets in this mode."));
      return;
    }
    const headRow = element("tr");
    [["Preset", null], ["Record", null], ["Holder", "align-left"], ["Set", "align-left"], ["Broken", null]].forEach(([label, className]) => {
      const th = element("th", className, label);
      th.scope = "col";
      headRow.appendChild(th);
    });
    const head = element("thead");
    head.appendChild(headRow);
    const body = element("tbody");
    body.append(...presetIndexes.map(boardRow));
    const table = element("table", "records-board");
    table.append(head, body);
    parts.board.replaceChildren(table);
  }

  // Record progression

  // Each preset's own dates: many ran for only a season or two, and the archive's full span would squash them.
  function presetTimeline(presetIndex) {
    const { first, last } = presetSpan(presetIndex);
    const pad = Math.max(1, (last - first) * AXIS_DATE_ROOM);
    return { domain: [first - pad, last + pad], lastDay: last };
  }

  function stepLabel(steps, index) {
    const [raceIndex, holder, seconds] = steps[index];
    const change = index === 0 ? "first recorded time" : `${formatDuration(steps[index - 1][2] - seconds)} faster`;
    return `${formatDuration(seconds)} · ${participants.players[holder].name} · ${formatRaceDate(participants.races[raceIndex].d)} · ${change}`;
  }

  // A staircase where each record holds until the next one drops it, ending at the preset's last race.
  function progressChart(presetIndex, steps, width) {
    const races = participants.races;
    const preset = participants.presets[presetIndex];
    const { domain, lastDay } = presetTimeline(presetIndex);
    const id = `${CHART_ID}-${presetIndex}`;
    const first = steps[0];
    const current = steps.at(-1);
    const days = steps.map(([raceIndex]) => dayNumber(races[raceIndex].d));
    // The frame fits its time axis to these points; the extra one only sets the floor.
    const floor = { seconds: current[2] - (first[2] - current[2]) * AXIS_FLOOR_ROOM, day: lastDay };
    const { svg, defs, x, y, plotBottom, clipPath } = finishChartFrame({
      id,
      className: "chart-svg step-chart",
      title: `${preset.n} record progression`,
      description: `${pluralize(steps.length, "record")}, from ${formatDuration(first[2])} on ${formatRaceDate(races[first[0]].d)} to ${formatDuration(current[2])} on ${formatRaceDate(races[current[0]].d)}.`,
      width,
      points: [...steps.map(([, , seconds], index) => ({ seconds, day: days[index] })), floor],
      xDomain: domain,
      layout: CHART_LAYOUT,
    });
    svg.style.setProperty("--step-color", modeColor(participants.modes[preset.m]));

    const { wash, line, at } = stepLine(defs, {
      id,
      points: steps.map(([, , seconds], index) => [x(days[index]), y(seconds)]),
      endX: x(lastDay),
      plotBottom,
      clipPath,
    });
    svg.append(wash, line);
    steps.forEach(([, holder, seconds], index) => {
      const kind = index === steps.length - 1 ? "current" : index === 0 ? "first" : "break";
      svg.appendChild(stepMark({ cx: x(days[index]), cy: y(seconds), kind, label: stepLabel(steps, index), at: at[index], holder }));
    });
    return svg;
  }

  // The panel's header is the chart's end label: the preset and its current record.
  function progressPanel(presetIndex) {
    const preset = participants.presets[presetIndex];
    const steps = presetSteps(presetIndex);
    const node = card(preset.n, "records-progress");
    const label = node.querySelector(".pool-card__label");
    label.prepend(UI.modeDot(participants.modes[preset.m]));
    const host = element("div", "chart-host records-chart-host step-chart-host step-chart-host--pending");
    if (steps.length) {
      const record = element("span", "records-progress__record");
      record.appendChild(UI.time(steps.at(-1)[2]));
      label.after(record);
    }
    node.appendChild(host);
    if (steps.length) {
      mountChart(host, (width) => progressChart(presetIndex, steps, width), CHART_MIN_WIDTH);
    } else {
      host.appendChild(element("p", "table-empty", "No timed finish yet."));
    }
    return node;
  }

  function renderProgress(presetIndexes) {
    const charted = presetIndexes.filter(isCharted);
    if (!progressPanels.has(state.mode)) {
      const panels = charted.map(progressPanel);
      progressPanels.set(state.mode, panels);
      parts.progress.replaceChildren(...panels);
      observeStepReveal(panels, { stagger: true });
    } else {
      parts.progress.replaceChildren(...progressPanels.get(state.mode));
      // A cached panel may have been off the page when the viewer's racer changed.
      UI.syncMarks(parts.progress);
    }
    parts.progress.hidden = !charted.length;
    const left = presetIndexes.filter((index) => !isCharted(index)).map((index) => participants.presets[index].n);
    parts.progressNote.hidden = !left.length;
    parts.progressNote.textContent = charted.length
      ? `Not charted, with fewer than ${participants.preset_min_races} races: ${left.join(", ")}.`
      : `No preset in this mode has ${participants.preset_min_races}+ races to chart.`;
  }

  // Finish times

  function renderPresets() {
    const columns = presetColumns({ fastestLink: ([player]) => UI.racerLink(player) });
    const rows = participants.presets
      .map((preset, index) => ({ preset, index, rank: index }))
      .filter((row) => row.preset.m === state.mode);
    if (!rows.length) {
      parts.presets.replaceChildren(element("p", "table-empty", "No presets in this mode."));
      return;
    }
    renderSortableTable(parts.presets, columns, sortRows(rows, columns, state.presetSort), { sort: state.presetSort }, (column) => {
      state.presetSort = nextSort({ sort: state.presetSort }, column);
      renderPresets();
    });
  }

  function violinLegend() {
    const legend = element("p", "violin-legend violin-legend--standalone");
    // The viewer's own key, shown in place while a racer is set: the highlighted dots' outline, as on a racer page.
    parts.youKey = element("span");
    parts.youKey.append(element("span", "racer-key"), "You ");
    syncYouKey();
    legend.append(parts.youKey, element("span", "line-key"), "Median ", element("span", "line-key line-key--gold"), "Gold median");
    return legend;
  }

  function syncYouKey() {
    parts.youKey.hidden = meIndex() === null;
  }

  // The mode's most-raced presets, one violin each; the presets table below lists them all.
  function renderFinishTimes() {
    const presets = participants.presets;
    const inMode = presets.map((_, index) => index).filter((index) => presets[index].m === state.mode);
    const charted = chartedPresets(inMode, (left, right) =>
      presets[right].races - presets[left].races || presets[left].n.localeCompare(presets[right].n),
    );
    parts.violinNote.hidden = charted.length === inMode.length;
    parts.violinNote.textContent = `Charting ${charted.length} of this mode's ${inMode.length} presets: the most raced among those with ${VIOLIN_MIN_PRESET_RACES}+ races, up to ${VIOLIN_SLOTS}. The table lists them all.`;
    const modeName = modeLabel(participants.modes[state.mode]);
    renderPresetViolins(parts.violin, charted, {
      id: "records-violin",
      // The viewer's dots are drawn on top; the field stays at full strength (fadeOthers false).
      highlightPlayer: meIndex(),
      fadeOthers: false,
      title: `${modeName} finish times by preset`,
      description: "One violin per preset: each dot is one finish, the shape shows where finishes cluster, the bold line marks the median, and the gold line marks the median winning time.",
      emptyText: `No preset in this mode has ${VIOLIN_MIN_PRESET_RACES}+ races.`,
    });
  }

  // Closed until opened; a chart in it draws once its host has a width (see mountChart).
  function finishTimesDetails() {
    const details = element("details", "data-details records-finishes");
    details.appendChild(element("summary", null, "Finish times by preset"));
    details.append(violinLegend(), parts.violinNote, parts.violin, parts.presets);
    return details;
  }

  function renderModeScoped() {
    const presetIndexes = presetsInMode(state.mode);
    renderRail();
    renderBoard(presetIndexes);
    renderProgress(presetIndexes);
    renderFinishTimes();
    renderPresets();
  }

  // Fills its body inside the Pool Room panel; PoolRoom shows the section.
  function init() {
    const body = document.querySelector("#records-body");
    if (!body) {
      return;
    }
    state.mode = mostRacedMode();

    parts.rail = element("div", "mode-toggle records-rail");
    parts.rail.setAttribute("role", "group");
    parts.rail.setAttribute("aria-label", "Choose a race mode");

    const boardHeading = subheading("");
    parts.boardTitle = boardHeading.querySelector("h4");
    parts.board = element("div", "table-wrap table-wrap--leaderboard records-board-wrap");
    parts.progress = element("div", "pool-grid");
    parts.progressNote = element("p", "chart-note records-progress-note");
    parts.violinNote = element("p", "chart-note");
    parts.violin = element("div", "chart-host chart-host--violin");
    parts.presets = element("div", "table-wrap table-wrap--leaderboard presets-table");

    const main = element("div", "records-main");
    main.append(
      boardHeading,
      parts.board,
      subheading("Record progression"),
      parts.progress,
      parts.progressNote,
      finishTimesDetails(),
    );
    const layout = element("div", "records-layout");
    layout.append(parts.rail, main);
    body.replaceChildren(sectionHeading("Hall of Records", "Fastest time on every preset"), layout);
    renderModeScoped();
    // The marks follow by UI.markRacers; the violins and their key change with the viewer's racer, in place.
    document.addEventListener(ME_EVENT, () => {
      syncYouKey();
      renderFinishTimes();
    });
  }

  return { init };
})();
