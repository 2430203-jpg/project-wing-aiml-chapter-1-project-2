import type { Command, Incident, Point, Reading, ReplayData, Telemetry, TimelineEvent } from "./api";

type Entry<T> = { at: number; value: T };

// An integer range gives Home/End exact endpoints even when the final quarter-second is partial.
const ticksPerSecond = 4;
export function scrubberPosition(seconds: number, duration: number) {
  const max = Math.ceil(duration * ticksPerSecond);
  return { max, value: seconds >= duration ? max : Math.floor(seconds * ticksPerSecond) };
}

export function scrubberTime(tick: number, duration: number) {
  return Math.min(tick / ticksPerSecond, duration);
}

function append<T>(groups: Map<string, Entry<T>[]>, key: string, at: number, value: T) {
  const entries = groups.get(key);
  if (entries) entries.push({ at, value });
  else groups.set(key, [{ at, value }]);
}

// Journal rows arrive in simulation-time order, with sequence order breaking ties.
export function indexReplay(snapshot?: ReplayData) {
  const flight: Entry<Telemetry>[] = [];
  const positions: Point[] = [];
  const markers: Entry<TimelineEvent>[] = [];
  const routes: Entry<Point[]>[] = [];
  const readings = new Map<string, Entry<Reading>[]>();
  const incidents = new Map<string, Entry<Incident>[]>();
  const commands = new Map<string, Entry<Command>[]>();
  let status: string | undefined;
  for (const event of snapshot?.events ?? []) {
    const at = event.sim_s;
    if (event.kind === "telemetry") {
      const sample = event.data as Telemetry;
      flight.push({ at, value: sample });
      positions.push(sample.position);
    } else if (event.kind === "planned_route") {
      routes.push({ at, value: (event.data as { points: Point[] }).points });
    } else if (["command", "incident", "incident_acknowledged", "lifecycle", "investigation", "route_decision"].includes(event.kind)) {
      markers.push({ at, value: event });
      if (event.kind === "lifecycle") status = (event.data as { status?: string }).status ?? status;
      if (event.kind === "command") {
        const item = event.data as Command;
        append(commands, item.command.id, at, item);
      }
      if (event.kind === "incident" || event.kind === "incident_acknowledged") {
        const item = event.data as Incident;
        append(incidents, item.alert.id, at, item);
      }
    }
  }
  for (const capture of snapshot?.observations ?? []) {
    const key = capture.observation.sensor;
    const previous = readings.get(key)?.at(-1)?.value;
    if (!previous || capture.capture_sim_s >= previous.capture_sim_s) {
      append(readings, key, capture.available_sim_s, capture);
    }
  }
  return { flight, positions, routes, readings, incidents, commands, markers, status };
}

// Upper bound includes every acknowledgement or capture available at exactly this time.
export function knownCount<T>(items: Entry<T>[], seconds: number): number {
  let low = 0;
  let high = items.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (items[middle].at <= seconds) low = middle + 1;
    else high = middle;
  }
  return low;
}

export function latestAt<T>(groups: Map<string, Entry<T>[]>, seconds: number): T[] {
  const latest = [];
  for (const entries of groups.values()) {
    const count = knownCount(entries, seconds);
    if (count) latest.push(entries[count - 1].value);
  }
  return latest;
}
