export function replayLink(runId: string, seconds?: number) {
  const query = new URLSearchParams({ workspace: "replay", run: runId });
  if (seconds !== undefined) query.set("t", String(seconds));
  return `?${query}`;
}

export function readReplayLink(search: string) {
  const query = new URLSearchParams(search);
  if (query.get("workspace") !== "replay") return null;
  const run = query.get("run") ?? "";
  const time = query.get("t");
  const seconds = time && /^\d+(\.\d+)?(e[+-]?\d+)?$/i.test(time) ? Number(time) : null;
  return {
    runId: /^[A-Za-z0-9_-]{1,80}$/.test(run) ? run : "",
    seconds: seconds !== null && Number.isFinite(seconds) ? seconds : null,
  };
}
