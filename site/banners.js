const TopRated = (() => {
  const AVATAR_SIZE = 36;
  const MAX_AVATARS = 3;
  const MAX_NAMED = 2;
  const RUNNER_UPS = 5;
  const RUNNER_UP_AVATAR_SIZE = 20;

  let started = false;

  // Tied leaders are already in the main stack, so rank 1 is excluded. Ties break by player index, which is name order.
  function runnersUpFor(modeId, season) {
    return [...ratingRanks(modeId, season)]
      .filter(([, rank]) => rank > 1)
      .sort((a, b) => a[1] - b[1] || a[0] - b[0])
      .slice(0, RUNNER_UPS)
      .map(([playerIndex, rank]) => ({ playerIndex, rank }));
  }

  function runnersUpStrip(modeId, season) {
    const runnersUp = runnersUpFor(modeId, season);
    if (runnersUp.length === 0) {
      return null;
    }
    const strip = element("div", "top-rated__runners-up");
    for (const { playerIndex, rank } of runnersUp) {
      const player = participants.players[playerIndex];
      const text = `#${rank} ${player.name} · ${ratingFor(player, modeId, season).rating}`;
      const link = element("a", "top-rated__runner-up");
      link.href = playerHash(player.id, modeId);
      link.setAttribute("aria-label", text);
      link.append(UI.avatar(playerIndex, RUNNER_UP_AVATAR_SIZE));
      UI.markRacers(link, [playerIndex]);
      bindTooltip(link, text);
      strip.append(link);
    }
    return strip;
  }

  function namesLine(leaders, modeId) {
    const names = element("span", "top-rated__names");
    leaders.slice(0, MAX_NAMED).forEach((playerIndex, position) => {
      if (position > 0) {
        names.append(document.createTextNode(" & "));
      }
      names.append(UI.racerLink(playerIndex, modeId));
    });
    const rest = leaders.slice(MAX_NAMED);
    if (rest.length > 0) {
      const more = element("span", "top-rated__more", ` +${rest.length}`);
      bindTooltip(more, rest.map((playerIndex) => participants.players[playerIndex].name).join(", "));
      names.append(more);
    }
    return names;
  }

  function tile(modeId, leaders, season) {
    const overall = modeId === ALL_MODES;
    const item = element("li", overall ? "top-rated__tile top-rated__tile--overall" : "top-rated__tile");
    item.style.setProperty("--tile-color", overall ? "var(--gold)" : modeColor(modeId));

    const avatars = element("span", "top-rated__avatars");
    leaders.slice(0, MAX_AVATARS).forEach((playerIndex) => {
      avatars.append(UI.markRacers(UI.avatar(playerIndex, AVATAR_SIZE), [playerIndex]));
    });
    avatars.append(UI.crown("top-rated__crown"));

    const text = element("div", "top-rated__text");
    text.append(
      element("span", "top-rated__label", overall ? "Overall" : modeLabel(modeId)),
      namesLine(leaders, modeId),
      element("span", "top-rated__rating", String(ratingFor(participants.players[leaders[0]], modeId, season).rating)),
    );

    item.append(avatars, text);
    const runnersUp = runnersUpStrip(modeId, season);
    if (runnersUp) {
      item.append(runnersUp);
    }
    return item;
  }

  // One tile per category with someone rated in the season (null: all time).
  function render(season) {
    const tiles = [];
    for (const modeId of ratingCategories()) {
      const leaders = ratingLeaders(modeId, season);
      if (leaders.length > 0) {
        tiles.push(tile(modeId, leaders, season));
      }
    }
    document.getElementById("top-rated-list").replaceChildren(...tiles);
    return tiles.length;
  }

  function init() {
    if (started) {
      return;
    }
    started = true;

    const season = currentSeason();
    if (season !== null) {
      const toggle = document.getElementById("top-rated-period");
      UI.renderToggleGroup(toggle, UI.seasonPeriodChoices(season), false, (allTime) => render(allTime ? null : season));
      toggle.hidden = false;
    }
    if (render(season) === 0) {
      return;
    }
    document.getElementById("top-rated-title").prepend(UI.crown("top-rated__crown top-rated__crown--title"));
    document.getElementById("top-rated").hidden = false;
  }

  return { init };
})();

