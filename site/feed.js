const Feed = (() => {
  const PAGE_SIZE = 20;
  // A racer page opens on their latest few races; "Show more" still adds a full page.
  const RACER_FIRST_PAGE = 5;
  const MAX_VISIBLE_TAGS = 4;
  const MAX_TAG_DETAILS = 5;
  const HERO_MIN_LENGTH = 12;
  const HERO_MIN_POOL = 20;
  const HERO_WINDOW_DAYS = 30;
  const HERO_MAX_LENGTH = 180;
  const NEW_BADGE_LIMIT = 12;
  const NEW_AVATAR_LIMIT = 6;
  const NEW_AVATAR_SIZE = 48;
  const SPOTLIGHT_AVATAR_SIZE = 64;
  const SHELF_BADGES = 5;
  const MAX_HONOURS = 2;
  const BEST_SEASON_SHOWN = 10;
  // Must match CARD_ROWS in pool-room.js: a Hall of Fame card lists its top 5.
  const HALL_ROWS = 5;
  const FACT_REPEAT_DAYS = 7;
  // Seeds the fact shuffle. Changing it picks a new schedule from today on.
  const FACT_SEED = "fact of the day 2";
  const STATUS_DNF = 1;
  const PB_LABELS = { pb: "PB", preset_pb: "Preset PB" };
  const SUMMARY_TAGS = [
    ["pb", "PB"],
    ["preset_pb", "Preset PB"],
    ["record", "Mode record"],
    ["preset_record", "Preset record"],
    ["season_record", "Season record"],
    ["first_win", "First win"],
    ["upset", "Upset"],
    ["photo", "Photo finish"],
    ["milestone", "Milestone"],
    ["badge", "Badge"],
  ];

  const dayFormatter = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
  const rowDateFormatter = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  const monthFormatter = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
  const sinceFormatter = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" });

  let started = false;
  let firstNewIndex = 0;
  let racerShown = null;
  // The race each YOU chip host belongs to, so a racer change refills the chips in place.
  const youRaces = new WeakMap();
  const CELEBRATION_DELAY_MS = 800;
  const CELEBRATION_MS = 5000;
  // Set by the invite's "Just visiting", which hides it in this browser for good.
  const VISITING_KEY = "visiting";
  // The same for this visit, when full storage would not take it.
  let justVisiting = false;
  // Whether the collapsible sidebar was left open.
  const SIDEBAR_KEY = "sidebar";
  const RECAP_PLACES_SHOWN = 6;
  const RECAP_TIP_RACES = 8;
  // Race-tag order (docs/highlights.md): the order a celebration is picked in.
  const CELEBRATION_KINDS = ["record", "preset_record", "season_record", "first_win", "upset", "photo", "pb", "preset_pb", "milestone", "badge"];

  function playerName(playerIndex) {
    return participants.players[playerIndex].name;
  }

  function playerLink(playerIndex, className) {
    return UI.racerLink(playerIndex, ALL_MODES, className);
  }

  function raceIndexFor(raceName) {
    return raceIndexBySlug.get(raceName.slice(raceName.indexOf("/") + 1));
  }

  function modeName(race) {
    return participants.modes[race.m];
  }

  function placeText(race, entry) {
    const [, place, status] = entry;
    if (status === 0 && place !== null) {
      return `${ordinal(place)} of ${race.n}`;
    }
    return status === DQ_STATUS ? "DQ" : "DNF";
  }

  // 32-bit FNV-1a, so the fact order is stable for everyone on the same date.
  function fnv1a(text) {
    let hash = 2166136261;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 16777619) >>> 0;
    }
    return hash;
  }

  // ---- Since your last visit ----

  function findFirstNewIndex(baseline) {
    const races = participants.races;
    if (baseline.slug) {
      const known = races.findIndex((race) => race.r === baseline.slug);
      if (known >= 0) {
        return known + 1;
      }
    }
    if (baseline.date) {
      const later = races.findIndex((race) => race.d > baseline.date);
      return later >= 0 ? later : races.length;
    }
    return races.length;
  }

  function resolveBaseline() {
    const sessionBaseline = Store.session.get("baseline", null);
    const baseline = sessionBaseline ?? Store.get("lastSeen", null);
    if (sessionBaseline === null) {
      Store.session.set("baseline", baseline ?? {});
    }
    const lastRace = participants.races[participants.races.length - 1];
    Store.set("lastSeen", { slug: lastRace.r, date: lastRace.d });
    return baseline ?? {};
  }

  function renderNewSummary() {
    const host = document.getElementById("updates-new");
    const newCount = participants.races.length - firstNewIndex;
    if (newCount <= 0) {
      return;
    }
    const pill = element("span", "feed-new-pill");
    const dot = element("span", "feed-new-pill__dot", "●");
    dot.setAttribute("aria-hidden", "true");
    pill.append(dot, document.createTextNode(`${newCount} new since your last visit`));
    host.appendChild(pill);

    const counts = new Map();
    participants.races.slice(firstNewIndex).forEach((race) => {
      (race.t || []).forEach((tag) => counts.set(tag[0], (counts.get(tag[0]) ?? 0) + 1));
    });
    SUMMARY_TAGS.forEach(([kind, label]) => {
      const count = counts.get(kind) ?? 0;
      if (count > 0) {
        host.appendChild(UI.tag(kind, count > 1 ? `${label} ×${count}` : label));
      }
    });
    const you = element("span", "feed-new-you");
    host.appendChild(you);
    fillRecap(you);
    document.addEventListener(ME_EVENT, () => fillRecap(you));
  }

  // A points change in the overall season rating: a true minus sign, ±0 when flat.
  function pointsText(delta) {
    const rounded = Math.round(delta);
    return rounded === 0 ? "\u00B10" : `${rounded > 0 ? "+" : "\u2212"}${Math.abs(rounded)}`;
  }

  function resultPlaceText(entry) {
    const [, place, status] = entry;
    return status === 0 && place !== null ? ordinal(place) : status === DQ_STATUS ? "DQ" : "DNF";
  }

  // The viewer's new races, oldest first, each with its result and its overall season rating change.
  function recapRaces(me) {
    const season = currentSeason();
    const own = raceIndexesByPlayer[me] || [];
    let before = participants.rating.base;
    own.forEach((raceIndex) => {
      const race = participants.races[raceIndex];
      const points = race.e.find((entry) => entry[0] === me)[6];
      if (raceIndex < firstNewIndex && season !== null && race.s === season && points !== null && points !== undefined) {
        before = points;
      }
    });
    const rows = [];
    let previous = before;
    own.filter((raceIndex) => raceIndex >= firstNewIndex).forEach((raceIndex) => {
      const race = participants.races[raceIndex];
      const entry = race.e.find((candidate) => candidate[0] === me);
      const points = season !== null && race.s === season ? entry[6] : null;
      let delta = null;
      if (points !== null && points !== undefined) {
        delta = points - previous;
        previous = points;
      }
      rows.push({ race, entry, delta, points });
    });
    return { rows, before, total: previous };
  }

  // The recap pill: the viewer's results in the races new since their last visit. Empty (and so
  // hidden) when they are not set or had no new race. Refilled in place when the racer changes.
  function fillRecap(host) {
    host.replaceChildren();
    const me = meIndex();
    if (me === null) {
      return;
    }
    const { rows, before, total } = recapRaces(me);
    if (!rows.length) {
      return;
    }
    const places = rows.slice(0, RECAP_PLACES_SHOWN).map(({ entry }) => resultPlaceText(entry));
    if (rows.length > RECAP_PLACES_SHOWN) {
      places.push("\u2026");
    }
    const parts = [`YOU: ${rows.length} ${rows.length === 1 ? "race" : "races"}`, places.join(", ")];
    if (rows.some(({ delta }) => delta !== null)) {
      parts.push(pointsText(total - before));
    }
    const pill = element("span", "feed-new-you__pill", parts.join(" \u00B7 "));
    pill.tabIndex = 0;
    const lines = rows.slice(0, RECAP_TIP_RACES).map(({ race, entry, delta }) => {
      const preset = race.p === null || race.p === undefined ? null : participants.presets[race.p].n;
      const bits = [modeLabel(modeName(race)), preset, placeText(race, entry)];
      if (delta !== null) {
        bits.push(`${pointsText(delta)} points`);
      }
      return bits.filter(Boolean).join(" \u00B7 ");
    });
    if (rows.length > RECAP_TIP_RACES) {
      lines.push(`and ${rows.length - RECAP_TIP_RACES} more`);
    }
    bindTooltip(pill, lines.join("; "));
    host.appendChild(pill);
  }

  // ---- Feed rows ----

  function badgeDefinition(badgeId) {
    return participants.badges.find((badge) => badge.id === badgeId) ?? { id: badgeId, label: badgeId };
  }

  function pbTag(kind, sameKind) {
    const details = sameKind.slice(0, MAX_TAG_DETAILS).map(([, playerIndex, seconds, previous]) => {
      const previousText = previous === null || previous === undefined ? "" : `, previous best ${formatDuration(previous)}`;
      return `${playerName(playerIndex)}: ${formatDuration(seconds)}${previousText}`;
    });
    if (sameKind.length > MAX_TAG_DETAILS) {
      details.push(`and ${sameKind.length - MAX_TAG_DETAILS} more`);
    }
    return {
      kind,
      label: sameKind.length > 1 ? `${PB_LABELS[kind]} ×${sameKind.length}` : PB_LABELS[kind],
      detail: details.join("; "),
    };
  }

  function describeTag(tag, race) {
    const [kind, playerIndex, a, b] = tag;
    switch (kind) {
      case "record": {
        const previous = b === null || b === undefined ? "" : `, previous record ${formatDuration(b)}`;
        return { kind, label: "Mode record", detail: `${playerName(playerIndex)}: ${formatDuration(a)}${previous}` };
      }
      case "preset_record":
        return {
          kind,
          label: "Preset record",
          detail: `${playerName(playerIndex)}: ${formatDuration(a)}, previous record ${formatDuration(b)}`,
        };
      case "season_record":
        return {
          kind,
          label: "Season record",
          detail: `${playerName(playerIndex)}: ${formatDuration(a)}, previous Season ${race.s} record ${formatDuration(b)}`,
        };
      case "first_win":
        return { kind, label: "First win", detail: `${playerName(playerIndex)} won for the first time` };
      case "photo":
        return {
          kind,
          label: `Photo finish ${Number(b).toFixed(2)}s`,
          detail: `${playerName(playerIndex)} beat ${playerName(a)} by ${Number(b).toFixed(2)}s`,
        };
      case "upset":
        return {
          kind,
          label: "Upset",
          detail: `${playerName(playerIndex)} had a ${Math.round(b)}% win chance against ${playerName(a)}`,
        };
      case "milestone":
        return { kind, label: `${ordinal(a)} race`, detail: `${playerName(playerIndex)} raced for the ${ordinal(a)} time` };
      default:
        return null;
    }
  }

  // Racers unlocking the same badge in one race share a pill, as PBs do.
  function badgeTag(sameBadge) {
    const definition = badgeDefinition(sameBadge[0][2]);
    const listed = sameBadge.slice(0, MAX_TAG_DETAILS).map(([, playerIndex]) => playerName(playerIndex)).join(", ");
    const names = sameBadge.length > MAX_TAG_DETAILS ? `${listed} and ${sameBadge.length - MAX_TAG_DETAILS} more` : listed;
    return {
      kind: "badge",
      label: sameBadge.length > 1 ? `${definition.label} ×${sameBadge.length}` : definition.label,
      detail: `${names} unlocked ${definition.label}: ${definition.description ?? ""} · ${UI.badgeShare(definition.id)}`,
      rarity: UI.badgeRarity(definition.id),
    };
  }

  // One description per tag, except that PB tags of one kind and badge tags of one badge share one description,
  // placed where the first of them appears.
  function raceTagDescriptions(race) {
    const descriptions = [];
    const groups = new Map();
    (race.t || []).forEach((tag) => {
      const isPb = Object.hasOwn(PB_LABELS, tag[0]);
      if (isPb || tag[0] === "badge") {
        const key = isPb ? tag[0] : `badge:${tag[2]}`;
        const group = groups.get(key);
        if (group) {
          group.tags.push(tag);
        } else {
          groups.set(key, { tags: [tag], position: descriptions.length, isPb });
          descriptions.push(null);
        }
        return;
      }
      const description = describeTag(tag, race);
      if (description) {
        descriptions.push(description);
      }
    });
    groups.forEach(({ tags, position, isPb }) => {
      descriptions[position] = isPb ? pbTag(tags[0][0], tags) : badgeTag(tags);
    });
    return descriptions;
  }

  function tagCell(descriptions) {
    const cell = element("span", "feed-row__tags");
    descriptions.slice(0, MAX_VISIBLE_TAGS).forEach(({ kind, label, detail, rarity }) => {
      cell.appendChild(UI.tag(kind, label, detail, rarity));
    });
    const hidden = descriptions.slice(MAX_VISIBLE_TAGS);
    if (hidden.length) {
      const more = element("span", "feed-row__more", `+${hidden.length}`);
      more.tabIndex = 0;
      bindTooltip(more, hidden.map((description) => description.label).join(", "));
      cell.appendChild(more);
    }
    return cell;
  }

  // One tag on its own, for the entrant it names: PBs and badges are grouped only on the race row.
  function tagDescription(tag, race) {
    if (Object.hasOwn(PB_LABELS, tag[0])) {
      return pbTag(tag[0], [tag]);
    }
    if (tag[0] === "badge") {
      return badgeTag([tag]);
    }
    return describeTag(tag, race);
  }

  function entrantTagDescriptions(race, playerIndex) {
    return (race.t || [])
      .filter((tag) => tag[1] === playerIndex)
      .map((tag) => tagDescription(tag, race))
      .filter(Boolean);
  }

  function entrantTagCell(race, playerIndex) {
    const cell = element("span", "feed-entrant__tags");
    entrantTagDescriptions(race, playerIndex).forEach(({ kind, label, detail, rarity }) =>
      cell.appendChild(UI.tag(kind, label, detail, rarity)),
    );
    return cell;
  }

  // The medal colour depends on the race's field size (race.n); medalFor lives in leaderboard.js.
  function placePill(place, field) {
    const medal = medalFor(place, field);
    const podium = medal ? ` rank-badge--podium rank-badge--${medal}` : "";
    return element("span", `rank-badge feed-place${podium}`, String(place));
  }

  function modeCell(race) {
    const name = modeName(race);
    const cell = element("span", "feed-row__mode");
    cell.append(UI.modeDot(name), element("span", null, modeLabel(name)));
    return cell;
  }

  function presetCell(race) {
    return element("span", "feed-row__preset", race.p === null || race.p === undefined ? "" : participants.presets[race.p].n);
  }

  function winnerCell(race) {
    const cell = element("span", "feed-row__winner");
    const winner = race.e.find((entry) => entry[1] === 1 && entry[2] === 0);
    // The viewer's own result when they did not win; filled in place, so it follows a racer change.
    const you = element("span", "feed-row__you");
    youRaces.set(you, race);
    fillYou(you, race);
    if (!winner) {
      cell.append(document.createTextNode("—"), you);
      return { cell, winner: null };
    }
    cell.append(placePill(1, race.n), UI.avatar(winner[0], 24), playerLink(winner[0], "racer-link"), you);
    return { cell, winner };
  }

  // "YOU" and the viewer's place on a race they entered and did not win; empty otherwise.
  function fillYou(host, race) {
    host.replaceChildren();
    const me = meIndex();
    const entry = me === null ? undefined : race.e.find((candidate) => candidate[0] === me);
    if (!entry || (entry[1] === 1 && entry[2] === 0)) {
      return;
    }
    const finished = entry[2] === 0 && entry[1] !== null;
    const chip = element("span", "feed-you-chip");
    chip.setAttribute("role", "img");
    chip.setAttribute("aria-label", `You: ${placeText(race, entry)}`);
    chip.append(element("span", "feed-you-chip__label", finished ? "YOU" : `YOU ${placeText(race, entry)}`));
    if (finished) {
      chip.appendChild(placePill(entry[1], race.n));
    }
    bindTooltip(chip, `You: ${placeText(race, entry)}`);
    host.appendChild(chip);
  }

  function refillYouChips() {
    document.querySelectorAll("#latest-feed .feed-row__you").forEach((host) => fillYou(host, youRaces.get(host)));
  }

  // A finisher's time, or why there is none.
  function resultTime(status, seconds) {
    if (status === 0 && seconds !== null) {
      return UI.time(seconds);
    }
    return document.createTextNode(status === DQ_STATUS ? "DQ" : status === STATUS_DNF ? "DNF" : "—");
  }

  function ratingDeltaNode(raceIndex, entryIndex) {
    const delta = seasonModeRatingDelta(raceIndex, entryIndex);
    if (delta === null || delta === undefined) {
      return null;
    }
    // A points change, not a rank change: signed numbers, never the arrows that mean rank movement.
    const rounded = Math.round(delta);
    const node =
      rounded === 0
        ? element("span", "points-delta points-delta--flat", "\u00B10")
        : element("span", rounded > 0 ? "points-delta points-delta--up" : "points-delta points-delta--down", UI.signedPoints(rounded));
    const race = participants.races[raceIndex];
    bindTooltip(node, `${seasonFullLabel(race.s)} \u00B7 ${modeLabel(participants.modes[race.m])} rating after this race: ${race.e[entryIndex][7]}`);
    return node;
  }

  // The cells follow the drawer's header: rank, racer, comment, time, CR, CPH, points, tags.
  function entrantRow(race, raceIndex, entry, entryIndex) {
    const [playerIndex, place, status, seconds] = entry;
    const row = UI.markRacers(element("li", "feed-entrant"), [playerIndex]);
    const placeCell = element("span", "feed-entrant__place");
    if (status === 0 && place !== null) {
      placeCell.appendChild(placePill(place, race.n));
    }
    const nameCell = element("span", "feed-entrant__name");
    nameCell.append(UI.avatar(playerIndex, 20), playerLink(playerIndex, "racer-link"));
    const timeCell = element("span", "feed-entrant__time");
    timeCell.appendChild(resultTime(status, seconds));
    const deltaCell = element("span", "feed-entrant__delta");
    const delta = ratingDeltaNode(raceIndex, entryIndex);
    if (delta) {
      deltaCell.appendChild(delta);
    }
    row.append(
      placeCell,
      nameCell,
      element("span", "feed-entrant__comment"),
      timeCell,
      element("span", "feed-entrant__chests"),
      element("span", "feed-entrant__cph"),
      deltaCell,
      entrantTagCell(race, playerIndex),
    );
    return row;
  }

  // Labels for the entrants' columns. The list items carry their own meaning, so screen readers skip these.
  function entrantsHead() {
    const head = element("div", "feed-entrants__head");
    head.setAttribute("aria-hidden", "true");
    [
      ["place", "Rank"],
      ["name", "Racer"],
      ["comment", "Comment"],
      ["time", "Time"],
      ["chests", "CR"],
      ["cph", "CPH"],
      ["delta", "Points"],
      ["tags", "Tags"],
    ].forEach(([column, label]) => head.appendChild(element("span", `feed-entrants__label feed-entrants__label--${column}`, label)));
    return head;
  }

  // Each entrant's comment and chest count live in comments.json, which loads separately, so they fill
  // in once it arrives. A comment is cut to its column, and its tooltip holds the whole of it.
  function fillEntrantComments(race, rows) {
    UI.comments().then((payload) => {
      const entries = payload && payload.races ? payload.races[race.r] : null;
      const textByUser = new Map((entries || []).map(([userId, text]) => [userId, text]));
      race.e.forEach(([playerIndex, , status, seconds], entryIndex) => {
        const row = rows.children[entryIndex];
        const userId = participants.players[playerIndex].id;
        const text = textByUser.get(userId);
        if (text) {
          const cell = row.querySelector(".feed-entrant__comment");
          cell.textContent = text;
          bindTooltip(cell, text);
        }
        const pace = status === 0 ? UI.chestPace(payload, race.r, userId, seconds) : null;
        if (pace) {
          row.querySelector(".feed-entrant__chests").append(String(pace.chests), element("span", "feed-entrant__unit", "CR"));
          row.querySelector(".feed-entrant__cph").append(String(pace.perHour), element("span", "feed-entrant__unit", "CPH"));
        }
      });
    });
  }

  // focus, when set, is the racer whose own row stands out among the entrants.
  function buildDetail(race, raceIndex, detailId, focus) {
    const detail = element("div", "feed-row__detail");
    detail.id = detailId;
    detail.hidden = true;
    const entrants = element("ol", "feed-entrants");
    race.e.forEach((entry, entryIndex) => {
      const row = entrantRow(race, raceIndex, entry, entryIndex);
      if (entry[0] === focus) {
        row.classList.add("feed-entrant--focus");
      }
      entrants.appendChild(row);
    });
    // Inspect race first, as a shiny pill: the full story of the race, on a page of its own. The arrow is
    // decoration, so the link's accessible name is "Inspect race". No mode dot: dots mean modes and badges.
    const links = element("div", "feed-row__links");
    const inspect = element("a", "feed-row__inspect");
    inspect.href = raceHash(raceIndex);
    const arrow = element("span", "feed-row__inspect-arrow", "→");
    arrow.setAttribute("aria-hidden", "true");
    inspect.append(element("span", null, "Inspect race"), arrow);
    const external = element("a", "feed-row__external", "racetime.gg ↗");
    external.href = RACE_ROOT + race.r;
    external.target = "_blank";
    external.rel = "noopener noreferrer";
    links.append(inspect, external);
    detail.append(entrantsHead(), entrants, links);
    fillEntrantComments(race, entrants);
    return detail;
  }

  // Rows show the start in the viewer's time zone, so their headings group by the viewer's dates too.
  function dayLabel(isoDate) {
    const today = viewerDateHour(Date.now() / 1000).date;
    if (isoDate === today) return "TODAY";
    if (isoDate === shiftIsoDate(today, -1)) return "YESTERDAY";
    return dayFormatter.format(new Date(`${isoDate}T00:00:00Z`)).toUpperCase();
  }

  function dayHeading(race) {
    const { date } = viewerDateHour(race.u);
    return { key: date, label: dayLabel(date) };
  }

  function monthHeading(race) {
    const { date } = viewerDateHour(race.u);
    return { key: date.slice(0, 7), label: monthFormatter.format(new Date(`${date}T00:00:00Z`)).toUpperCase() };
  }

  // The dot of a race added since the last visit; empty, but still a cell of the row, for any other race.
  function newDot(raceIndex) {
    const dot = element("span", "feed-row__new");
    if (raceIndex >= firstNewIndex) {
      dot.classList.add("feed-row__new--visible");
      dot.setAttribute("role", "img");
      dot.setAttribute("aria-label", "New");
    }
    return dot;
  }

  // The home feed's row: the race and its winner.
  function winnerCells(race, raceIndex) {
    const { cell: winner, winner: winnerEntry } = winnerCell(race);
    const time = element("span", "feed-row__time");
    time.appendChild(winnerEntry && winnerEntry[3] !== null ? UI.time(winnerEntry[3]) : document.createTextNode("—"));
    return [
      newDot(raceIndex),
      element("span", "feed-row__hour", fullHour(viewerDateHour(race.u).hour)),
      modeCell(race),
      presetCell(race),
      winner,
      time,
      element("span", "feed-row__field", `${race.n} racers`),
      tagCell(raceTagDescriptions(race)),
    ];
  }

  // The racer's comment and chest count live in comments.json, which loads separately, so they
  // fill in once it arrives. CR and CPH come from the same call as the expanded race's, so they match.
  function fillFocusCells(race, entry, commentCell, chestsCell) {
    UI.comments().then((payload) => {
      const [playerIndex, , status, seconds] = entry;
      const userId = participants.players[playerIndex].id;
      const entries = payload && payload.races ? payload.races[race.r] : null;
      const own = (entries || []).find(([commenter]) => commenter === userId);
      if (own) {
        commentCell.textContent = own[1];
        bindTooltip(commentCell, own[1]);
      }
      const pace = status === 0 ? UI.chestPace(payload, race.r, userId, seconds) : null;
      if (pace) {
        const chests = element("span", null, String(pace.chests));
        chests.append(element("span", "feed-entrant__unit", "CR"));
        const perHour = element("span", null, String(pace.perHour));
        perHour.append(element("span", "feed-entrant__unit", "CPH"));
        chestsCell.append(chests, perHour);
      }
    });
  }

  // The racer page's row: the race and the racer's own result in it.
  function focusCells(race, raceIndex, playerIndex) {
    const entryIndex = race.e.findIndex((entry) => entry[0] === playerIndex);
    const entry = race.e[entryIndex];
    const [, place, status, seconds] = entry;
    const start = viewerDateHour(race.u);
    const when = element("span", "feed-row__when", `${rowDateFormatter.format(new Date(`${start.date}T00:00:00Z`))} · ${fullHour(start.hour)}`);
    const placeCell = element("span", "feed-row__place");
    if (status === 0 && place !== null) {
      placeCell.appendChild(placePill(place, race.n));
    }
    const comment = element("span", "feed-row__comment");
    const time = element("span", "feed-row__time");
    time.appendChild(resultTime(status, seconds));
    const chests = element("span", "feed-row__chests");
    const delta = element("span", "feed-row__delta");
    const deltaNode = ratingDeltaNode(raceIndex, entryIndex);
    if (deltaNode) {
      delta.appendChild(deltaNode);
    }
    fillFocusCells(race, entry, comment, chests);
    return [
      when,
      modeCell(race),
      presetCell(race),
      placeCell,
      comment,
      time,
      element("span", "feed-row__field", `${race.n} racers`),
      chests,
      tagCell(entrantTagDescriptions(race, playerIndex)),
      delta,
    ];
  }

  // focus is null for the home feed, whose rows show the winner, or the racer whose own result
  // each row shows. The prefix keeps detail ids unique when one race is on both lists.
  function raceRow(race, raceIndex, { idPrefix, focus }) {
    const wrapper = element("div", focus === null ? "feed-row" : "feed-row feed-row--racer");
    // Every entrant but the page's racer: a racer's page marks the races the viewer shared with them.
    UI.markRacers(wrapper, race.e.map((entry) => entry[0]).filter((playerIndex) => playerIndex !== focus));
    const line = element("div", "feed-row__line");
    const detailId = `${idPrefix}-detail-${raceIndex}`;

    const toggle = element("button", "feed-row__toggle", "▾");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-controls", detailId);
    toggle.setAttribute("aria-label", "Show entrants");

    line.append(...(focus === null ? winnerCells(race, raceIndex) : focusCells(race, raceIndex, focus)), toggle);
    wrapper.appendChild(line);

    let detail = null;
    function toggleDetail() {
      if (!detail) {
        detail = buildDetail(race, raceIndex, detailId, focus);
        wrapper.appendChild(detail);
      }
      const open = detail.hidden;
      detail.hidden = !open;
      // An open race's line keeps only its metadata: the entrants below show the results.
      wrapper.classList.toggle("feed-row--open", open);
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-label", open ? "Hide entrants" : "Show entrants");
    }
    toggle.addEventListener("click", toggleDetail);
    line.addEventListener("click", (event) => {
      if (!event.target.closest("a, button, .feed-row__more")) {
        toggleDetail();
      }
    });
    return wrapper;
  }

  // Lists the races, given newest first, with a heading wherever heading(race).key changes: firstPage
  // rows at first, then a page more per click. Each list keeps its own pages.
  function raceList(host, raceIndexes, { idPrefix, focus = null, heading, headingTag = "h3", firstPage = PAGE_SIZE }) {
    const list = element("div", "feed-list");
    const more = element("button", "mode-toggle__button feed-more", `Show ${PAGE_SIZE} more`);
    more.type = "button";
    let shown = 0;
    let lastKey = null;

    // Returns the first row added, or null when every race is already shown.
    function renderMore(count) {
      const end = Math.min(raceIndexes.length, shown + count);
      let firstRow = null;
      for (let offset = shown; offset < end; offset += 1) {
        const raceIndex = raceIndexes[offset];
        const race = participants.races[raceIndex];
        const { key, label } = heading(race);
        if (key !== lastKey) {
          lastKey = key;
          list.appendChild(element(headingTag, "feed-day", label));
        }
        const row = raceRow(race, raceIndex, { idPrefix, focus });
        firstRow ??= row;
        list.appendChild(row);
      }
      shown = end;
      more.hidden = shown >= raceIndexes.length;
      return firstRow;
    }

    // Focus moves to the first new row, so keyboard users carry on where the list grew.
    more.addEventListener("click", () => {
      const firstRow = renderMore(PAGE_SIZE);
      if (firstRow) {
        firstRow.querySelector(".feed-row__toggle").focus();
      }
    });
    host.replaceChildren(list, more);
    renderMore(firstPage);
  }

  function renderFeed() {
    const newestFirst = participants.races.map((race, raceIndex) => raceIndex).reverse();
    raceList(document.getElementById("latest-feed"), newestFirst, { idPrefix: "feed", heading: dayHeading });
  }

  // The racer page's Latest results, under month headings: most racers race about once a day. The
  // list covers every mode, so a mode change leaves it, and its pages, as they are.
  function racerResults(playerIndex) {
    if (playerIndex === racerShown) {
      return;
    }
    const newestFirst = [...raceIndexesByPlayer[playerIndex]].reverse();
    raceList(document.getElementById("player-results"), newestFirst, {
      idPrefix: "racer",
      focus: playerIndex,
      heading: monthHeading,
      headingTag: "h4",
      firstPage: RACER_FIRST_PAGE,
    });
    // Only once the list is built, so a failed render is retried on the next visit.
    racerShown = playerIndex;
  }

  // ---- Masthead comment ----

  function buildCommentPool(payload) {
    const cutoff = shiftIsoDate(todayInZone(), -HERO_WINDOW_DAYS);
    const all = [];
    Object.entries(payload.races).forEach(([raceName, entries]) => {
      const raceIndex = raceIndexFor(raceName);
      if (raceIndex === undefined) {
        return;
      }
      entries.forEach(([userId, text]) => {
        const playerIndex = playerIndexFor(userId);
        if (playerIndex === undefined) {
          return;
        }
        // A racer disqualified from the race never speaks for it in the masthead.
        const entry = participants.races[raceIndex].e.find((candidate) => candidate[0] === playerIndex);
        if (!entry || entry[2] !== DQ_STATUS) {
          all.push({ text, playerIndex, raceIndex });
        }
      });
    });
    // A quiet month widens the date window, never the length filter.
    const long = all.filter(({ text }) => text.length >= HERO_MIN_LENGTH);
    const recent = long.filter(({ raceIndex }) => participants.races[raceIndex].d >= cutoff);
    return recent.length >= HERO_MIN_POOL ? recent : long;
  }

  function heroBubble({ text, playerIndex, raceIndex }) {
    const race = participants.races[raceIndex];
    const entry = race.e.find((candidate) => candidate[0] === playerIndex);
    const shortText = text.length > HERO_MAX_LENGTH ? `${text.slice(0, HERO_MAX_LENGTH - 1).trimEnd()}…` : text;
    const context = [
      { text: playerName(playerIndex) },
      { text: modeLabel(modeName(race)) },
      { text: entry ? placeText(race, entry) : "DNF" },
      { text: UI.relativeDay(race.d), href: raceHash(raceIndex), tooltip: formatRaceDate(race.d) },
    ];
    return UI.speech(shortText, { playerIndex, size: "hero", context });
  }

  async function renderHero() {
    const host = document.getElementById("comment-hero");
    const payload = await UI.comments();
    if (!payload || !payload.races) {
      return;
    }
    const pool = buildCommentPool(payload);
    if (!pool.length) {
      return;
    }
    let current = null;

    function show() {
      let next = pool[Math.floor(Math.random() * pool.length)];
      while (pool.length > 1 && next === current) {
        next = pool[Math.floor(Math.random() * pool.length)];
      }
      current = next;
      const stage = element("div", "comment-hero__stage");
      stage.appendChild(heroBubble(current));
      const button = element("button", "comment-hero__refresh", "↻");
      button.type = "button";
      button.setAttribute("aria-label", "Another comment");
      button.addEventListener("click", show);
      stage.appendChild(button);
      host.replaceChildren(stage);
    }

    show();
  }

  // ---- Sidebar ----

  function sidebarSection(title) {
    const section = element("section", "feed-side");
    section.appendChild(element("h3", "feed-side__title", title));
    return section;
  }

  // `season` names the scope of the ranks in the tooltip; null is all time.
  function rankMovementNode(deltas, playerIndex, season) {
    const delta = deltas.get(playerIndex);
    if (delta === undefined) {
      return null;
    }
    const node =
      delta === "new"
        ? element("span", "trend trend--flat", "NEW")
        : element("span", delta > 0 ? "trend trend--up" : "trend trend--down", `${delta > 0 ? "▲" : "▼"}${Math.abs(delta)}`);
    bindTooltip(node, `${season === null ? "All-time" : seasonFullLabel(season)} rank, last 7 days`);
    return node;
  }

  // The current season's overall rank movement; all time when the data has no seasons.
  function sidebarRankDeltas() {
    return ratingRankDeltas(ALL_MODES, currentSeason());
  }

  function activeStreakTexts(playerIndex) {
    const streaks = participants.players[playerIndex].streaks;
    const texts = [];
    if (!streaks) {
      return texts;
    }
    const today = todayInZone();
    const daily = streaks.daily && streaks.daily.current;
    if (daily && daily[0] >= 2 && daily[2] >= shiftIsoDate(today, -1)) {
      texts.push(`${daily[0]}-day streak`);
    }
    const wins = streaks.win && streaks.win.current;
    if (wins && wins[0] >= 2 && participants.races[wins[2]].d >= daysAgoCutoff(RECENT_DAYS)) {
      texts.push(`${wins[0]} wins in a row`);
    }
    return texts;
  }

  // -1 for a racer with no race.
  function latestRaceIndex(playerIndex) {
    return (raceIndexesByPlayer[playerIndex] ?? []).at(-1) ?? -1;
  }

  function latestResultText(playerIndex) {
    const raceIndex = latestRaceIndex(playerIndex);
    if (raceIndex < 0) {
      return null;
    }
    const race = participants.races[raceIndex];
    const entry = race.e.find((candidate) => candidate[0] === playerIndex);
    return [placeText(race, entry), modeLabel(modeName(race)), UI.relativeDay(race.d)].join(" · ");
  }

  const CLAIM_PHRASES = {
    wins: (value, plus) => `${value}${plus} wins`,
    win_streak: (value, plus) => `${value}${plus} wins in a row`,
    podium_streak: (value, plus) => `${value}${plus} podiums in a row`,
    finish_streak: (value, plus) => `${value}${plus} finishes in a row`,
    races: (value, plus) => `${value}${plus} races`,
    daily: (value, plus) => `${value}${plus} race days in a row`,
    pbs: (value, plus) => `${value}${plus} personal bests`,
    opponents: (value, plus) => `${value}${plus} different opponents`,
    night: (value, plus) => `${value}${plus} finishes from midnight to 5 AM ET`,
    comeback: (value, plus) => `a comeback after ${value}${plus} days away`,
  };

  function racerCard(playerIndex, deltas) {
    const season = currentSeason();
    const card = UI.markRacers(element("div", "feed-racer"), [playerIndex]);
    card.appendChild(UI.avatar(playerIndex, 32));
    const body = element("div", "feed-racer__body");
    const head = element("div", "feed-racer__head");
    head.append(playerLink(playerIndex, "racer-link"), UI.followStar(playerIndex));
    const movement = rankMovementNode(deltas, playerIndex, season);
    if (movement) {
      head.appendChild(movement);
    }
    body.appendChild(head);
    const latest = latestResultText(playerIndex);
    if (latest) {
      const meta = element("p", "feed-racer__meta", latest);
      if (latestRaceIndex(playerIndex) >= firstNewIndex) {
        meta.prepend(newDot(latestRaceIndex(playerIndex)));
      }
      body.appendChild(meta);
    }
    const streaks = activeStreakTexts(playerIndex);
    if (streaks.length) {
      body.appendChild(element("p", "feed-racer__streak", streaks.join(" · ")));
    }
    card.appendChild(body);
    return card;
  }

  function renderYourRacers(host) {
    const section = sidebarSection("Your racers");
    // Whoever raced last comes first.
    const indexes = Following.ids()
      .map(playerIndexFor)
      .filter((index) => index !== undefined)
      .sort((a, b) => latestRaceIndex(b) - latestRaceIndex(a) || playerName(a).localeCompare(playerName(b)));
    if (!indexes.length) {
      section.appendChild(element("p", "feed-side__empty", "☆ Star a racer to follow them here."));
    } else {
      const deltas = sidebarRankDeltas();
      indexes.forEach((playerIndex) => section.appendChild(racerCard(playerIndex, deltas)));
    }
    host.replaceChildren(section);
  }

  // ---- Your card ----

  function dailyStreakSuffix(playerIndex) {
    const daily = participants.players[playerIndex].streaks?.daily?.current;
    if (!daily || daily[0] < 2) {
      return null;
    }
    const today = todayInZone();
    if (daily[2] === today) {
      return " · raced today ✓";
    }
    return daily[2] === shiftIsoDate(today, -1) ? " · race today to keep it" : null;
  }

  function youStandingText(player, me, season) {
    const rating = ratingFor(player, ALL_MODES, season);
    if (rating === null) {
      return season === null ? "Unrated" : `No races in ${seasonLabel(season)} yet`;
    }
    const rank = ratingRank(me, ALL_MODES, season);
    const parts = [`#${integerFormatter.format(rank)}`, integerFormatter.format(Math.round(rating.rating))];
    if (season !== null) {
      parts.push(seasonLabel(season));
    }
    if (rating.finishes < participants.rating.provisional_finishes) {
      parts.push("provisional");
    }
    return parts.join(" · ");
  }

  // The racer one rank step above the viewer: the largest rank number below theirs, name order on a tie.
  function nextRankLine(me, season) {
    const ranks = ratingRanks(ALL_MODES, season);
    const myRank = ranks.get(me);
    if (myRank === undefined) {
      return null;
    }
    const line = element("p", "feed-you__next");
    if (myRank === 1) {
      line.append(UI.crown("feed-you__crown"), document.createTextNode(season === null ? "You lead all time" : `You lead ${seasonLabel(season)}`));
      return line;
    }
    let target = null;
    ranks.forEach((rank, playerIndex) => {
      if (rank >= myRank) {
        return;
      }
      if (target === null || rank > target.rank || (rank === target.rank && playerName(playerIndex).localeCompare(playerName(target.playerIndex)) < 0)) {
        target = { rank, playerIndex };
      }
    });
    const mine = Math.round(ratingFor(participants.players[me], ALL_MODES, season).rating);
    const theirs = Math.round(ratingFor(participants.players[target.playerIndex], ALL_MODES, season).rating);
    const gap = Math.max(1, theirs - mine);
    line.append(
      document.createTextNode(`${integerFormatter.format(gap)} ${gap === 1 ? "point" : "points"} behind `),
      playerLink(target.playerIndex, "racer-link"),
      document.createTextNode(` for #${integerFormatter.format(target.rank)}`),
    );
    return line;
  }

  // The You card's place while nobody is set: which racer is the viewer? A pick is the racer page's "This is
  // me", and the ME_EVENT it fires puts the You card here instead.
  function inviteCard(host) {
    const section = sidebarSection("You");
    const card = element("div", "feed-you feed-you--invite");
    const chip = element("span", "feed-you__chip", "1P");
    chip.setAttribute("aria-hidden", "true");
    const picker = UI.racerPicker({
      id: "invite",
      className: "feed-you__picker",
      label: "Which racer are you?",
      labelClass: "feed-you__ask",
      listLabel: "Racers",
      placeholder: "Start typing a name",
      picked: () => null,
      candidates: (query) => (query ? UI.racerMatches(query) : []),
      onPick: (playerIndex) => {
        RacerExtras.toggleMe(playerIndex);
        host.querySelector(".feed-you__name")?.focus({ preventScroll: true });
      },
    });
    const visiting = element("button", "feed-you__visiting", "Just visiting");
    visiting.type = "button";
    visiting.addEventListener("click", () => {
      justVisiting = true;
      Store.set(VISITING_KEY, true);
      renderYouCard(host);
      // The button is gone, so focus carries on at the next stop in the sidebar.
      host.parentElement.querySelector('a[href]:not([tabindex="-1"]), button')?.focus({ preventScroll: true });
    });
    card.append(chip, element("p", "feed-you__pitch", "No Moon Pearl yet!"), picker.root, visiting);
    section.appendChild(card);
    return section;
  }

  // The first sidebar section: the viewer's standing, streak, next rank and closest badge, or the invite while
  // nobody is set. It fills its own host, so a racer change never re-renders the sidebar.
  function renderYouCard(host) {
    const me = meIndex();
    host.hidden = me === null && (justVisiting || Store.get(VISITING_KEY, false));
    host.replaceChildren();
    if (me === null) {
      if (!host.hidden) {
        host.appendChild(inviteCard(host));
      }
      return;
    }
    const player = participants.players[me];
    const season = currentSeason();
    const section = sidebarSection("You");
    const card = element("article", "feed-you");

    const face = element("a", "feed-you__face");
    face.href = playerHash(player.id, ALL_MODES);
    face.tabIndex = -1;
    face.setAttribute("aria-hidden", "true");
    face.appendChild(UI.avatar(me, 48));
    const head = element("div", "feed-you__head");
    head.appendChild(playerLink(me, "racer-link feed-you__name"));
    const movement = rankMovementNode(sidebarRankDeltas(), me, season);
    if (movement) {
      head.appendChild(movement);
    }
    const body = element("div", "feed-you__body");
    body.append(head, element("p", "feed-you__standing", youStandingText(player, me, season)));
    const hero = element("div", "feed-you__hero");
    hero.append(face, body);
    card.appendChild(hero);

    const streaks = activeStreakTexts(me);
    if (streaks.length) {
      const suffix = dailyStreakSuffix(me) ?? "";
      card.appendChild(element("p", "feed-you__streak", streaks.map((text) => (text.endsWith("-day streak") ? text + suffix : text)).join(" · ")));
    }
    const next = nextRankLine(me, season);
    if (next) {
      card.appendChild(next);
    }
    const upcoming = UI.nextBadge(player);
    if (upcoming) {
      const row = element("div", "feed-you__badge");
      row.append(
        UI.badge(upcoming.definition, { progress: upcoming.progress, compact: true, holder: me }),
        element("span", "feed-you__badge-text", `${upcoming.definition.label} · ${upcoming.progress} of ${upcoming.definition.target}`),
      );
      card.appendChild(row);
    }
    section.appendChild(card);
    host.appendChild(section);
  }

  // ---- Welcome-back celebration ----

  // The viewer's moments in the new races, as [text], best first: race-tag order, newest first within a kind.
  function celebrationMoments(me, afterIndex) {
    const found = [];
    for (let raceIndex = participants.races.length - 1; raceIndex >= Math.max(firstNewIndex, afterIndex + 1); raceIndex -= 1) {
      const race = participants.races[raceIndex];
      (race.t || []).forEach((tag) => {
        if (tag[1] !== me || !CELEBRATION_KINDS.includes(tag[0])) {
          return;
        }
        const text = celebrationText(tag, race);
        if (text) {
          found.push({ order: CELEBRATION_KINDS.indexOf(tag[0]), text });
        }
      });
    }
    // Array.sort is stable, so the newest-first order within a kind survives.
    return found.sort((a, b) => a.order - b.order).map((moment) => moment.text);
  }

  function celebrationText(tag, race) {
    const [kind, , a, b] = tag;
    const mode = modeLabel(modeName(race));
    const preset = race.p === null || race.p === undefined ? "preset" : participants.presets[race.p].n;
    switch (kind) {
      case "record":
        return `You got the ${mode} record! ${formatDuration(a)}`;
      case "preset_record":
        return `You got the ${preset} record! ${formatDuration(a)}`;
      case "season_record":
        return `You got the ${preset} season record! ${formatDuration(a)}`;
      case "first_win":
        return "You got your first win!";
      case "upset":
        return `Upset! You beat ${playerName(a)}.`;
      case "photo":
        return `Photo finish! You beat ${playerName(a)} by ${Number(b).toFixed(2)}s.`;
      case "pb":
        return `New ${mode} PB! ${formatDuration(a)}`;
      case "preset_pb":
        return `New ${preset} PB! ${formatDuration(a)}`;
      case "milestone":
        return `Your ${ordinal(a)} race!`;
      case "badge":
        return `You got the ${badgeDefinition(a).label} badge!`;
      default:
        return null;
    }
  }

  // One non-modal dialog for the viewer's best new moment. A reload repeats the session's "new" set, so the
  // stored newest race and featured date keep a moment from showing twice.
  function celebrate() {
    const me = meIndex();
    if (me === null || document.querySelector(".ui-dialog, .ui-badge-panel")) {
      return;
    }
    const stored = Store.get("celebrated", null) || {};
    const afterIndex = stored.race ? (raceIndexFor(stored.race) ?? -1) : -1;
    const moments = celebrationMoments(me, afterIndex);
    const today = todayInZone();
    const featured = featuredToday();
    const featuredNow = featured !== null && featured.playerIndex === me && stored.featured !== today;
    if (featuredNow) {
      moments.push("You're today's featured racer!");
    }
    if (!moments.length) {
      return;
    }
    const extra = moments.length - 1;
    UI.dialogBox(extra > 0 ? `${moments[0]} (+${extra} more)` : moments[0], { duration: CELEBRATION_MS });
    const newest = participants.races.length > firstNewIndex ? participants.races.at(-1).r : (stored.race ?? null);
    Store.set("celebrated", { race: newest, featured: featuredNow ? today : (stored.featured ?? null) });
  }

  // ---- Featured daily racer ----

  // Today's pick, chosen by the build (scripts/featured.py): null when the data names none.
  function featuredToday() {
    const today = todayInZone();
    const pick = participants.featured.find(([date]) => date === today);
    if (!pick) {
      return null;
    }
    const [, playerIndex, raceIndex, tagIndex, bio] = pick;
    return { playerIndex, raceIndex, tag: participants.races[raceIndex].t[tagIndex], bio };
  }

  // The highlight pill's label, short because the pill's colour already names the kind. A badge
  // says "badge", since many badge names ("Keys", "Rival") read as something else alone.
  function highlightLabel(tag, race) {
    switch (tag[0]) {
      case "badge":
        return `${badgeDefinition(tag[2]).label} badge`;
      case "first_win":
        return "First win";
      case "pb":
        return `${modeLabel(modeName(race))} PB`;
      case "preset_pb":
        return `${participants.presets[race.p].n} PB`;
      case "record":
        return `${modeLabel(modeName(race))} record`;
      case "preset_record":
        return `${participants.presets[race.p].n} record`;
      case "season_record":
        return `${participants.presets[race.p].n} season record`;
      case "upset":
        return "Upset win";
      case "photo":
        return "Photo finish";
      case "milestone":
        return `${ordinal(tag[2])} race`;
      default:
        return "Highlight";
    }
  }

  // The claim to fame, [kind, value, count] where count racers match or beat it, as the nodes of its line.
  function claimParts([kind, value, count]) {
    if (kind !== "badge") {
      const phrase = CLAIM_PHRASES[kind];
      return [document.createTextNode(count === 1
        ? `Ladder best: ${phrase(integerFormatter.format(value), "")}`
        : `1 of ${integerFormatter.format(count)} racers with ${phrase(integerFormatter.format(value), "+")}`)];
    }
    const definition = badgeDefinition(value);
    const button = element("button", "feed-spotlight__badge");
    button.type = "button";
    button.setAttribute("aria-haspopup", "dialog");
    const image = element("img");
    image.src = definition.still;
    image.alt = "";
    image.width = 16;
    image.height = 16;
    button.append(image, document.createTextNode(definition.label));
    bindTooltip(button, definition.description);
    button.addEventListener("click", () => UI.badgePanel(definition));
    return [
      document.createTextNode(count === 1 ? "The only racer with " : `1 of ${integerFormatter.format(count)} racers with `),
      button,
    ];
  }

  function joinWords(items) {
    return items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
  }

  function endedSeasons() {
    return participants.seasons.filter((season) => season.ended).map((season) => season.n);
  }

  // Every ended season the racer won, and the latest season they named.
  function championHonour(playerIndex) {
    const won = endedSeasons().filter((season) => seasonChampions(season).includes(playerIndex));
    if (!won.length) {
      return null;
    }
    const titles = won.length === 1 ? `Season ${won[0]} champion` : `Champion of Seasons ${joinWords(won)}`;
    const named = won.filter((season) => seasonNamers(season + 1).includes(playerIndex));
    const naming = named.length ? ` · named ${seasonTitle(named.at(-1) + 1).replace(/^The /, "the ")}` : "";
    return { text: titles + naming, tooltip: won.map((season) => seasonFullLabel(season)).join(", ") };
  }

  // Records held now: each named mode's record, and each preset's once the preset has the
  // races the presets table asks for. A run that holds its mode's record counts once, for the
  // mode, as a race carries only the wider record tag.
  function recordHonour(playerIndex) {
    const held = [];
    const modeRecordRaces = new Set();
    participants.records.modes.forEach(({ m, steps }) => {
      const current = steps.at(-1);
      if (current && current[1] === playerIndex && participants.modes[m] !== UNKNOWN_MODE) {
        held.push([modeLabel(participants.modes[m]), current[2]]);
        modeRecordRaces.add(current[0]);
      }
    });
    participants.presets.forEach((preset) => {
      const best = preset.best;
      if (best && best[0] === playerIndex && preset.races >= participants.preset_min_races && !modeRecordRaces.has(best[2])) {
        held.push([preset.n, best[1]]);
      }
    });
    if (!held.length) {
      return null;
    }
    if (held.length === 1) {
      return { text: `Holds the ${held[0][0]} record · ${formatDuration(held[0][1])}`, tooltip: null };
    }
    return {
      text: `Holds ${held.length} records`,
      tooltip: held.map(([name, seconds]) => `${name} ${formatDuration(seconds)}`).join(" · "),
    };
  }

  // The Hall of Fame award cards a racer can appear on, all time, in page order: whose each row is, and what
  // it says. `claim` names the claim-to-fame stat a card repeats, so a card never says the claim twice.
  function hallCards() {
    const records = participants.records;
    const streak = (kind, claim, unit, label) => ({
      card: `Streaks · ${label}`,
      claim,
      rows: records.streaks[kind].best,
      player: (row) => row[0],
      text: (row) => `${integerFormatter.format(row[1])} ${unit} in a row`,
    });
    return [
      { card: "Photo finishes", claim: null, rows: records.photo, player: (row) => row[1], text: (row) => `${row[3].toFixed(2)}s photo finish` },
      {
        card: `Biggest wins · ${participants.blowout_min_field}+ racers`,
        claim: null,
        rows: records.blowouts,
        player: (row) => row[1],
        text: (row) => `won by ${formatDuration(row[3])}`,
      },
      { card: "Biggest field won", claim: null, rows: records.big_field, player: (row) => row[1], text: (row) => `won a ${row[2]}-racer field` },
      { card: "Most races", claim: "races", rows: records.most_races, player: (row) => row[0], text: (row) => `${integerFormatter.format(row[1])} races` },
      streak("daily", "daily", "days", "Days in a row"),
      streak("win", "win_streak", "wins", "Wins in a row"),
      streak("podium", "podium_streak", "podiums", "Podiums in a row"),
      streak("finish", "finish_streak", "finishes", "Finishes in a row"),
    ];
  }

  // The racer's best spot in the top HALL_ROWS of an all-time Hall of Fame card; a tie goes to the card first on the page.
  function hallHonour(playerIndex, claim) {
    let best = null;
    hallCards().forEach(({ card, claim: repeats, rows, player, text }) => {
      if (claim && claim[0] === repeats) {
        return;
      }
      const position = rows.slice(0, HALL_ROWS).findIndex((row) => player(row) === playerIndex);
      if (position >= 0 && (best === null || position < best.position)) {
        best = { position, says: text(rows[position]), card };
      }
    });
    return best && { text: `#${best.position + 1} in the Hall of Fame · ${best.says}`, tooltip: `${best.card} · All time` };
  }

  // The best final overall rank in an ended season, when it is BEST_SEASON_SHOWN or better.
  // Among equal ranks, the latest season.
  function seasonFinishHonour(playerIndex) {
    let best = null;
    endedSeasons().forEach((season) => {
      const rank = ratingRank(playerIndex, ALL_MODES, season);
      if (rank !== undefined && rank <= BEST_SEASON_SHOWN && (best === null || rank <= best.rank)) {
        best = { rank, season };
      }
    });
    return best && { text: `Best season: ${ordinal(best.rank)} in Season ${best.season}`, tooltip: seasonFullLabel(best.season) };
  }

  // Up to MAX_HONOURS, best first. A champion's season titles stand in for their best season finish.
  function featuredHonours(playerIndex, claim) {
    const champion = championHonour(playerIndex);
    return [champion, recordHonour(playerIndex), hallHonour(playerIndex, claim), champion ? null : seasonFinishHonour(playerIndex)]
      .filter(Boolean)
      .slice(0, MAX_HONOURS);
  }

  function honourItem(parts, tooltip = null) {
    const item = element("li", "feed-spotlight__honour");
    const bullet = element("span", "feed-spotlight__bullet", "✦");
    bullet.setAttribute("aria-hidden", "true");
    const text = element("span", "feed-spotlight__honour-text");
    text.append(...parts);
    if (tooltip) {
      text.tabIndex = 0;
      bindTooltip(text, tooltip);
    }
    item.append(bullet, text);
    return item;
  }

  // The racer's rarest badges, ties in badge-table order as the claim breaks them, without the
  // badge their claim already shows. "+N" links to the rest on the racer page.
  function trophyShelf(playerIndex, claim) {
    const player = participants.players[playerIndex];
    const claimed = claim && claim[0] === "badge" ? claim[1] : null;
    const tableOrder = new Map(participants.badges.map((definition, index) => [definition.id, index]));
    const earned = Object.entries(player.badges)
      .filter(([badgeId]) => badgeId !== claimed)
      .sort(([a], [b]) => (badgeHolderCounts.get(a) ?? 0) - (badgeHolderCounts.get(b) ?? 0)
        || (tableOrder.get(a) ?? tableOrder.size) - (tableOrder.get(b) ?? tableOrder.size));
    if (!earned.length) {
      return null;
    }
    const shelf = element("div", "feed-spotlight__shelf");
    earned.slice(0, SHELF_BADGES).forEach(([badgeId, raceIndex]) => {
      shelf.appendChild(UI.badge(badgeDefinition(badgeId), {
        earnedRaceIndex: raceIndex,
        note: player.badge_notes?.[badgeId] ?? null,
        count: player.badge_counts[badgeId] ?? null,
        holder: playerIndex,
        compact: true,
      }));
    });
    const rest = earned.length - SHELF_BADGES;
    if (rest > 0) {
      const more = element("a", "feed-spotlight__more", `+${rest}`);
      more.href = playerHash(player.id, ALL_MODES);
      bindTooltip(more, `${rest} more ${rest === 1 ? "badge" : "badges"}`);
      shelf.appendChild(more);
    }
    return shelf;
  }

  // A small trading card in the colour of the highlight that earned the spot: --spot is that tag kind's --tag-* token.
  function spotlightCard({ playerIndex, raceIndex, tag, bio }) {
    const player = participants.players[playerIndex];
    const race = participants.races[raceIndex];
    const description = tagDescription(tag, race) ?? { kind: "badge", detail: null, rarity: "common" };
    const kind = TAG_KINDS.has(tag[0]) ? tag[0] : "badge";
    const card = UI.markRacers(element("article", "feed-spotlight"), [playerIndex]);
    card.style.setProperty("--spot", `var(--tag-${kind.replaceAll("_", "-")})`);

    // The face repeats the name link for the pointer only, so it adds no tab stop.
    const face = element("a", "feed-spotlight__face");
    face.href = playerHash(player.id, ALL_MODES);
    face.tabIndex = -1;
    face.setAttribute("aria-hidden", "true");
    face.append(UI.avatar(playerIndex, SPOTLIGHT_AVATAR_SIZE), element("span", "feed-spotlight__sparkle"));

    const head = element("div", "feed-spotlight__head");
    head.appendChild(playerLink(playerIndex, "racer-link feed-spotlight__name"));
    const movement = rankMovementNode(sidebarRankDeltas(), playerIndex, currentSeason());
    if (movement) {
      head.appendChild(movement);
    }
    head.appendChild(UI.followStar(playerIndex));

    const firstRace = participants.races[raceIndexesByPlayer[playerIndex][0]];
    const since = element("p", "feed-spotlight__since", `Racing since ${sinceFormatter.format(new Date(`${firstRace.d}T00:00:00Z`))}`);
    const streaks = activeStreakTexts(playerIndex);
    streaks.forEach((text) => {
      since.append(document.createTextNode(" · "), element("span", "feed-spotlight__streak", text));
    });

    const when = UI.raceLink(raceIndex, UI.relativeDay(race.d), "feed-spotlight__when");
    bindTooltip(when, formatRaceDate(race.d));
    const highlight = element("p", "feed-spotlight__highlight");
    highlight.append(UI.tag(description.kind, highlightLabel(tag, race), description.detail, description.rarity), when);

    const intro = element("div", "feed-spotlight__intro");
    intro.append(head, since, highlight);
    const hero = element("div", "feed-spotlight__hero");
    hero.append(face, intro);
    card.appendChild(hero);

    if (bio) {
      const quote = element("div", "feed-spotlight__bio");
      quote.appendChild(UI.speech(bio, { size: "compact" }));
      card.appendChild(quote);
    }

    const honours = element("ul", "feed-spotlight__honours");
    if (player.claim) {
      honours.appendChild(honourItem(claimParts(player.claim)));
    }
    featuredHonours(playerIndex, player.claim).forEach(({ text, tooltip }) => {
      honours.appendChild(honourItem([document.createTextNode(text)], tooltip));
    });
    if (honours.children.length) {
      card.appendChild(honours);
    }

    const shelf = trophyShelf(playerIndex, player.claim);
    if (shelf) {
      card.appendChild(shelf);
    }
    return card;
  }

  function renderFeatured(host) {
    const featured = featuredToday();
    if (!featured) {
      return;
    }
    const section = sidebarSection("Featured daily racer");
    section.appendChild(spotlightCard(featured));
    host.appendChild(section);
  }

  // One cycle's shuffle of the fact indexes. The cycle and index lead the hashed text,
  // so FNV-1a mixes them through the rest of it.
  function factShuffle(count, cycle) {
    const order = [...Array(count).keys()];
    return order.sort((a, b) => fnv1a(`${cycle} ${a} ${FACT_SEED}`) - fnv1a(`${cycle} ${b} ${FACT_SEED}`) || a - b);
  }

  // Every fact shows once in each cycle of facts.length days, in an order reshuffled every cycle.
  // A shown fact then stays away for FACT_REPEAT_DAYS days: the facts that closed the previous
  // cycle move to the back of this cycle's first 2 × away slots, so none can open it. Only those
  // slots move, so with 3 × away facts or more a cycle still closes as its plain shuffle does,
  // and no past day needs remembering.
  function factOfTheDay(facts) {
    const day = dayNumber(todayInZone());
    const cycle = Math.floor(day / facts.length);
    const away = Math.min(FACT_REPEAT_DAYS, Math.floor(facts.length / 3));
    const closing = new Set(factShuffle(facts.length, cycle - 1).slice(facts.length - away));
    const order = factShuffle(facts.length, cycle);
    const head = order.slice(0, 2 * away);
    const settled = [
      ...head.filter((index) => !closing.has(index)),
      ...head.filter((index) => closing.has(index)),
      ...order.slice(2 * away),
    ];
    return facts[settled[day % facts.length]];
  }

  function renderFact(host) {
    const facts = participants.facts || [];
    if (!facts.length) {
      return;
    }
    const [before, headline, after] = factOfTheDay(facts);
    const section = sidebarSection("Fact of the day");
    const paragraph = element("p", "feed-fact");
    paragraph.append(
      document.createTextNode(before),
      element("span", "feed-fact__number", headline),
      document.createTextNode(after),
    );
    section.appendChild(paragraph);
    host.appendChild(section);
  }

  function latestUnlocks() {
    const unlocks = [];
    const races = participants.races;
    for (let raceIndex = races.length - 1; raceIndex >= 0 && unlocks.length < NEW_BADGE_LIMIT; raceIndex -= 1) {
      (races[raceIndex].t || []).forEach((tag) => {
        if (tag[0] === "badge") {
          unlocks.push({ playerIndex: tag[1], badgeId: tag[2], raceIndex });
        } else if (tag[0] === "first_win") {
          unlocks.push({ playerIndex: tag[1], badgeId: "first_blood", raceIndex });
        }
      });
    }
    return unlocks.slice(0, NEW_BADGE_LIMIT);
  }

  function renderNewBadges(host) {
    const unlocks = latestUnlocks();
    if (!unlocks.length) {
      return;
    }
    const section = sidebarSection("Latest badges");
    const grid = element("div", "feed-badges");
    unlocks.forEach(({ playerIndex, badgeId, raceIndex }) => {
      const cell = UI.markRacers(element("div", "feed-badges__item"), [playerIndex]);
      const holder = participants.players[playerIndex];
      const note = holder.badge_notes?.[badgeId] ?? null;
      const count = holder.badge_counts[badgeId] ?? null;
      cell.append(UI.badge(badgeDefinition(badgeId), { earnedRaceIndex: raceIndex, note, count, holder: playerIndex }), playerLink(playerIndex, "racer-link"));
      grid.appendChild(cell);
    });
    section.appendChild(grid);
    host.appendChild(section);
  }

  // avatar_changes is newest first: [playerIndex, Eastern date the archive first saw the avatar].
  function renderLatestAvatars(host) {
    const changes = (participants.avatar_changes || []).slice(0, NEW_AVATAR_LIMIT);
    if (!changes.length) {
      return;
    }
    const section = sidebarSection("Latest avatars");
    const grid = element("div", "feed-avatars");
    changes.forEach(([playerIndex, isoDate]) => {
      const cell = UI.markRacers(element("div", "feed-avatars__item"), [playerIndex]);
      const when = element("span", "feed-avatars__when", UI.relativeDay(isoDate));
      when.tabIndex = 0;
      bindTooltip(when, `First seen ${formatRaceDate(isoDate)}`);
      cell.append(UI.avatar(playerIndex, NEW_AVATAR_SIZE), playerLink(playerIndex, "racer-link"), when);
      grid.appendChild(cell);
    });
    section.appendChild(grid);
    host.appendChild(section);
  }

  function renderSidebar() {
    const sidebar = document.getElementById("updates-sidebar-body");
    const youHost = element("div", "feed-side-you");
    sidebar.appendChild(youHost);
    renderYouCard(youHost);
    document.addEventListener(ME_EVENT, () => renderYouCard(youHost));
    renderFeatured(sidebar);
    const racersHost = element("div", "feed-side-racers");
    sidebar.appendChild(racersHost);
    renderFact(sidebar);
    renderNewBadges(sidebar);
    renderLatestAvatars(sidebar);
    const rerender = () => renderYourRacers(racersHost);
    rerender();
    document.addEventListener(FOLLOWING_EVENT, rerender);
  }

  // The toggle only shows below the sidebar breakpoint in feed.css, which also ignores
  // the open class on wide screens, so this never needs to know the viewport width.
  function bindSidebarToggle() {
    const layout = document.getElementById("updates-layout");
    const toggle = document.getElementById("updates-sidebar-toggle");
    function setOpen(open) {
      layout.classList.toggle("updates-layout--open", open);
      toggle.setAttribute("aria-expanded", String(open));
    }
    setOpen(Store.get(SIDEBAR_KEY, false));
    toggle.addEventListener("click", () => {
      const open = !layout.classList.contains("updates-layout--open");
      setOpen(open);
      Store.set(SIDEBAR_KEY, open);
    });
  }

  function init() {
    if (started) {
      return;
    }
    started = true;
    document.getElementById("updates").hidden = false;
    firstNewIndex = findFirstNewIndex(resolveBaseline());
    renderNewSummary();
    renderFeed();
    renderSidebar();
    bindSidebarToggle();
    renderHero();
    document.addEventListener(ME_EVENT, refillYouChips);
    setTimeout(celebrate, CELEBRATION_DELAY_MS);
  }

  // placePill and resultTime are shared with Inspect race, which calls them only while it renders.
  return { init, racerResults, placePill, resultTime };
})();
