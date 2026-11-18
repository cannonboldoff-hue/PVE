import { useCallback, useEffect, useState } from "react";
import { api, Project } from "./api";

const LABEL: Record<Project["status"], string> = {
  ingesting: "Preparing the reel",
  awaiting_model: "Prepared, waiting for the template model",
  ready: "Template ready",
  failed: "Failed",
};

export default function App() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api.projects().then(setProjects).catch((e) => setError(e.message)), []);

  useEffect(() => {
    load();
  }, [load]);

  // follow a reel while it is being prepared
  useEffect(() => {
    if (!projects.some((p) => p.status === "ingesting")) return;
    const t = window.setTimeout(load, 2000);
    return () => window.clearTimeout(t);
  }, [projects, load]);

  const guard = async (fn: () => Promise<unknown>) => {
    setError("");
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
    load();
  };

  return (
    <main className="page">
      <h1>PVE</h1>
      <p className="muted">Upload a reference reel. PVE turns it into an editable FilmCraft / EffectCraft template.</p>
      <label className="button primary">
        {busy ? "Uploading…" : "Upload reference reel"}
        <input
          type="file"
          accept="video/*"
          hidden
          disabled={busy}
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f) guard(() => api.upload(f));
          }}
        />
      </label>
      {error && <div className="error">{error}</div>}
      <ul className="projects">
        {projects.map((p) => (
          <li key={p.id}>
            <div>
              <strong>{p.name}</strong>
              <small>
                {LABEL[p.status]}
                {p.n_frames ? ` · ${p.n_frames} frames` : ""}
                {p.error ? ` · ${p.error}` : ""}
              </small>
            </div>
            {p.fcproj_path && (
              <a className="button" href={api.fcprojUrl(p.id)}>
                Download .fcproj
              </a>
            )}
            <button
              className="link"
              title="Delete project"
              onClick={() => confirm("Delete this project and its prepared reel?") && guard(() => api.remove(p.id))}
            >
              ×
            </button>
          </li>
        ))}
      </ul>
    </main>
  );
}
