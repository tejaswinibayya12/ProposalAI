import { useEffect, useState, type FormEvent } from "react";
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Clock3, Folder, FolderPlus, MessageSquare, MessageSquarePlus, Sparkles, Trash2, UploadCloud } from "lucide-react";
import { api, getApiToken, setApiToken, type KnowledgeBaseSession, type ProjectRecord } from "./api";
import { useStore } from "./store";
import KnowledgeBase from "./pages/KnowledgeBase";
import Ask from "./pages/Ask";

type Project = Pick<ProjectRecord, "id" | "name">;
type Session = { id: string; project_id: string; created_at: string; updated_at: string; title?: string; selected_document_id?: string | null };

function ProjectSessions({ project, knowledgeBaseSessionId }: { project: Project; knowledgeBaseSessionId?: string }) {
  const navigate = useNavigate();
  const { projectId, sessionId, setProject, setSession, setSelectedDocument, clearChat } = useStore();
  const qc = useQueryClient();
  const [deleteError, setDeleteError] = useState("");
  const [expanded, setExpanded] = useState(false);
  const sessions = useQuery({
    queryKey: ["sessions", project.id],
    queryFn: async () => (await api.get<Session[]>(`/projects/${project.id}/sessions`)).data,
  });
  const removeSession = useMutation({
    mutationFn: (sid: string) => api.delete(`/projects/${project.id}/sessions/${sid}`),
    onSuccess: async (_result, sid) => {
      if (sessionId === sid) {
        const next = sessions.data?.find((item) => item.id !== sid);
        setSession(next?.id ?? null);
        setSelectedDocument(next?.selected_document_id ?? null);
        clearChat();
      }
      setDeleteError("");
      await qc.invalidateQueries({ queryKey: ["sessions", project.id] });
    },
    onError: (e: any) => setDeleteError(e.response?.data?.detail ?? "Could not delete conversation."),
  });
  const removeProject = useMutation({
    mutationFn: () => api.delete(`/projects/${project.id}`),
    onSuccess: () => {
      if (projectId === project.id) {
        setProject(null);
        setSession(null);
        clearChat();
        navigate("/knowledge-base");
      }
      setDeleteError("");
      void Promise.all([
        qc.invalidateQueries({ queryKey: ["projects"] }),
        ...(knowledgeBaseSessionId ? [
          qc.invalidateQueries({ queryKey: ["knowledge-base-session", knowledgeBaseSessionId] }),
          qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
        ] : []),
      ]);
      for (const key of ["sessions", "kb-docs", "kb-stats", "docs", "analysis", "deliv", "responses"]) {
        qc.removeQueries({ queryKey: [key, project.id] });
      }
    },
    onError: (e: any) => setDeleteError(e.response?.data?.detail ?? "Could not delete project."),
  });
  const newSession = useMutation({
    mutationFn: async () => (await api.post(`/projects/${project.id}/sessions`)).data as { id: string },
    onSuccess: async (created) => {
      setProject(project.id, project.name);
      setSession(created.id);
      setSelectedDocument(null);
      clearChat();
      await qc.invalidateQueries({ queryKey: ["sessions", project.id] });
      navigate("/ask");
    },
    onError: (e: any) => setDeleteError(e.response?.data?.detail ?? "Could not create a conversation."),
  });
  const toggle = () => {
    const next = !expanded;
    setExpanded(next);
  };
  const openProject = async () => {
    const list = sessions.data ?? (await sessions.refetch()).data ?? [];
    setProject(project.id, project.name);
    setSession(list[0]?.id ?? null);
    setSelectedDocument(list[0]?.selected_document_id ?? null);
    navigate("/ask");
  };
  const openSession = (sid: string) => {
    setProject(project.id, project.name);
    setSession(sid);
    setSelectedDocument(sessions.data?.find((item) => item.id === sid)?.selected_document_id ?? null);
    navigate("/ask");
  };
  return (
    <div className="mb-1">
      <div className={`flex items-center rounded-md ${projectId === project.id ? "bg-white/10" : "hover:bg-white/5"}`}>
        <button onClick={toggle} aria-label={`${expanded ? "Collapse" : "Expand"} ${project.name}`} aria-expanded={expanded}
          className="rounded p-2 text-white/80 hover:text-white">
          {expanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
        </button>
        <button onClick={openProject} title={project.name} className={`flex min-w-0 flex-1 items-center gap-2 py-2 pr-2 text-left text-sm ${projectId === project.id ? "font-semibold text-white" : "text-white/85"}`}>
          <Folder size={16} className="shrink-0" /><span className="truncate">{project.name}</span>
        </button>
        <button aria-label={`New chat in ${project.name}`} title="New chat" disabled={newSession.isPending}
          onClick={() => { setDeleteError(""); newSession.mutate(); }}
          className="mr-1 rounded p-1.5 text-white/75 hover:bg-white/10 hover:text-white disabled:opacity-40">
          <MessageSquarePlus size={15} />
        </button>
        <button aria-label={`Delete project ${project.name}`} title="Delete project and all its data"
          disabled={removeProject.isPending}
          onClick={() => {
            if (window.confirm(`Permanently delete project "${project.name}", including its documents, conversations, and generated files?`)) {
              setDeleteError("");
              removeProject.mutate();
            }
          }}
          className="mr-1 flex shrink-0 items-center gap-1 rounded px-1.5 py-1.5 text-[13px] text-red-100 hover:bg-red-400/20 hover:text-white disabled:cursor-not-allowed disabled:opacity-40">
          <Trash2 size={14} /><span>Delete</span>
        </button>
      </div>
      {expanded && <div className="ml-4 border-l border-white/20 pl-2">
        {sessions.data?.map((s) => (
          <div key={s.id} className={`group mb-1 flex items-center rounded-md border-l-2 ${
            sessionId === s.id ? "border-[var(--techwave-mint)] bg-white/15" : "border-transparent hover:bg-white/10"
          }`}>
            <button onClick={() => openSession(s.id)} title={s.title || s.id}
              className={`flex min-w-0 flex-1 items-center gap-2 px-2 py-2 text-left text-sm ${
                sessionId === s.id ? "text-white" : "text-white/75 group-hover:text-white"
              }`}>
              <MessageSquare size={14} className="shrink-0" /><span className="truncate">{s.title || "New conversation"}</span>
            </button>
            <button aria-label={`Delete ${s.title || "conversation"}`} title="Delete conversation"
              disabled={removeSession.isPending}
              onClick={() => {
                if (window.confirm(`Permanently delete "${s.title || "New conversation"}" and its messages?`)) {
                  setDeleteError("");
                  removeSession.mutate(s.id);
                }
              }}
              className="mr-1 flex shrink-0 items-center gap-1 rounded px-1.5 py-1.5 text-[13px] text-red-100 hover:bg-red-400/20 hover:text-white disabled:cursor-not-allowed disabled:opacity-40">
              <Trash2 size={14} /><span>Delete</span>
            </button>
          </div>
        ))}
        {sessions.isLoading && <p className="px-2 py-1 text-[13px] text-white/60">Loading sessions…</p>}
        {sessions.isError && <p className="px-2 py-1 text-[13px] text-red-200">Could not load sessions.</p>}
        {deleteError && <p className="px-2 py-1 text-[13px] text-red-200" role="alert">{deleteError}</p>}
        {!sessions.isLoading && sessions.data?.length === 0 && <p className="px-2 py-1 text-[13px] text-white/55">No conversations yet</p>}
      </div>}
    </div>
  );
}

function ReferenceProjectItem({ project, sessionId }: { project: Project; sessionId: string }) {
  const qc = useQueryClient();
  const [error, setError] = useState("");
  const remove = useMutation({
    mutationFn: () => api.delete(`/projects/${project.id}`),
    onSuccess: async () => {
      setError("");
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["knowledge-base-session", sessionId] }),
        qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
      ]);
    },
    onError: (e: any) => setError(e.response?.data?.detail ?? "Could not delete reference project."),
  });
  return (
    <div className="group flex items-center rounded-md px-2 py-1 text-[13px] text-white/80 hover:bg-white/5">
      <Folder size={14} className="mr-2 shrink-0" />
      <span className="min-w-0 flex-1 truncate" title={project.name}>{project.name}</span>
      <button
        aria-label={`Delete reference project ${project.name}`}
        title="Delete reference project and its documents"
        disabled={remove.isPending}
        onClick={() => {
          if (window.confirm(`Permanently delete reference project "${project.name}" and its documents?`)) {
            setError("");
            remove.mutate();
          }
        }}
        className="ml-1 rounded px-1 text-red-100 hover:bg-red-400/20 hover:text-white disabled:opacity-40"
      >
        <Trash2 size={13} />
      </button>
      {error && <span className="ml-1 max-w-36 truncate text-xs text-red-200" role="alert" title={error}>{error}</span>}
    </div>
  );
}