const Upcoming = (() => {
  const SHOWN = 6;
  const SOON_SECONDS = 3600;
  // racetime.gg opens a ladder race's room this long before its start.
  const ROOM_OPENS_SECONDS = 1800;
  const REFRESH_MS = 60_000;
  // Built on first use: viewerTimeZone lives in leaderboard.js, which loads after this script.
  let whenFormatter = null;
  let zoneFormatter = null;
  let started = false;

  // "25 min", "3 h 20 min", "2 d 4 h" from whole minutes.
  function span(minutes) {
    if (minutes < 60) {
      return `${minutes} min`;
    }
    const hours = Math.floor(minutes / 60);
    if (hours < 24) {
      return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
    }
    return hours % 24 ? `${Math.floor(hours / 24)} d ${hours % 24} h` : `${Math.floor(hours / 24)} d`;
  }

  // Rounded up, so a slot never reads as started early.
  function startsIn(seconds) {
    return `in ${span(Math.max(1, Math.ceil(seconds / 60)))}`;
  }

  // Rounded down, so a slot never reads as older than it is.
  function startedAgo(seconds) {
    return `${span(Math.max(1, Math.floor(seconds / 60)))} ago`;
  }

  // The zone's short name at that moment, such as "EST" or "GMT+1".
  function zoneName(date) {
    zoneFormatter ??= new Intl.DateTimeFormat("en-US", { timeZone: viewerTimeZone(), timeZoneName: "short" });
    return zoneFormatter.formatToParts(date).find((part) => part.type === "timeZoneName")?.value ?? "";
  }

  // Only a champion season is "the Season of the …"; any other reads as its label.
  function title(season) {
    const name = seasonName(season);
    return name?.kind === "champion"
      ? `Upcoming races in the Season of the ${name.text}`
      : `Upcoming races in ${seasonLabel(season)}`;
  }

  // The slots still to start, all from the season of the next one, and the latest slot of that
  // season that has started, or null.
  function stripSlots(now) {
    const ahead = participants.upcoming.filter(([time]) => time * 1000 > now);
    if (ahead.length === 0 || ahead[0][3] === null) {
      return { season: null, latest: null, slots: [] };
    }
    const season = ahead[0][3];
    const latest = participants.upcoming.filter(([time, , , slotSeason]) => time * 1000 <= now && slotSeason === season).at(-1);
    return { season, latest: latest ?? null, slots: ahead.filter((slot) => slot[3] === season).slice(0, SHOWN) };
  }

  // The way into the race: the ladder's page on racetime.gg, which lists its open rooms. No tooltip, as the
  // strip's next redraw would strand an open one.
  function roomLink(time, modeName) {
    const link = element("a", "upcoming__in upcoming__in--soon upcoming__room", "Room open");
    link.href = RACE_ROOT + RACE_PREFIX.slice(0, -1);
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.dataset.slot = String(time);
    link.setAttribute("aria-label", `Room open for ${modeName}, on racetime.gg`);
    return link;
  }

  function countdownNode(time, seconds, modeName) {
    if (seconds <= 0) {
      return element("span", "upcoming__in", startedAgo(-seconds));
    }
    if (seconds <= ROOM_OPENS_SECONDS) {
      return roomLink(time, modeName);
    }
    return element("span", seconds < SOON_SECONDS ? "upcoming__in upcoming__in--soon" : "upcoming__in", startsIn(seconds));
  }

  // The title names the zone once; a slot names its own only when it differs, across a daylight-saving change.
  function slotItem([time, modeName, modeIndex], now, titleZone) {
    whenFormatter ??= new Intl.DateTimeFormat("en-US", {
      weekday: "short",
      hour: "numeric",
      minute: "2-digit",
      timeZone: viewerTimeZone(),
    });
    const start = new Date(time * 1000);
    const zone = zoneName(start);
    const seconds = time - now / 1000;
    const item = element("li", seconds <= 0 ? "upcoming__slot upcoming__slot--started" : "upcoming__slot");
    const when = element("time", "upcoming__when", zone === titleZone ? whenFormatter.format(start) : `${whenFormatter.format(start)} ${zone}`);
    when.dateTime = start.toISOString();
    item.append(when, countdownNode(time, seconds, modeName));
    const mode = element("span", "upcoming__mode");
    const dot = modeIndex === null ? element("span", "ui-mode-dot ui-mode-dot--none") : UI.modeDot(participants.modes[modeIndex]);
    dot.setAttribute("aria-hidden", "true");
    mode.append(dot, element("span", "upcoming__mode-name", modeName));
    item.appendChild(mode);
    return item;
  }

  function render() {
    const now = Date.now();
    const { season, latest, slots } = stripSlots(now);
    const section = document.getElementById("upcoming");
    section.hidden = slots.length === 0;
    if (slots.length === 0) {
      return;
    }
    const titleZone = zoneName(new Date(slots[0][0] * 1000));
    document.getElementById("upcoming-title").replaceChildren(title(season), element("span", "upcoming__zone", ` · ${titleZone}`));
    const shown = latest ? [latest, ...slots] : slots;
    const list = document.getElementById("upcoming-list");
    const focusedSlot = list.contains(document.activeElement) ? document.activeElement.dataset.slot : null;
    list.replaceChildren(...shown.map((slot) => slotItem(slot, now, titleZone)));
    // The redraw replaced a focused room link; its successor takes the focus back while the room is open.
    if (focusedSlot) {
      list.querySelector(`[data-slot="${focusedSlot}"]`)?.focus({ preventScroll: true });
    }
  }

  // Redrawn every minute, so the countdowns tick and a slot that starts becomes the started one.
  function init() {
    if (started) {
      return;
    }
    started = true;
    render();
    window.setInterval(render, REFRESH_MS);
  }

  return { init };
})();
