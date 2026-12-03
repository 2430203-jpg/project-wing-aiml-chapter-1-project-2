import { useState } from "react";
import Overview from "./Overview";
import { defaultPlan, useResource, type Plan, type Run, type Scenario, type Simulator } from "./experiments/api";
import { Status } from "./experiments/common";
import { Missions } from "./experiments/Missions";
import { Experiments, Incidents, Replay } from "./experiments/Records";
import { ScenarioStudio } from "./experiments/ScenarioStudio";
import { readReplayLink, replayLink } from "./experiments/replayLink";

const workspaces = ["Overview", "Scenario Studio", "Missions", "Incidents", "Replay", "Experiments"] as const;
type Workspace = typeof workspaces[number];

export default function App() {
  const [bookmark] = useState(() => readReplayLink(window.location.search));
  const [workspace, setWorkspace] = useState<Workspace>(bookmark ? "Replay" : "Overview");
  const [scenarioId, setScenarioId] = useState("");
  const [plan, setPlan] = useState<Plan>(defaultPlan);
  const [simulator, setSimulator] = useState<Simulator>("python");
  const [runId, setRunId] = useState(bookmark?.runId ?? "");
  const [initialCursor, setInitialCursor] = useState<number | null>(bookmark ? bookmark.seconds : 0);
  const navigate = (next: Workspace) => {
    if (next === workspace) return;
    setWorkspace(next);
    setInitialCursor(0);
    if (next === "Replay") window.history.replaceState(null, "", replayLink(runId));
    else if (workspace === "Replay") window.history.replaceState(null, "", window.location.pathname);
  };
  const selectRecording = (next: string) => {
    setRunId(next);
    setInitialCursor(0);
    window.history.replaceState(null, "", replayLink(next));
  };
  const selectScenario = (next: string) => {
    if (next === scenarioId) return;
    setScenarioId(next);
    setPlan((current) => ({ ...current, waypoints: [] }));
  };
  const scenarios = useResource<Scenario[]>("/scenarios");
  const starters = useResource<Scenario[]>("/starters");
  const usesRuns = ["Missions", "Incidents", "Replay", "Experiments"].includes(workspace);
  const runList = useResource<Run[]>(usesRuns ? "/runs" : null, workspace === "Replay" ? 0 : 3000);
  const saved = scenarios.data ?? [];
  const runs = runList.data ?? [];
  return <>
    <nav className="shell workspace-nav" aria-label="AeroSentinel workspaces">
      {workspaces.map((item) => <button key={item} aria-current={workspace === item ? "page" : undefined}
        onClick={() => navigate(item)}>{item}</button>)}
    </nav>
    {workspace === "Overview" ? <Overview /> : <main className="shell mission-workspace">
      <div className="page-intro"><h1>{workspace}</h1></div>
      <Status error={scenarios.error || starters.error || runList.error} loading={scenarios.loading || starters.loading || runList.loading} />
      {workspace === "Scenario Studio" && <ScenarioStudio saved={saved} starters={starters.data ?? []} onSave={scenarios.reload}
        onLaunch={(scenario) => { selectScenario(scenario.id); navigate("Missions"); }} />}
      {workspace === "Missions" && <Missions scenarios={saved} scenarioId={scenarioId} setScenarioId={selectScenario}
        plan={plan} setPlan={setPlan} simulator={simulator} setSimulator={setSimulator}
        runs={runs} runId={runId} setRunId={setRunId} reloadRuns={runList.reload} />}
      {workspace === "Incidents" && <Incidents runs={runs} runId={runId} setRunId={setRunId} />}
      {workspace === "Replay" && <Replay key={runId} runs={runs} runId={runId} setRunId={selectRecording}
        initialSeconds={initialCursor} reloadRuns={runList.reload} />}
      {workspace === "Experiments" && <Experiments scenarios={saved} runs={runs} runId={runId} setRunId={setRunId} />}
    </main>}
  </>;
}