function UploadSessionGroup({ uploadSession }: { uploadSession: KnowledgeBaseSession }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { projectId, setProject, setSession, setSelectedDocument, clearChat } = useStore();
  const [deleteError, setDeleteError] = useState("");
  const [expanded, setExpanded] = useState(false);
  const details = useQuery({
    queryKey: ["knowledge-base-session", uploadSession.id],
    queryFn: async () => (await api.get<KnowledgeBaseSession>(`/knowledge-base-sessions/${uploadSession.id}`)).data,
  });
  const removeSession = useMutation({
    mutationFn: () => api.delete<{ deleted_project_ids: string[] }>(`/knowledge-base-sessions/${uploadSession.id}`),
    onSuccess: async ({ data }) => {
      setDeleteError("");
      if (projectId && data.deleted_project_ids.includes(projectId)) {
        setProject(null);
        setSession(null);
        setSelectedDocument(null);
        clearChat();
      }
      if (localStorage.getItem("proposalai.knowledge-base-session") === uploadSession.id) {
        localStorage.removeItem("proposalai.knowledge-base-session");
      }
      for (const id of data.deleted_project_ids) {
        for (const key of ["sessions", "kb-documents", "kb-stats", "docs", "analysis", "deliv", "responses"]) {
          queryClient.removeQueries({ queryKey: [key, id] });
        }
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
        queryClient.invalidateQueries({ queryKey: ["projects"] }),
      ]);
      if (data.deleted_project_ids.includes(projectId ?? "") || window.location.pathname === "/knowledge-base") {
        navigate("/knowledge-base", { replace: true });
      }
    },
    onError: (e: any) => setDeleteError(e.response?.data?.detail ?? "Could not delete Knowledge Base Session."),
  });
  const toggle = () => {
    const next = !expanded;
    setExpanded(next);
  };
  return (
    <div className="mb-2">
      <div className="flex items-center rounded-md hover:bg-white/5">
        <button
          onClick={toggle}
          aria-label={`${expanded ? "Collapse" : "Expand"} ${uploadSession.name}`}
          aria-expanded={expanded}
          className="rounded p-2 text-white/80 hover:text-white"
        >
          {expanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
        </button>
        <button
          onClick={() => {
            localStorage.setItem("proposalai.knowledge-base-session", uploadSession.id);
            navigate(`/knowledge-base?knowledge_base_session_id=${encodeURIComponent(uploadSession.id)}`);
          }}
          title="Open upload session"
          className="min-w-0 flex-1 truncate py-2 pr-2 text-left text-sm font-semibold text-white/90 hover:text-white"
        >
          <Folder size={15} className="mr-2 inline-block" />{uploadSession.name}
        </button>
        <button
          aria-label={`Delete Knowledge Base Session ${uploadSession.name}`}
          title="Delete this Knowledge Base Session and all its reference projects, RFP proposals, conversations, and files"
          disabled={removeSession.isPending}
          onClick={() => {
            if (window.confirm(`Permanently delete "${uploadSession.name}" and all its reference projects, RFP proposals, conversations, documents, and generated deliverables? This cannot be undone.`)) {
              setDeleteError("");
              removeSession.mutate();
            }
          }}
          className="mr-1 rounded p-1.5 text-red-100 hover:bg-red-400/20 hover:text-white disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Trash2 size={14} />
        </button>
      </div>
      {deleteError && <p className="px-2 py-1 text-[13px] text-red-200" role="alert">{deleteError}</p>}
      {expanded && (
        <div className="ml-3 border-l border-white/20 pl-2">
          {details.isLoading && <p className="px-2 py-1 text-[13px] text-white/60">Loading session…</p>}
          {details.isError && <p className="px-2 py-1 text-[13px] text-red-200">Could not load session details.</p>}
          {details.data && (
            <>
              <p className="px-2 pt-2 text-[13px] font-semibold text-white/55">REFERENCE PROJECTS</p>
              {details.data.reference_projects?.map((project) => <ReferenceProjectItem key={project.id} project={project} sessionId={uploadSession.id} />)}
              {details.data.reference_projects?.length === 0 && <p className="px-2 py-1 text-[13px] text-white/50">No reference projects</p>}
              <p className="px-2 pt-2 text-[13px] font-semibold text-white/55">RFP SUB-SESSIONS</p>
              {details.data.rfp_sub_sessions?.map((project) => <ProjectSessions key={project.id} project={project} knowledgeBaseSessionId={uploadSession.id} />)}
              {details.data.rfp_sub_sessions?.length === 0 && <p className="px-2 py-1 text-[13px] text-white/50">No RFP sub-sessions</p>}
            </>
          )}
        </div>
      )}
    </div>
  );
}

