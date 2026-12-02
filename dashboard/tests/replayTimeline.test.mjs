import assert from "node:assert/strict";
import test from "node:test";
import { indexReplay, knownCount, latestAt, scrubberPosition, scrubberTime } from "../src/experiments/replayTimeline.ts";
import { readReplayLink, replayLink } from "../src/experiments/replayLink.ts";

test("a flight bookmark preserves run identity and an optional cursor", () => {
  assert.deepEqual(readReplayLink(replayLink("valley-42")), { runId: "valley-42", seconds: null });
  assert.deepEqual(readReplayLink(replayLink("valley-42", 9.25)), { runId: "valley-42", seconds: 9.25 });
  assert.deepEqual(readReplayLink(replayLink("valley-42", 0)), { runId: "valley-42", seconds: 0 });
  assert.deepEqual(readReplayLink("?workspace=replay&run=../runs&t=-1"), { runId: "", seconds: null });
  assert.equal(readReplayLink("?workspace=missions&run=valley-42"), null);
});

test("the last scrubber tick and its bookmark expose the terminal event at full precision", () => {
  for (const duration of [18.070312976837158, 49.35439682006836, 18.25, 2e-7]) {
    const { max, value } = scrubberPosition(duration, duration);
    assert.equal(value, max);
    assert.equal(scrubberTime(0, duration), 0);
    assert.equal(scrubberTime(max, duration), duration);
    const before = scrubberTime(max - 1, duration);
    assert.ok(before < duration);
    assert.equal(scrubberPosition(before, duration).value, max - 1);
    const events = [{ at: duration, value: "docked" }];
    assert.equal(knownCount(events, before), 0);
    const linked = readReplayLink(replayLink("valley-42", scrubberTime(max, duration)));
    assert.equal(linked.seconds, duration);
    assert.equal(knownCount(events, linked.seconds), 1);
  }
});

test("late native captures cannot appear early or supersede a newer frame", () => {
  const frame = (capture_sim_s, available_sim_s) => ({
    capture_sim_s, available_sim_s, observation: { sensor: "rgb", image_uri: `/media/frame-${capture_sim_s}.png` },
  });
  const captures = [frame(2, 4), frame(6, 8), frame(3, 9)];
  const { readings } = indexReplay({ events: [], observations: captures });
  assert.deepEqual(latestAt(readings, 3), []);
  assert.deepEqual(latestAt(readings, 4), [captures[0]]);
  assert.deepEqual(latestAt(readings, 10), [captures[1]]);
  assert.deepEqual(latestAt(readings, 7), [captures[0]]);
});

test("rewinding restores the prior acknowledgement, flight and incident state", () => {
  const command = (sim_s, state) => ({ sim_s, kind: "command", data: { command: { id: "cmd-1" }, state } });
  const snapshot = indexReplay({ events: [
    command(0, "pending"), command(1, "accepted"), command(1, "applied"),
    { sim_s: 2, kind: "telemetry", data: { position: { lat: 27, lon: 88, alt_m: 1250 } } },
    { sim_s: 3, kind: "incident", data: { alert: { id: "flood-1" } } },
  ], observations: [] });
  assert.equal(latestAt(snapshot.commands, 1)[0].state, "applied");
  assert.equal(latestAt(snapshot.commands, 0)[0].state, "pending");
  assert.equal(knownCount(snapshot.flight, 1), 0);
  assert.equal(knownCount(snapshot.flight, 2), 1);
  assert.equal(latestAt(snapshot.incidents, 2).length, 0);
  assert.equal(latestAt(snapshot.incidents, 3).length, 1);
});

test("the snapshot status tracks the final lifecycle event included in the recording", () => {
  const lifecycle = (sim_s, status) => ({ sim_s, kind: "lifecycle", data: { status } });
  const returning = lifecycle(50, "returning");
  const partial = indexReplay({ events: [returning], observations: [] });
  const final = indexReplay({ events: [returning, lifecycle(55, "completed")], observations: [] });
  assert.equal(partial.status, "returning");
  assert.equal(final.status, "completed");
});
