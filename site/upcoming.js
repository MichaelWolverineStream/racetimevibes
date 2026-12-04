const Upcoming = (() => {
  const SHOWN = 6;
  const SOON_SECONDS = 3600;
  const REFRESH_MS = 60_000;
  // Built on first use: viewerTimeZone lives in leaderboard.js, which loads after this script.
  let whenFormatter = null;
  let zoneFormatter = null;
  let started = false;

  function element(tag, className, text = null) {
    const node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== null) {
      node.textContent = text;
    }
    return node;
  }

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
    const hasStarted = seconds <= 0;
    const item = element("li", hasStarted ? "upcoming__slot upcoming__slot--started" : "upcoming__slot");
    const when = element("time", "upcoming__when", zone === titleZone ? whenFormatter.format(start) : `${whenFormatter.format(start)} ${zone}`);
    when.dateTime = start.toISOString();
    const countdown = hasStarted
      ? element("span", "upcoming__in", startedAgo(-seconds))
      : element("span", seconds < SOON_SECONDS ? "upcoming__in upcoming__in--soon" : "upcoming__in", startsIn(seconds));
    item.append(when, countdown);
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
    document.getElementById("upcoming-list").replaceChildren(...shown.map((slot) => slotItem(slot, now, titleZone)));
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