export default function App() {
  const [token, setToken] = useState(getApiToken);
  const [authenticated, setAuthenticated] = useState(false);
  const [checking, setChecking] = useState(Boolean(getApiToken()));
  const [input, setInput] = useState("");
  const [error, setError] = useState("");
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!token) return;
    let active = true;
    api.get("/knowledge-base-sessions").then(() => {
      if (active) setAuthenticated(true);
    }).catch(() => {
      if (active) {
        setApiToken("");
        setToken("");
        setError("The saved token was rejected. Enter a valid API token.");
      }
    }).finally(() => {
      if (active) setChecking(false);
    });
    return () => { active = false; };
  }, []);

  const login = async (event: FormEvent) => {
    event.preventDefault();
    const candidate = input.trim();
    if (!candidate) return;
    setChecking(true);
    setError("");
    setApiToken(candidate);
    try {
      await api.get("/knowledge-base-sessions");
      setToken(candidate);
      setAuthenticated(true);
    } catch {
      setApiToken("");
      setError("Invalid API token. Check APP_API_TOKEN on the backend.");
    } finally {
      setChecking(false);
    }
  };

  if (!authenticated) return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
      <form className="card w-full max-w-md space-y-3" onSubmit={login}>
        <h1 className="text-xl font-bold">ProposalAI sign in</h1>
        <p className="text-sm text-slate-600">Enter the backend API token. It is kept only for this browser session.</p>
        <label className="block text-sm font-medium" htmlFor="api-token">API token</label>
        <input id="api-token" type="password" autoComplete="current-password" className="w-full rounded border p-2"
          value={input} onChange={(event) => setInput(event.target.value)} />
        {error && <p className="text-sm text-red-700" role="alert">{error}</p>}
        <button className="btn btn-primary" type="submit" disabled={checking || !input.trim()}>
          {checking ? "Checking…" : "Sign in"}
        </button>
      </form>
    </main>
  );
  return <WorkspaceApp onLogout={() => {
    setApiToken("");
    setToken("");
    setAuthenticated(false);
    setInput("");
    setError("");
    queryClient.clear();
  }} />;
}

