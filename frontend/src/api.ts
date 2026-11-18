export type Project = {
  id: string;
  name: string;
  status: "ingesting" | "awaiting_model" | "ready" | "failed";
  n_frames: number | null;
  fcproj_path: string | null;
  error: string | null;
  created: number;
};

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch("/api" + path, init);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || body.detail || r.statusText);
  return body;
}

export const api = {
  projects: () => call<Project[]>("/projects"),
  upload: (file: File) => {
    const f = new FormData();
    f.append("file", file);
    return call<{ id: string }>("/projects", { method: "POST", body: f });
  },
  remove: (id: string) => call("/projects/" + id, { method: "DELETE" }),
  fcprojUrl: (id: string) => `/api/projects/${id}/fcproj`,
};
