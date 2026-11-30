// Inspect race (docs/dashboard.md › Inspect race): one race on a page of its own. The page reads, top to bottom,
// which race it was, how it finished, why it mattered, what it did to the standings and what the racers said.
// Like Face Off, everything is derived here from participants.json and comments.json; the build publishes
// only races[].b, the badges earned again in each race, for it.
const Inspect = (() => {
  const STORIES_SHOWN = 5;
  // Head-to-head lines among the first STORIES_SHOWN, so one big field can't fill the story with rivalries.
  const PAIR_STORIES_SHOWN = 2;
  // Lines naming any one racer but the winner among the first STORIES_SHOWN, so a favourite's bad day isn't
  // the whole story.
  const RACER_STORIES_SHOWN = 2;
  // Lines naming the winner among the first STORIES_SHOWN besides their winner, record and #1 lines, so their
  // streaks and doubles can't fill the story either.
  const WINNER_STORIES_SHOWN = 2;
  const WINNER_HEADLINES = new Set(["winner", "record", "top"]);
  const RIVAL_MIN_LOSSES = 5;
  const PRESET_RIVAL_MIN_LOSSES = 3;
  const RUN_MIN = 6;
  const CLIMB_MIN = 4;
  const CLIMBERS = 2;
  const CLOSE_GAP_SECONDS = 5;
  const PRESET_TIME_TOP = 10;
  const SEASON_TIME_TOP = 3;
  const TIME_STORIES = 2;
  const TOP_TEN = 10;
  const WIN_MILESTONES = new Set([10, 25, 50, 100, 250, 500]);
  const MODE_DEBUT_MIN_RACES = 10;
  const COMEBACK_DAYS = 30;
  const BIG_FIELD_MIN = 8;
  const BIG_FIELD_EARLIER_RACES = 5;
  const SMALL_FIELD = 3;
  const PB_MERGE_MIN = 3;
  const LOBBY_RANK_MIN_FIELD = 4;
  const STREAK_MIN = 3;
  const STREAK_ENDS = 2;
  const DAY_WINS_MIN = 2;
  const CAREER_HIGH_MIN_RACES = 25;
  const CAREER_HIGH_GAP_DAYS = 60;
  const TOUGH_SEED_MIN_FIELD = 4;
  // A preset's 25th and 50th races are milestones, and every 100th after.
  const PRESET_MILESTONES = [25, 50];
  const PRESET_MILESTONE_STEP = 100;
  const PRESET_RUN_MIN = 2;
  const MARGIN_EARLIER_RACES = 10;
  const STATUS_DQ = 2;
  const DAY_MS = 86400000;
  // The finish line: every timed finisher is an avatar, the places that earn a medal ringed in its colour.
  // Neighbours may overlap sideways by MARKER_OVERLAP of their combined half-widths, like a face pile, and are
  // stacked upward where they would overlap more. JS alone sizes the markers, so CSS holds no copy of these.
  const MARKER_AVATAR = 24;
  const MARKER_PLAIN = 20;
  const MARKER_OVERLAP = 0.4;
  const MARKER_GAP = 2;
  const STRIP_PADDING = 16;
  const STRIP_MAX_LIFT = 88;
  const STRIP_MIN_WIDTH = 240;
  // Below this many timed finishes the line says nothing the story doesn't.
  const STRIP_MIN_FINISHES = 3;
  // Markers sit this far above the track's bottom edge, clear of the line drawn there.
  const LINE_CLEARANCE = 5;
  const RESULT_AVATAR = 24;

  // Story kinds in the order they are told; within a kind, the bigger moment first.
  const STORY_ORDER = [
    "winner",
    "record",
    "margin",
    "top",
    "streak",
    "streak_end",
    "rival_first",
    "rival_run",
    "rival_preset",
    "close",
    "climb",
    "tough_seed",
    "time",
    "gain",
    "top_ten",
    "career_high",
    "day",
    "win_milestone",
    "mode_first",
    "milestone",
    "first_podium",
    "debut",
    "mode_debut",
    "comeback",
    "pb",
    "big_field",
    "preset_marker",
    "preset_run",
    "h2h",
  ];
  const PAIR_KINDS = new Set(["rival_first", "rival_run", "rival_preset"]);

  const dateFormatter = new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
  const datedYearFormatter = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });

  // The Points and Rank track the results show: the race's season or all time, overall or the race's mode.
  // It holds from race to race until the page is reloaded.
  const trackState = { season: true, mode: false };
  // Bumped by every render and by hide, so comments that arrive late never fill a page that moved on.
  let renderToken = 0;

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

  function playerLink(playerIndex) {
    const player = participants.players[playerIndex];
    const link = element("a", "racer-link", player.name);
    link.href = playerHash(player.id, ALL_MODES);
    return link;
  }

  // "42 s", "28:29" or "1:23:11": a gap reads as short as it can.
  function gapText(seconds) {
    const total = Math.round(seconds);
    if (total < 60) {
      return `${total} s`;
    }
    if (total < 3600) {
      return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
    }
    return formatDuration(total);
  }

  function signed(value) {
    const rounded = Math.round(value);
    return rounded === 0 ? "±0" : `${rounded > 0 ? "+" : "−"}${Math.abs(rounded)}`;
  }

  function presetName(race) {
    return race.p === null || race.p === undefined ? null : participants.presets[race.p].n;
  }

  function daysBetween(fromIso, toIso) {
    return Math.round((Date.parse(`${toIso}T00:00:00Z`) - Date.parse(`${fromIso}T00:00:00Z`)) / DAY_MS);
  }

  // ---- What the page knows about the race ----

  function raceContext(raceIndex) {
    const race = participants.races[raceIndex];
    const entries = race.e.map((entry, entryIndex) => ({
      entry,
      entryIndex,
      player: entry[0],
      place: entry[1],
      status: entry[2],
      seconds: entry[3],
      finished: isFinisher(entry),
    }));
    const finishers = entries.filter((item) => item.finished).sort((a, b) => a.place - b.place);
    // An anonymous entrant counts in the field, but their result isn't published, so only identified entrants
    // count as not finishing.
    const unfinished = entries.length - finishers.length;
    // Lobby ranks rank the entrants by their overall rating just before the race, ties sharing a rank.
    const lobbyRanks = competitionRanks(new Map(entries.map((item) => [item.player, ratingBefore(raceIndex, item.entryIndex, 4)])));
    // The races on this race's preset through this one, oldest first; none without a preset.
    const presetRaces = [];
    if (race.p !== null && race.p !== undefined) {
      for (let index = 0; index <= raceIndex; index += 1) {
        if (participants.races[index].p === race.p) {
          presetRaces.push(index);
        }
      }
    }
    return {
      race,
      raceIndex,
      mode: participants.modes[race.m],
      preset: presetName(race),
      entries,
      finishers,
      unfinished,
      timed: finishers.filter((item) => item.seconds !== null),
      winner: finishers.find((item) => item.place === 1) ?? null,
      lobbyRanks,
      presetRaces,
      ranks: new Map(),
    };
  }

  // The racer's entry in a race, or undefined when they weren't in it.
  function entryOf(raceIndex, player) {
    return participants.races[raceIndex].e.find((entry) => entry[0] === player);
  }

  function isWin(entry) {
    return entry !== undefined && isFinisher(entry) && entry[1] === 1;
  }

  // The racer's races before this one, oldest first.
  function earlierRaces(context, player) {
    const own = raceIndexesByPlayer[player];
    return own.slice(0, own.indexOf(context.raceIndex));
  }

  // The racer's run of wins just before this race, in their own race sequence across all modes: any other
  // result, a DNF or DQ included, breaks it.
  function winRunBefore(context, player) {
    const earlier = earlierRaces(context, player);
    let run = 0;
    while (run < earlier.length && isWin(entryOf(earlier[earlier.length - 1 - run], player))) {
      run += 1;
    }
    return run;
  }

  // A regular's first race in this race's mode: at least MODE_DEBUT_MIN_RACES earlier races, none in it.
  function isModeDebut(earlier, race) {
    return earlier.length >= MODE_DEBUT_MIN_RACES && !earlier.some((index) => participants.races[index].m === race.m);
  }

  // The gap from 1st to 2nd when both are timed, as the Blowouts board measures it; null otherwise.
  function winningMargin(race) {
    const first = race.e.find((entry) => isWin(entry) && entry[3] !== null);
    const second = race.e.find((entry) => isFinisher(entry) && entry[1] === 2 && entry[3] !== null);
    return first && second ? second[3] - first[3] : null;
  }

  // Ranks just before and just after the race in one track, computed once per track and render.
  function trackRanks(context, modeId, season) {
    const key = `${season ?? "all"}|${modeId}`;
    if (!context.ranks.has(key)) {
      context.ranks.set(key, {
        before: ratingRanksAtRace(modeId, context.raceIndex, season, { inclusive: false }),
        after: ratingRanksAtRace(modeId, context.raceIndex, season, { inclusive: true }),
      });
    }
    return context.ranks.get(key);
  }

  function currentTrack(context) {
    const season = trackState.season && context.race.s !== undefined ? context.race.s : null;
    const modeId = trackState.mode ? context.mode : ALL_MODES;
    return { season, modeId, field: (season === null ? 4 : 6) + (modeId === ALL_MODES ? 0 : 1) };
  }

  function trackLabel({ season, modeId }) {
    return `${season === null ? "All time" : seasonLabel(season)} · ${modeId === ALL_MODES ? "Overall" : modeLabel(modeId)}`;
  }

  // ---- The story ----

  const P = (player) => ({ player });
  const N = (num) => ({ num });

  function story(kind, weight, parts) {
    return { kind, weight, parts, players: parts.filter((part) => part && part.player !== undefined).map((part) => part.player) };
  }

  function tagsOf(race, kinds) {
    return (race.t || []).filter((tag) => kinds.includes(tag[0]));
  }

  // The race's winner, merged with the moment their win was: an upset, a photo finish, a first win.
  function winnerStory(context) {
    const { race, winner, finishers, lobbyRanks } = context;
    if (!winner) {
      return story("winner", 0, ["Nobody finished this one"]);
    }
    const [upset] = tagsOf(race, ["upset"]);
    const [photo] = tagsOf(race, ["photo"]);
    const firstWin = tagsOf(race, ["first_win"]).length > 0;
    let parts;
    if (upset) {
      parts = ["Upset! ", P(winner.player), " won with a ", N(`${Math.round(upset[3])}%`), " chance against ", P(upset[2])];
    } else if (photo) {
      parts = ["Photo finish! ", P(winner.player), " edged ", P(photo[2]), " by ", N(`${Number(photo[3]).toFixed(2)} s`)];
    } else {
      const runnerUp = finishers.find((item) => item.place === 2);
      parts = [P(winner.player)];
      if (race.n === 1) {
        parts.push(" raced alone");
      } else if (!runnerUp) {
        parts.push(" was the only finisher");
      } else if (runnerUp.seconds !== null && winner.seconds !== null) {
        parts.push(" won by ", N(gapText(runnerUp.seconds - winner.seconds)));
      } else {
        parts.push(" won");
      }
      const lobbyRank = lobbyRanks.get(winner.player);
      if (lobbyRank > 1 && race.n >= LOBBY_RANK_MIN_FIELD) {
        parts.push(", from lobby rank ", N(String(lobbyRank)));
      }
    }
    if (firstWin) {
      parts.push(", their first ladder win!");
    }
    return story("winner", 0, parts);
  }

  function recordStories(context) {
    const { race, mode, preset } = context;
    return tagsOf(race, ["record", "preset_record", "season_record"]).map(([kind, player, seconds, previous]) => {
      const scope = kind === "record" ? modeLabel(mode) : preset;
      const parts = [P(player), " set the ", scope, " record"];
      if (kind === "season_record") {
        parts.push(" for ", seasonLabel(race.s));
      }
      parts.push(": ", N(formatDuration(seconds)));
      if (previous !== null && previous !== undefined) {
        parts.push(", ", gapText(previous - seconds), " under the old one");
      }
      return story("record", kind === "record" ? 3 : kind === "preset_record" ? 2 : 1, parts);
    });
  }

  // #1 and the top 10, in the race's season overall, and #1 all time.
  function standingStories(context) {
    const stories = [];
    const { race, entries } = context;
    const scopes = race.s === undefined ? [null] : [race.s, null];
    scopes.forEach((season) => {
      const { before, after } = trackRanks(context, ALL_MODES, season);
      entries.forEach(({ player }) => {
        const rank = after.get(player);
        const previous = before.get(player);
        if (rank === 1 && previous !== 1) {
          stories.push(story("top", season === null ? 2 : 1, [P(player), " took ", N("#1"), season === null ? " all time" : ` in ${seasonLabel(season)}`]));
        } else if (season === scopes[0] && rank <= TOP_TEN && (previous === undefined || previous > TOP_TEN)) {
          const where = season === null ? "the all-time top 10" : `the ${seasonLabel(season)} top 10`;
          stories.push(story("top_ten", TOP_TEN - rank, [P(player), " broke into ", where, ", at ", N(`#${rank}`)]));
        }
      });
    });
    return stories;
  }

  // a's decided outcomes against b in their races together before this one, oldest first; one preset only
  // when presetIndex is given.
  function pairHistory(a, b, raceIndex, presetIndex = undefined) {
    return pairRecord(a, b)
      .shared.filter((index) => index < raceIndex && (presetIndex === undefined || participants.races[index].p === presetIndex))
      .map((index) => {
        const race = participants.races[index];
        return compareEntries(
          race.e.find((entry) => entry[0] === a),
          race.e.find((entry) => entry[0] === b),
        );
      })
      .filter((outcome) => outcome !== 0);
  }

  // Rivalries that turned: a first win over someone, a long losing run ended, a first win on this preset.
  // Only between two finishers, so a win never rests on the other racer's DNF.
  function rivalStories(context) {
    const stories = [];
    const { race, raceIndex, finishers, preset } = context;
    finishers.forEach((winner, index) => {
      finishers.slice(index + 1).forEach((loser) => {
        if (loser.place === winner.place) {
          return;
        }
        const history = pairHistory(winner.player, loser.player, raceIndex);
        const wins = history.filter((outcome) => outcome > 0).length;
        const losses = history.length - wins;
        if (wins === 0 && losses >= RIVAL_MIN_LOSSES) {
          stories.push(story("rival_first", losses, [P(winner.player), " finally beat ", P(loser.player), ", after ", N(String(losses)), " losses"]));
          return;
        }
        let run = 0;
        while (run < history.length && history[history.length - 1 - run] < 0) {
          run += 1;
        }
        if (wins > 0 && run >= RUN_MIN) {
          stories.push(story("rival_run", run, [P(winner.player), " beat ", P(loser.player), " for the first time in ", N(String(run)), " races"]));
          return;
        }
        if (race.p === null || race.p === undefined) {
          return;
        }
        const there = pairHistory(winner.player, loser.player, raceIndex, race.p);
        const winsThere = there.filter((outcome) => outcome > 0).length;
        const lossesThere = there.length - winsThere;
        if (winsThere === 0 && lossesThere >= PRESET_RIVAL_MIN_LOSSES) {
          stories.push(
            story("rival_preset", lossesThere, [
              P(winner.player),
              " beat ",
              P(loser.player),
              ` on ${preset} for the first time, after `,
              N(String(lossesThere)),
              " losses there",
            ]),
          );
        }
      });
    });
    return stories;
  }

  // Neighbours split by less than CLOSE_GAP_SECONDS below the winner; the winner's own photo finish is theirs.
  function closeStories(context) {
    const stories = [];
    const { timed } = context;
    timed.forEach((ahead, index) => {
      const behind = timed[index + 1];
      if (!behind || ahead.place < 2 || behind.place !== ahead.place + 1) {
        return;
      }
      const gap = behind.seconds - ahead.seconds;
      if (gap >= CLOSE_GAP_SECONDS) {
        return;
      }
      const parts =
        gap === 0
          ? [P(ahead.player), " beat ", P(behind.player), ` to ${ordinal(ahead.place)} in the `, N("same second")]
          : [P(ahead.player), " held off ", P(behind.player), ` for ${ordinal(ahead.place)} by `, N(gap === 1 ? "1 second" : `${gap} seconds`)];
      stories.push(story("close", CLOSE_GAP_SECONDS - gap, parts));
    });
    return stories;
  }

  // Finishers past 1st who beat their lobby rank by CLIMB_MIN places or more.
  function climbStories(context) {
    const { finishers, lobbyRanks } = context;
    const climb = (item) => lobbyRanks.get(item.player) - item.place;
    return finishers
      .filter((item) => item.place > 1 && climb(item) >= CLIMB_MIN)
      .sort((a, b) => climb(b) - climb(a))
      .slice(0, CLIMBERS)
      .map((item) =>
        story("climb", climb(item), [
          P(item.player),
          " climbed from lobby rank ",
          N(String(lobbyRanks.get(item.player))),
          " to ",
          N(ordinal(item.place)),
        ]),
      );
  }

  // A time among the preset's fastest yet: the all-time top 10, else the season's top 3. A record holder's
  // time is told by its record tag instead.
  function timeStories(context) {
    const { race, raceIndex, timed, preset } = context;
    if (race.p === null || race.p === undefined) {
      return [];
    }
    let presetRaces = 0;
    const allTime = [];
    const season = [];
    participants.races.slice(0, raceIndex + 1).forEach((other) => {
      if (other.p !== race.p) {
        return;
      }
      presetRaces += 1;
      other.e.forEach((entry) => {
        if (isFinisher(entry) && entry[3] !== null) {
          allTime.push(entry[3]);
          if (race.s !== undefined && other.s === race.s) {
            season.push(entry[3]);
          }
        }
      });
    });
    if (presetRaces < participants.preset_min_races) {
      return [];
    }
    const holders = new Set(tagsOf(race, ["record", "preset_record", "season_record"]).map((tag) => tag[1]));
    const rankAmong = (times, seconds) => 1 + times.filter((other) => other < seconds).length;
    const stories = [];
    timed.forEach(({ player, seconds }) => {
      if (holders.has(player)) {
        return;
      }
      const rank = rankAmong(allTime, seconds);
      if (rank >= 2 && rank <= PRESET_TIME_TOP) {
        stories.push(story("time", 100 - rank, [P(player), "’s ", formatDuration(seconds), " is the ", N(`${ordinal(rank)}-fastest`), ` ${preset} yet`]));
        return;
      }
      const seasonRank = race.s === undefined ? null : rankAmong(season, seconds);
      if (seasonRank !== null && seasonRank >= 2 && seasonRank <= SEASON_TIME_TOP) {
        stories.push(
          story("time", 10 - seasonRank, [
            P(player),
            "’s ",
            formatDuration(seconds),
            " is the ",
            N(`${ordinal(seasonRank)}-fastest`),
            ` ${preset} of ${seasonLabel(race.s)}`,
          ]),
        );
      }
    });
    return stories.sort((a, b) => b.weight - a.weight).slice(0, TIME_STORIES);
  }

  // Who won the most points in the race's season overall (all time without a season), when it isn't the winner.
  function gainStory(context) {
    const { race, raceIndex, entries, winner } = context;
    const field = race.s === undefined ? 4 : 6;
    let best = null;
    entries.forEach((item) => {
      const delta = ratingDelta(raceIndex, item.entryIndex, field);
      if (delta !== null && delta > 0 && (!best || delta > best.delta)) {
        best = { player: item.player, delta };
      }
    });
    if (!best || (winner && best.player === winner.player)) {
      return [];
    }
    const what = race.s === undefined ? "points" : "season points";
    return [story("gain", best.delta, [P(best.player), ` gained the most ${what}: `, N(signed(best.delta))])];
  }

  function milestoneStories(context) {
    const { race, raceIndex, winner } = context;
    const stories = tagsOf(race, ["milestone"]).map(([, player, count]) =>
      story("milestone", count, [P(player), "’s ", N(ordinal(count)), " ladder race"]),
    );
    if (winner) {
      const wins = raceIndexesByPlayer[winner.player].filter((index) => index <= raceIndex && isWin(entryOf(index, winner.player))).length;
      if (WIN_MILESTONES.has(wins)) {
        stories.push(story("win_milestone", wins, [P(winner.player), "’s ", N(ordinal(wins)), " ladder win"]));
      }
    }
    return stories;
  }

  // First races (on the ladder, or in a mode for a regular) and returns after a long break.
  function arrivalStories(context) {
    const stories = [];
    const { race, raceIndex, entries, mode } = context;
    entries.forEach(({ player }) => {
      const own = raceIndexesByPlayer[player];
      const position = own.indexOf(raceIndex);
      if (position === 0) {
        stories.push(story("debut", 1, ["Welcome, ", P(player), "! Their first ladder race"]));
        return;
      }
      const earlier = own.slice(0, position);
      if (isModeDebut(earlier, race)) {
        stories.push(story("mode_debut", earlier.length, [P(player), ` raced ${modeLabel(mode)} for the `, N("first time")]));
      }
      const away = daysBetween(participants.races[own[position - 1]].d, race.d);
      if (away >= COMEBACK_DAYS) {
        stories.push(story("comeback", away, [P(player), " is back after ", N(`${away} days`), " away"]));
      }
    });
    return stories;
  }

  // PBs one line each, or one line naming everyone when there are many.
  function pbStories(context) {
    const { race, mode, preset } = context;
    const pbs = tagsOf(race, ["pb", "preset_pb"]);
    if (pbs.length >= PB_MERGE_MIN) {
      const parts = [N(`${pbs.length} PBs`), ": "];
      pbs.forEach(([, player], index) => {
        if (index > 0) {
          parts.push(index === pbs.length - 1 ? " and " : ", ");
        }
        parts.push(P(player));
      });
      return [story("pb", pbs.length, parts)];
    }
    return pbs.map(([kind, player, seconds, previous]) =>
      story("pb", previous - seconds, [
        P(player),
        ` set a ${kind === "pb" ? modeLabel(mode) : preset} PB: `,
        N(formatDuration(seconds)),
        `, ${gapText(previous - seconds)} faster`,
      ]),
    );
  }

  function bigFieldStory(context) {
    const { race, raceIndex, mode } = context;
    if (race.s === undefined || race.n < BIG_FIELD_MIN) {
      return [];
    }
    const earlier = participants.races.slice(0, raceIndex).filter((other) => other.s === race.s && other.m === race.m);
    if (earlier.length < BIG_FIELD_EARLIER_RACES || earlier.some((other) => other.n >= race.n)) {
      return [];
    }
    return [story("big_field", race.n, [`The biggest ${modeLabel(mode)} field of ${seasonLabel(race.s)} so far: `, N(`${race.n} racers`)])];
  }

  // A small race is about the people in it: where each pair's head-to-head stands after it.
  function headToHeadStories(context) {
    const { race, raceIndex, entries } = context;
    if (race.n > SMALL_FIELD) {
      return [];
    }
    const stories = [];
    entries.forEach((a, index) => {
      entries.slice(index + 1).forEach((b) => {
        const shared = pairRecord(a.player, b.player).shared.filter((other) => other <= raceIndex);
        if (shared.length === 1) {
          stories.push(story("h2h", 0, [P(a.player), " and ", P(b.player), " met for the ", N("first time")]));
          return;
        }
        let wins = 0;
        let losses = 0;
        shared.forEach((other) => {
          const together = participants.races[other];
          const outcome = compareEntries(
            together.e.find((entry) => entry[0] === a.player),
            together.e.find((entry) => entry[0] === b.player),
          );
          wins += outcome > 0 ? 1 : 0;
          losses += outcome < 0 ? 1 : 0;
        });
        if (wins === losses) {
          stories.push(story("h2h", shared.length, [P(a.player), " and ", P(b.player), " are level at ", N(`${wins}–${losses}`)]));
          return;
        }
        const [leader, trailer] = wins > losses ? [a, b] : [b, a];
        const score = `${Math.max(wins, losses)}–${Math.min(wins, losses)}`;
        stories.push(story("h2h", shared.length, [P(leader.player), " leads ", P(trailer.player), " ", N(score), " after this one"]));
      });
    });
    return stories;
  }

  // The winner's run of wins, and the runs of others this race ended.
  function streakStories(context) {
    const { entries, winner } = context;
    if (!winner) {
      return [];
    }
    const stories = [];
    const run = winRunBefore(context, winner.player) + 1;
    if (run >= STREAK_MIN) {
      stories.push(story("streak", run, [P(winner.player), "’s ", N(ordinal(run)), " win in a row"]));
    }
    entries
      .filter((item) => !isWin(item.entry))
      .map((item) => ({ player: item.player, ended: winRunBefore(context, item.player) }))
      .filter(({ ended }) => ended >= STREAK_MIN)
      .sort((a, b) => b.ended - a.ended)
      .slice(0, STREAK_ENDS)
      .forEach(({ player, ended }) => {
        stories.push(story("streak_end", ended, [P(winner.player), " ended ", P(player), "’s ", N(`${ended}-race`), " win streak"]));
      });
    return stories;
  }

  // The winner's wins on the race's Eastern date.
  function dayStory(context) {
    const { race, winner } = context;
    if (!winner) {
      return [];
    }
    const earlierToday = earlierRaces(context, winner.player).filter(
      (index) => participants.races[index].d === race.d && isWin(entryOf(index, winner.player)),
    );
    const wins = earlierToday.length + 1;
    return wins >= DAY_WINS_MIN ? [story("day", wins, [P(winner.player), "’s ", N(ordinal(wins)), " win of the day"])] : [];
  }

  // A winner's first win in this mode, when they had won elsewhere. A first race in the mode is the Mode
  // debut line's to tell.
  function modeFirstStory(context) {
    const { race, mode, winner } = context;
    if (!winner) {
      return [];
    }
    const earlier = earlierRaces(context, winner.player);
    const wins = earlier.filter((index) => isWin(entryOf(index, winner.player)));
    if (!wins.length || wins.some((index) => participants.races[index].m === race.m) || isModeDebut(earlier, race)) {
      return [];
    }
    return [story("mode_first", wins.length, [P(winner.player), "’s ", N("first"), ` ${modeLabel(mode)} win`])];
  }

  // A first medal finish past 1st, each race's medals following its own field. A first win is the winner's
  // line's to tell.
  function firstPodiumStories(context) {
    const { race, finishers } = context;
    return finishers
      .filter((item) => item.place > 1 && medalFor(item.place, race.n))
      .flatMap((item) => {
        const earlier = earlierRaces(context, item.player);
        const medalled = earlier.some((index) => {
          const entry = entryOf(index, item.player);
          return isFinisher(entry) && medalFor(entry[1], participants.races[index].n);
        });
        return earlier.length && !medalled ? [story("first_podium", earlier.length, [P(item.player), "’s ", N("first"), " podium"])] : [];
      });
  }

  // A new career-high overall rating for a regular whose last one is a while back.
  function careerHighStories(context) {
    const { race, entries } = context;
    return entries.flatMap(({ player, entry }) => {
      const earlier = earlierRaces(context, player);
      if (earlier.length < CAREER_HIGH_MIN_RACES) {
        return [];
      }
      let high = -Infinity;
      let reached = null;
      earlier.forEach((index) => {
        const rating = entryOf(index, player)[4];
        if (rating > high) {
          high = rating;
          reached = participants.races[index].d;
        }
      });
      const days = daysBetween(reached, race.d);
      if (!(entry[4] > high) || days < CAREER_HIGH_GAP_DAYS) {
        return [];
      }
      return [
        story("career_high", days, [P(player), " hit a career-high rating: ", N(String(entry[4])), ", their first new high in ", N(`${days} days`)]),
      ];
    });
  }

  // A seed that beat the field: half or more didn't finish, or the slowest winning time on the preset yet.
  function toughSeedStory(context) {
    const { race, finishers, unfinished, winner, preset, presetRaces } = context;
    const dnfs = race.n >= TOUGH_SEED_MIN_FIELD && finishers.length > 0 && unfinished * 2 >= race.n;
    let slowest = false;
    if (winner && winner.seconds !== null && presetRaces.length >= participants.preset_min_races) {
      const earlierWins = presetRaces
        .slice(0, -1)
        .map((index) => participants.races[index].e.find((entry) => isWin(entry) && entry[3] !== null))
        .filter(Boolean)
        .map((entry) => Math.round(entry[3]));
      slowest = earlierWins.length > 0 && Math.round(winner.seconds) > Math.max(...earlierWins);
    }
    const parts = ["A tough seed: "];
    if (dnfs) {
      parts.push(N(`${unfinished} of ${race.n}`), " didn’t finish");
    }
    if (dnfs && slowest) {
      parts.push(`, and the slowest ${preset} win yet, `, N(formatDuration(winner.seconds)));
    } else if (slowest) {
      parts.push(`the slowest ${preset} win yet, `, N(formatDuration(winner.seconds)));
    }
    return dnfs || slowest ? [story("tough_seed", 0, parts)] : [];
  }

  // The preset's first race, a round-numbered one, or its first in the season, in that priority.
  function presetMarkerStory(context) {
    const { race, raceIndex, preset, presetRaces } = context;
    const count = presetRaces.length;
    if (!count) {
      return [];
    }
    if (count === 1) {
      return [story("preset_marker", 0, [`The first ${preset} race ever`])];
    }
    if (PRESET_MILESTONES.includes(count) || count % PRESET_MILESTONE_STEP === 0) {
      return [story("preset_marker", 0, ["The ", N(ordinal(count)), ` ${preset} race`])];
    }
    if (race.s !== undefined && presetRaces.every((index) => index === raceIndex || participants.races[index].s !== race.s)) {
      return [story("preset_marker", 0, [`The first ${preset} race of ${seasonLabel(race.s)}`])];
    }
    return [];
  }

  // The winner's run of wins in the preset's own races.
  function presetRunStory(context) {
    const { winner, preset, presetRaces } = context;
    if (!winner || !presetRaces.length) {
      return [];
    }
    let run = 1;
    while (run < presetRaces.length && isWin(entryOf(presetRaces[presetRaces.length - 1 - run], winner.player))) {
      run += 1;
    }
    if (run < PRESET_RUN_MIN) {
      return [];
    }
    return [story("preset_run", run, [P(winner.player), ` won ${preset} `, N(run === 2 ? "twice" : `${run} times`), " in a row"])];
  }

  // The season's biggest winning margin so far, once the season has MARGIN_EARLIER_RACES to compare with.
  // The winner's line already gives the margin.
  function marginStory(context) {
    const { race, raceIndex } = context;
    const margin = race.s === undefined || race.n < participants.blowout_min_field ? null : winningMargin(race);
    if (margin === null) {
      return [];
    }
    const earlier = participants.races
      .slice(0, raceIndex)
      .filter((other) => other.s === race.s && other.n >= participants.blowout_min_field)
      .map(winningMargin)
      .filter((value) => value !== null);
    if (earlier.length < MARGIN_EARLIER_RACES || earlier.some((value) => value >= margin)) {
      return [];
    }
    return [story("margin", 0, [`The biggest winning margin of ${seasonLabel(race.s)} so far`])];
  }

  function allStories(context) {
    return [
      winnerStory(context),
      ...recordStories(context),
      ...marginStory(context),
      ...standingStories(context),
      ...streakStories(context),
      ...rivalStories(context),
      ...closeStories(context),
      ...climbStories(context),
      ...toughSeedStory(context),
      ...timeStories(context),
      ...gainStory(context),
      ...careerHighStories(context),
      ...dayStory(context),
      ...milestoneStories(context),
      ...modeFirstStory(context),
      ...firstPodiumStories(context),
      ...arrivalStories(context),
      ...pbStories(context),
      ...bigFieldStory(context),
      ...presetMarkerStory(context),
      ...presetRunStory(context),
      ...headToHeadStories(context),
    ].sort((a, b) => STORY_ORDER.indexOf(a.kind) - STORY_ORDER.indexOf(b.kind) || b.weight - a.weight);
  }

  function storyItem(item) {
    const node = UI.markRacers(element("li", "race-story__item"), item.players);
    item.parts.forEach((part) => {
      if (typeof part === "string") {
        node.append(part);
      } else if (part.player !== undefined) {
        node.appendChild(UI.markRacers(playerLink(part.player), [part.player]));
      } else {
        node.appendChild(element("span", "race-story__num", part.num));
      }
    });
    return node;
  }

  function storySection(context) {
    const section = element("section", "race-story");
    section.setAttribute("aria-labelledby", "race-story-title");
    const title = element("h3", "race-subheading", "The story");
    title.id = "race-story-title";
    const list = element("ul", "race-story__list");
    const stories = allStories(context);
    const picked = new Set();
    let pairs = 0;
    let winnerExtras = 0;
    const mentions = new Map();
    const winner = context.winner ? context.winner.player : null;
    stories.forEach((item) => {
      const isPair = PAIR_KINDS.has(item.kind);
      const crowded = item.players.some((player) => player !== winner && (mentions.get(player) ?? 0) >= RACER_STORIES_SHOWN);
      const winnerExtra = winner !== null && !WINNER_HEADLINES.has(item.kind) && item.players.includes(winner);
      if (
        picked.size < STORIES_SHOWN &&
        !(isPair && pairs >= PAIR_STORIES_SHOWN) &&
        !crowded &&
        !(winnerExtra && winnerExtras >= WINNER_STORIES_SHOWN)
      ) {
        picked.add(item);
        pairs += isPair ? 1 : 0;
        winnerExtras += winnerExtra ? 1 : 0;
        new Set(item.players).forEach((player) => mentions.set(player, (mentions.get(player) ?? 0) + 1));
      }
    });
    // The caps only make room for other lines: while the first STORIES_SHOWN have room, the lines they held
    // back show too, in story order.
    stories
      .filter((item) => !picked.has(item))
      .slice(0, STORIES_SHOWN - picked.size)
      .forEach((item) => picked.add(item));
    const shown = stories.filter((item) => picked.has(item));
    const rest = stories.filter((item) => !picked.has(item));
    shown.forEach((item) => list.appendChild(storyItem(item)));
    section.append(title, list);
    if (rest.length) {
      const more = element("button", "race-story__more", `${rest.length} more ▾`);
      more.type = "button";
      more.addEventListener("click", () => {
        const first = storyItem(rest[0]);
        list.append(first, ...rest.slice(1).map(storyItem));
        more.remove();
        const link = first.querySelector("a");
        if (link) {
          link.focus();
        }
      });
      section.appendChild(more);
    }
    return section;
  }

  // ---- From this race: the badges it gave out ----

  function shelfSection(context) {
    const { race, raceIndex } = context;
    const earned = new Map();
    const add = (badgeId, player, count) => {
      if (!earned.has(badgeId)) {
        earned.set(badgeId, []);
      }
      earned.get(badgeId).push({ player, count });
    };
    // First Blood stays off the shelf: the story's first win tells it, as the race tags do.
    participants.players.forEach((player, playerIndex) => {
      Object.entries(player.badges).forEach(([badgeId, unlockedIn]) => {
        if (unlockedIn === raceIndex && badgeId !== "first_blood") {
          add(badgeId, playerIndex, 1);
        }
      });
    });
    (race.b || []).forEach(([player, badgeId, count]) => add(badgeId, player, count));
    if (!earned.size) {
      return null;
    }
    const order = participants.badges.map((definition) => definition.id);
    const section = element("section", "race-shelf");
    section.setAttribute("aria-labelledby", "race-shelf-title");
    const title = element("h3", "race-subheading", "From this race");
    title.id = "race-shelf-title";
    const shelf = element("ul", "race-shelf__list");
    [...earned]
      .sort(([a], [b]) => (badgeHolderCounts.get(a) ?? 0) - (badgeHolderCounts.get(b) ?? 0) || order.indexOf(a) - order.indexOf(b))
      .forEach(([badgeId, earners]) => {
        const definition = participants.badges.find((candidate) => candidate.id === badgeId);
        const [first] = earners;
        const single = earners.length === 1;
        const item = UI.markRacers(element("li", "race-shelf__item"), earners.map((earner) => earner.player));
        item.appendChild(
          UI.badge(definition, {
            earnedRaceIndex: participants.players[first.player].badges[badgeId],
            note: participants.players[first.player].badge_notes?.[badgeId] ?? null,
            compact: true,
            count: single ? first.count : null,
            holder: single ? first.player : null,
          }),
        );
        const label = element("span", "race-shelf__label");
        if (single) {
          label.appendChild(playerLink(first.player));
          if (first.count > 1) {
            label.appendChild(element("span", "race-shelf__times", `${ordinal(first.count)} time`));
          }
        } else {
          const many = element("span", "race-shelf__many", `${earners.length} racers`);
          many.tabIndex = 0;
          bindTooltip(many, earners.map((earner) => participants.players[earner.player].name).join(", "));
          label.appendChild(many);
        }
        item.appendChild(label);
        shelf.appendChild(item);
      });
    section.append(title, shelf);
    return section;
  }

  // ---- The finish line ----

  // Places the markers left to right by finish time, each on the line or lifted onto whatever it would overlap
  // by more than MARKER_OVERLAP.
  function layoutMarkers(context, width) {
    const { timed } = context;
    const first = timed[0].seconds;
    const last = timed.at(-1).seconds;
    const span = Math.max(1, last - first);
    const usable = width - STRIP_PADDING * 2;
    const placed = [];
    return timed.map((item) => {
      const medal = medalFor(item.place, context.race.n);
      const size = medal ? MARKER_AVATAR : MARKER_PLAIN;
      const x = timed.length === 1 ? STRIP_PADDING : STRIP_PADDING + ((item.seconds - first) / span) * usable;
      let lift = 0;
      let moved = true;
      while (moved && lift <= STRIP_MAX_LIFT) {
        moved = false;
        placed.forEach((other) => {
          const apart = Math.abs(other.x - x) >= ((other.size + size) / 2) * (1 - MARKER_OVERLAP);
          const clear = lift >= other.lift + other.size + MARKER_GAP || lift + size + MARKER_GAP <= other.lift;
          if (!apart && !clear) {
            lift = other.lift + other.size + MARKER_GAP;
            moved = true;
          }
        });
      }
      const marker = { item, medal, x, size, lift: Math.min(lift, STRIP_MAX_LIFT), behind: item.seconds - first };
      placed.push(marker);
      return marker;
    });
  }

  function markerTooltip(context, { item, behind }) {
    const name = participants.players[item.player].name;
    const parts = [ordinal(item.place), name, formatDuration(item.seconds)];
    if (behind > 0) {
      parts.push(`+${gapText(behind)}`);
    }
    return parts.join(" · ");
  }

  function outCount(context) {
    const dnf = context.entries.filter((item) => !item.finished && item.status !== STATUS_DQ).length;
    const dq = context.entries.filter((item) => item.status === STATUS_DQ).length;
    return [dnf ? `${dnf} DNF` : null, dq ? `${dq} DQ` : null].filter(Boolean).join(" · ");
  }

  function buildStrip(context, width) {
    const markers = layoutMarkers(context, width);
    const height = Math.max(...markers.map((marker) => marker.lift + marker.size)) + LINE_CLEARANCE + 6;
    const strip = element("div", "race-strip");
    const track = element("div", "race-strip__track");
    track.style.height = `${height}px`;
    track.appendChild(element("span", "race-strip__line"));
    // A tick on the line marks each finish time, under the markers, so a lifted avatar still shows where it finished.
    markers.forEach(({ x }) => {
      const tick = element("span", "race-strip__tick");
      tick.style.left = `${x}px`;
      track.appendChild(tick);
    });
    // Worst place first, so better places paint on top where avatars overlap. --i keeps the drop-in in
    // finishing order.
    markers
      .map((marker, order) => ({ marker, order }))
      .reverse()
      .forEach(({ marker, order }) => {
        const { item, medal, x, size, lift } = marker;
        const node = UI.markRacers(
          element("span", medal ? `race-strip__podium race-strip__podium--${medal}` : "race-strip__finisher"),
          [item.player],
        );
        node.style.width = `${size}px`;
        node.style.height = `${size}px`;
        node.style.left = `${x - size / 2}px`;
        node.style.bottom = `${lift + LINE_CLEARANCE}px`;
        node.style.setProperty("--i", String(order));
        // A medal's avatar sits inside its ring, with a sliver of panel between them.
        node.appendChild(UI.avatar(item.player, medal ? MARKER_AVATAR - 4 : MARKER_PLAIN));
        bindTooltip(node, markerTooltip(context, marker));
        track.appendChild(node);
      });
    const scale = element("div", "race-strip__scale");
    const last = markers.at(-1);
    scale.append(
      element("span", "race-strip__start", formatDuration(markers[0].item.seconds)),
      element("span", "race-strip__end", markers.length > 1 ? `+${gapText(last.behind)}` : ""),
    );
    const out = outCount(context);
    if (out) {
      scale.appendChild(element("span", "race-strip__out", out));
    }
    strip.append(track, scale);
    return strip;
  }

  function stripSection(context) {
    const section = element("div", "race-finish");
    const { timed, race } = context;
    if (timed.length < STRIP_MIN_FINISHES) {
      return { section: null, mount: () => {} };
    }
    const host = element("div", "race-finish__host");
    host.setAttribute("role", "img");
    const out = outCount(context);
    const lastGap = timed.length > 1 ? `, the last ${gapText(timed.at(-1).seconds - timed[0].seconds)} behind` : "";
    host.setAttribute(
      "aria-label",
      `Finish line: ${timed.length} timed ${timed.length === 1 ? "finish" : "finishes"} of ${race.n}, from ${formatDuration(timed[0].seconds)}${lastGap}${out ? `; ${out}` : ""}`,
    );
    section.appendChild(host);
    return { section, mount: () => mountChart(host, (width) => buildStrip(context, width), STRIP_MIN_WIDTH) };
  }

  // ---- Results ----

  function placeCell(context, item) {
    const cell = element("span", "race-result__place");
    if (item.finished) {
      const pill = Feed.placePill(item.place, context.race.n);
      bindTooltip(pill, `Lobby rank ${context.lobbyRanks.get(item.player)} of ${context.entries.length}, by rating`);
      cell.appendChild(pill);
    }
    return cell;
  }

  function timeCell(context, item) {
    const cell = element("span", "race-result__time");
    cell.appendChild(Feed.resultTime(item.status, item.seconds));
    if (item.finished && item.seconds !== null && context.winner && context.winner.seconds !== null && item.place > 1) {
      cell.appendChild(element("span", "race-result__gap", `+${gapText(item.seconds - context.winner.seconds)}`));
    }
    return cell;
  }

  function fillStanding(context, item, pointsCell, rankCell) {
    const track = currentTrack(context);
    const before = ratingBefore(context.raceIndex, item.entryIndex, track.field);
    const after = item.entry[track.field];
    pointsCell.replaceChildren();
    rankCell.replaceChildren();
    if (before === null || typeof after !== "number") {
      return;
    }
    const delta = Math.round(after - before);
    const points = element("span", `points-delta points-delta--${delta > 0 ? "up" : delta < 0 ? "down" : "flat"}`, signed(delta));
    bindTooltip(points, `${trackLabel(track)} rating: ${before} → ${after}`);
    pointsCell.appendChild(points);
    const { before: ranksBefore, after: ranksAfter } = trackRanks(context, track.modeId, track.season);
    const rank = ranksAfter.get(item.player);
    const previous = ranksBefore.get(item.player);
    if (rank === undefined) {
      return;
    }
    const value = element("span", "race-result__rank-value", `#${rank}`);
    rankCell.appendChild(value);
    let move;
    if (previous === undefined) {
      move = element("span", "trend trend--flat", "NEW");
      bindTooltip(move, `New in ${trackLabel(track)}: #${rank}`);
    } else if (previous !== rank) {
      move = element("span", `trend trend--${previous > rank ? "up" : "down"}`, `${previous > rank ? "▲" : "▼"}${Math.abs(previous - rank)}`);
      bindTooltip(move, `${trackLabel(track)} rank: #${previous} → #${rank}`);
    }
    if (move) {
      rankCell.appendChild(move);
    }
  }

  function toggleGroup(label, options, pressed, onPick) {
    const group = element("div", "mode-toggle race-results__toggle");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", label);
    options.forEach(({ text, value, tooltip }) => {
      const button = element("button", "mode-toggle__button", text);
      button.type = "button";
      button.setAttribute("aria-pressed", String(value === pressed));
      if (tooltip) {
        bindTooltip(button, tooltip);
      }
      button.addEventListener("click", () => {
        group.querySelectorAll("button").forEach((other) => other.setAttribute("aria-pressed", String(other === button)));
        onPick(value);
      });
      group.appendChild(button);
    });
    return group;
  }

  function resultsSection(context) {
    const { race, finishers, entries } = context;
    const section = element("section", "race-results");
    section.setAttribute("aria-labelledby", "race-results-title");
    const heading = element("div", "race-results__heading");
    const title = element("h3", "race-subheading", "Results");
    title.id = "race-results-title";
    const controls = element("div", "race-results__controls");
    heading.append(title, controls);

    const rows = [];
    const head = element("div", "race-results__head");
    head.setAttribute("aria-hidden", "true");
    const pointsHead = element("span", "race-results__points-head");
    head.append(pointsHead, element("span", "race-results__rank-head", "Rank"));
    const refresh = () => {
      pointsHead.textContent = `Points · ${trackLabel(currentTrack(context))}`;
      rows.forEach(({ item, points, rank }) => fillStanding(context, item, points, rank));
    };
    if (race.s !== undefined) {
      controls.appendChild(
        toggleGroup(
          "Rating period",
          [
            { text: seasonLabel(race.s), value: true, tooltip: seasonFullLabel(race.s) },
            { text: "All time", value: false },
          ],
          trackState.season,
          (value) => {
            trackState.season = value;
            refresh();
          },
        ),
      );
    }
    controls.appendChild(
      toggleGroup(
        "Rating",
        [
          { text: "Overall", value: false },
          { text: modeLabel(context.mode), value: true },
        ],
        trackState.mode,
        (value) => {
          trackState.mode = value;
          refresh();
        },
      ),
    );

    const list = element("ol", "race-results__list");
    const others = entries.filter((item) => !item.finished);
    [...finishers, ...others].forEach((item) => {
      const row = UI.markRacers(element("li", `race-result${item.finished ? "" : " race-result--out"}`), [item.player]);
      const name = element("span", "race-result__name");
      name.append(UI.avatar(item.player, RESULT_AVATAR), playerLink(item.player));
      const points = element("span", "race-result__points");
      const rank = element("span", "race-result__rank");
      row.append(placeCell(context, item), name, timeCell(context, item), points, rank);
      rows.push({ item, points, rank });
      list.appendChild(row);
    });
    refresh();
    section.append(heading, head, list);
    return section;
  }

  // ---- What they said ----

  function commentsSection(context, token) {
    const { race, entries } = context;
    const section = element("section", "race-comments");
    section.setAttribute("aria-labelledby", "race-comments-title");
    section.hidden = true;
    const title = element("h3", "race-subheading", "What they said");
    title.id = "race-comments-title";
    const list = element("div", "race-comments__list");
    section.append(title, list);
    const pending = UI.comments();
    if (!pending) {
      return section;
    }
    pending.then((payload) => {
      if (token !== renderToken || !payload || !payload.races) {
        return;
      }
      // A racer's first comment in the race is the one shown, as in Face Off.
      const said = new Map();
      (payload.races[race.r] || []).forEach(([userId, text]) => {
        if (!said.has(userId)) {
          said.set(userId, text);
        }
      });
      const ordered = [...entries].sort((a, b) => (a.finished ? a.place : Infinity) - (b.finished ? b.place : Infinity));
      ordered.forEach((item) => {
        const player = participants.players[item.player];
        const text = said.get(player.id);
        if (!text) {
          return;
        }
        const placeText = item.finished ? ordinal(item.place) : item.status === STATUS_DQ ? "DQ" : "DNF";
        const attribution = [{ text: player.name }, { text: placeText }];
        const pace = item.finished ? UI.chestPace(payload, race.r, player.id, item.seconds) : null;
        if (pace) {
          attribution.push({ text: `${pace.chests} CR · ${pace.perHour} CPH` });
        }
        list.appendChild(UI.markRacers(UI.speech(text, { playerIndex: item.player, context: attribution, size: "compact" }), [item.player]));
      });
      section.hidden = !list.childElementCount;
    });
    return section;
  }

  // ---- The page ----

  function fillHeading(context) {
    const { race, mode, preset, unfinished } = context;
    const kicker = document.getElementById("race-kicker");
    kicker.replaceChildren(UI.modeDot(mode), element("span", null, race.s === undefined ? modeLabel(mode) : `${modeLabel(mode)} · ${seasonLabel(race.s)}`));
    const title = document.getElementById("race-title");
    title.replaceChildren(document.createTextNode(preset ?? `${modeLabel(mode)} race`));
    if (race.p !== null && race.p !== undefined && race.p === participants.hardest_preset) {
      title.append(" ", UI.tag("hardest", "Hardest", `Highest DNF rate among presets with ${participants.preset_min_races}+ races`));
    }
    const start = viewerDateHour(race.u);
    const day = new Date(`${start.date}T00:00:00Z`);
    const thisYear = viewerDateHour(Date.now() / 1000).date.slice(0, 4);
    const date = (start.date.startsWith(thisYear) ? dateFormatter : datedYearFormatter).format(day);
    const finished = unfinished === 0 ? "all finished" : `${race.n - unfinished} finished`;
    document.getElementById("race-meta").textContent = `${date} · ${fullHour(start.hour)} · ${race.n} racers, ${finished}`;
    document.getElementById("race-external").href = RACE_ROOT + race.r;
  }

  function render(raceIndex) {
    renderToken += 1;
    const token = renderToken;
    const context = raceContext(raceIndex);
    const panel = document.querySelector(".chart-panel--race");
    panel.style.setProperty("--race-mode", modeColor(context.mode));
    // The panel's arrival and sheen play for each race shown.
    panel.classList.remove("chart-panel--race-arrived");
    void panel.offsetWidth;
    panel.classList.add("chart-panel--race-arrived");
    fillHeading(context);
    const finish = stripSection(context);
    const highlights = element("div", "race-highlights");
    const shelf = shelfSection(context);
    highlights.classList.toggle("race-highlights--no-shelf", !shelf);
    highlights.append(storySection(context), ...(shelf ? [shelf] : []));
    const parts = [finish.section, highlights, resultsSection(context), commentsSection(context, token)].filter(Boolean);
    document.getElementById("race-card").replaceChildren(...parts);
    finish.mount();
  }

  function hide() {
    renderToken += 1;
  }

  return { render, hide };
})();