function WorkspaceApp({ onLogout }: { onLogout: () => void }) {
  const uploadSessions = useQuery({
    queryKey: ["knowledge-base-sessions"],
    queryFn: async () => (await api.get<KnowledgeBaseSession[]>("/knowledge-base-sessions")).data,
  });
  const navigate = useNavigate();
  const location = useLocation();
  const { setProject, setSession } = useStore();
  const [recentExpanded, setRecentExpanded] = useState(false);
  const isAskPage = location.pathname === "/ask";
  const newProject = () => {
    setProject(null);
    setSession(null);
    navigate("/knowledge-base");
  };
  const toggleRecent = () => {
    const next = !recentExpanded;
    setRecentExpanded(next);
  };
  return (
    <div className="app-shell text-[14px] text-[var(--text-primary)]">
      <aside aria-label="Project navigation" className="techwave-sidebar resizable-panel flex min-h-0 w-[270px] shrink-0 flex-col">
        <div className="sidebar-brand">
          <div className="sidebar-brand-mark" aria-hidden="true"><Sparkles size={20} /></div>
          <div className="min-w-0">
            <p className="sidebar-wordmark">techwave</p>
            <p className="sidebar-product">ProposalAI</p>
            <p className="sidebar-tagline">AI Proposal Workspace</p>
          </div>
        </div>
        <p className="sidebar-kicker">PROPOSAL ACCELERATOR</p>
        <p className="sidebar-section-label">WORKSPACE</p>
        <nav className="sidebar-navigation space-y-1 p-3">
            <NavLink to="/knowledge-base" className={({ isActive }) => `techwave-nav-link ${isActive ? "techwave-nav-active" : ""}`}>
              <UploadCloud size={18} /> <span>Knowledge Base</span>
            </NavLink>
            <NavLink to="/ask" className={({ isActive }) => `techwave-nav-link ${isActive ? "techwave-nav-active" : ""}`}>
              <MessageSquare size={18} /> <span>RFP Workspace</span>
            </NavLink>
        </nav>
        <div className="sidebar-separator" />
        <button onClick={toggleRecent} aria-expanded={recentExpanded} className="sidebar-history-toggle flex items-center gap-2 px-4 py-4 text-left text-sm font-bold">
            {recentExpanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
          <Clock3 size={17} /><span>Recent Sessions</span>
        </button>
        {recentExpanded && <div aria-label="Recent projects and sessions" className="sidebar-history min-h-0 flex-1 overscroll-contain px-3 pb-3">
            {uploadSessions.data?.map((uploadSession) => <UploadSessionGroup key={uploadSession.id} uploadSession={uploadSession} />)}
            {uploadSessions.data?.length === 0 && <p className="px-3 py-2 text-[13px] text-white/60">No Knowledge Base Sessions yet.</p>}
            {uploadSessions.isLoading && <p className="px-3 py-2 text-[13px] text-white/60">Loading sessions…</p>}
        </div>}
        {!recentExpanded && <div className="flex-1" />}
        <div className="sidebar-footer">
          <div className="sidebar-promo">
            <p className="font-semibold">Evidence-led proposals</p>
            <p className="mt-1">Turn complex RFPs into clear, grounded first drafts.</p>
          </div>
          <p className={`sidebar-connection ${uploadSessions.isError ? "is-offline" : "is-online"}`}>
            <span className="sidebar-connection-dot" />
            {uploadSessions.isError ? "Backend unavailable" : uploadSessions.isLoading ? "Connecting…" : "Backend connected"}
          </p>
          <button className="techwave-new-project flex w-full items-center justify-center gap-2 rounded-lg px-3 py-3 text-sm font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2" onClick={newProject}>
              <FolderPlus size={18} /> New Knowledge Base
            </button>
        </div>
      </aside>
      <div className="app-main flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <header className="app-topbar flex min-h-16 shrink-0 items-center justify-between gap-4 px-6 py-3">
          <div className="min-w-0">
            <p className="app-breadcrumb">PROPOSALAI <span>/</span> {isAskPage ? "PROPOSAL WORKSPACE" : "COMPANY CONTENT"}</p>
            <h1 className="truncate text-lg font-bold">{isAskPage ? "RFP Workspace" : "Knowledge Base"}</h1>
          </div>
          <div className="flex items-center gap-3">
            <div className="topbar-brand hidden items-center gap-2 sm:flex">
              <span className="topbar-brand-dot" />
              <span>Techwave AI</span>
            </div>
            <button className="btn" onClick={onLogout}>Sign out</button>
          </div>
        </header>
        <main className="app-route-content flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden overflow-y-auto overscroll-contain">
          <Routes>
            <Route path="/knowledge-base" element={<KnowledgeBase />} />
            <Route path="/ask" element={<Ask />} />
            <Route path="*" element={<Navigate to="/knowledge-base" replace />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
