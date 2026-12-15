import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, ChevronRight, Download, Eye, FileText, Folder, MessageSquare, Plus, UploadCloud } from "lucide-react";
import { api, openProtectedFile, projectDocumentUrl, type KbDoc, type KbStats, type KnowledgeBaseSession } from "../api";

type Project = { id: string; name: string; status: string };
type ProjectDraft = { id?: string; name: string; category: string; docTypeOverride: string; files: File[]; error?: string };
type UploadResult = { filename: string; result: "queued" | "duplicate" | "rejected"; detail?: string };

function uploadMessage(results: UploadResult[]) {
  const issues = results.filter((result) => result.result !== "queued");
  return issues.map((result) => `${result.filename}: ${result.detail ?? result.result}`).join(" · ");
}

const categories = [
  { value: "past_proposal", label: "Past Proposals" },
  { value: "client_document", label: "Client Documents" },
  { value: "vendor_document", label: "Vendor Documents" },
  { value: "methodology", label: "Methodologies" },
  { value: "case_study", label: "Case Studies" },
  { value: "rate_card", label: "Rate Card / Pricing" },
  { value: "other", label: "Other" },
];
const documentTypeOverrides = [
  { value: "", label: "Automatic detection" },
  { value: "client_requirement", label: "Customer RFP / requirements" },
  { value: "capability", label: "Company capability" },
  { value: "methodology", label: "Delivery methodology" },
  { value: "pattern", label: "Architecture pattern" },
  { value: "case_study", label: "Case study" },
  { value: "rate", label: "Rate card" },
  { value: "vendor", label: "Vendor costs" },
  { value: "other", label: "Other" },
];

function createDraft(): ProjectDraft {
  return { name: "", category: "past_proposal", docTypeOverride: "", files: [] };
}

function ProjectUploadCard({
  project,
  sessionId,
  onRemove,
  onUpdate,
}: {
  project: ProjectDraft;
  sessionId: string;
  onRemove: () => void;
  onUpdate: (next: ProjectDraft) => void;
}) {
  const qc = useQueryClient();
  const docs = useQuery({
    queryKey: ["kb-documents", project.id],
    queryFn: async () => (await api.get<KbDoc[]>("/kb/documents", { params: { project_id: project.id } })).data,
    enabled: Boolean(project.id),
    refetchInterval: (query) => query.state.data?.some((d) => ["uploaded", "extracting", "indexing"].includes(d.status)) ? 2000 : false,
  });
  const stats = useQuery({
    queryKey: ["kb-stats", project.id],
    queryFn: async () => (await api.get<KbStats>("/kb/stats", { params: { project_id: project.id } })).data,
    enabled: Boolean(project.id),
    refetchInterval: 3000,
  });
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [documentsExpanded, setDocumentsExpanded] = useState(false);
  const [dragging, setDragging] = useState(false);

  const uploadFiles = async (files: File[], category: string, docTypeOverride: string) => {
    if (!project.id) {
      if (!project.name.trim()) {
        onUpdate({ ...project, error: "Enter a reference project name first." });
        return;
      }
      if (!files.length) {
        onUpdate({ ...project, error: "Choose at least one document." });
        return;
      }
      setUploading(true);
      let createdProjectId: string | undefined;
      try {
        const created = await api.post<Project>("/projects", {
          name: project.name.trim(),
          upload_session_id: sessionId,
          project_type: "reference",
        });
        const projectId = created.data.id;
        createdProjectId = projectId;
        onUpdate({ ...project, id: projectId, error: undefined });
        const form = new FormData();
        form.append("project_id", projectId);
        files.forEach((file) => form.append("files", file));
        form.append("category", category);
        form.append("doc_type_override", docTypeOverride);
        const uploaded = await api.post<UploadResult[]>("/kb/upload", form, {
          headers: { "Content-Type": "multipart/form-data" },
        });
        setDocumentsExpanded(true);
        const message = uploadMessage(uploaded.data);
        onUpdate({ ...project, id: projectId, files: [], error: message || undefined });
        await Promise.all([
          qc.invalidateQueries({ queryKey: ["kb-documents", projectId] }),
          qc.invalidateQueries({ queryKey: ["kb-stats", projectId] }),
          qc.invalidateQueries({ queryKey: ["knowledge-base-session", sessionId] }),
          qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
        ]);
      } catch (e: any) {
        onUpdate({ ...project, id: createdProjectId, error: e.response?.data?.detail ?? "Could not create the reference project or upload documents." });
      } finally {
        setUploading(false);
      }
      return;
    }

    setUploading(true);
    setError("");
    try {
      const form = new FormData();
      form.append("project_id", project.id);
      files.forEach((file) => form.append("files", file));
      form.append("category", category);
      form.append("doc_type_override", docTypeOverride);
      const uploaded = await api.post<UploadResult[]>("/kb/upload", form, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      setDocumentsExpanded(true);
      setError(uploadMessage(uploaded.data));
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["kb-documents", project.id] }),
        qc.invalidateQueries({ queryKey: ["kb-stats", project.id] }),
        qc.invalidateQueries({ queryKey: ["knowledge-base-session", sessionId] }),
        qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
      ]);
    } catch (e: any) {
      setError(e.response?.data?.detail ?? "Could not upload documents.");
    } finally {
      setUploading(false);
    }
  };

  const removeProject = async () => {
    if (project.id) {
      if (!window.confirm(`Permanently delete reference project "${project.name}" and its documents?`)) return;
      try {
        await api.delete(`/projects/${project.id}`);
        await Promise.all([
          qc.invalidateQueries({ queryKey: ["knowledge-base-session", sessionId] }),
          qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
        ]);
      } catch (e: any) {
        setError(e.response?.data?.detail ?? "Could not delete the reference project.");
        return;
      }
    }
    onRemove();
  };

  const removeDocument = async (id: string) => {
    try {
      await api.delete(`/kb/documents/${id}`, { params: { project_id: project.id } });
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["kb-documents", project.id] }),
        qc.invalidateQueries({ queryKey: ["kb-stats", project.id] }),
        qc.invalidateQueries({ queryKey: ["knowledge-base-session", sessionId] }),
        qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
      ]);
    } catch (e: any) {
      setError(e.response?.data?.detail ?? "Could not remove the document.");
    }
  };

  return (
    <section className="card space-y-4">
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
        <label className="form-label min-w-0">
          Reference project name
          <input
            value={project.name}
            onChange={(e) => onUpdate({ ...project, name: e.target.value, error: undefined })}
            disabled={Boolean(project.id)}
            placeholder="e.g. MediCore"
            className="mt-1 w-full px-3 py-2 text-sm disabled:cursor-not-allowed disabled:bg-slate-50"
          />
        </label>
        <button onClick={() => void removeProject()} className="btn self-end text-red-700">
          {project.id ? "Delete project" : "Remove draft"}
        </button>
      </div>

      <div className="grid gap-3 md:grid-cols-[minmax(200px,220px)_minmax(0,1fr)]">
        <div className="space-y-3 rounded-xl border border-[var(--border-color)] bg-[var(--surface-secondary)] p-3">
          <label className="form-label">
            Document category
            <select
              value={project.category}
              onChange={(e) => onUpdate({ ...project, category: e.target.value })}
              className="mt-1 w-full px-3 py-2 text-sm"
            >
              {categories.map((category) => <option key={category.value} value={category.value}>{category.label}</option>)}
            </select>
          </label>
          <label className="form-label">
            Document type override
            <select
              value={project.docTypeOverride}
              onChange={(e) => onUpdate({ ...project, docTypeOverride: e.target.value })}
              className="mt-1 w-full px-3 py-2 text-sm"
            >
              {documentTypeOverrides.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}
            </select>
          </label>
          <p className="form-hint mt-1">Choose the closest source type. Upload one document type at a time for cleaner indexing.</p>
        </div>
        <label
          onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            onUpdate({ ...project, files: Array.from(event.dataTransfer.files), error: undefined });
          }}
          className={`dropzone flex min-h-32 cursor-pointer flex-col items-center justify-center gap-2 px-4 py-5 text-center ${dragging ? "is-dragging" : ""}`}
        >
          <input
            type="file"
            multiple
            accept=".pdf,.docx,.pptx,.xlsx,.txt"
            className="sr-only"
            onChange={(e) => onUpdate({ ...project, files: Array.from(e.target.files ?? []), error: undefined })}
          />
          <UploadCloud size={21} className="text-[var(--techwave-purple-2)]" />
          <span className="text-sm font-semibold text-[var(--text-primary)]">
            {project.files.length ? `${project.files.length} file(s) selected` : "Drop files to add evidence"}
          </span>
          <span className="form-hint">or browse your device · PDF, DOCX, PPTX, XLSX, TXT</span>
        </label>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        {project.id && (
          <div className="flex flex-wrap gap-2">
            <span className="status-pill is-ready">{docs.data?.filter((doc) => doc.status === "ready").length ?? stats.data?.documents ?? 0} indexed</span>
            <span className="status-pill">{docs.data?.filter((doc) => ["uploaded", "extracting", "indexing"].includes(doc.status)).length ?? 0} processing</span>
            {docs.data?.some((doc) => doc.status === "failed") && <span className="status-pill is-failed">{docs.data.filter((doc) => doc.status === "failed").length} failed</span>}
          </div>
        )}
        <button
          disabled={uploading || project.files.length === 0}
          onClick={() => void uploadFiles(project.files, project.category, project.docTypeOverride)}
          className="btn btn-primary ml-auto"
        >
          {uploading ? "Uploading…" : project.id ? "Add Documents" : "Create Project & Upload"}
        </button>
      </div>

      {project.error && <p role="alert" className="text-sm text-red-700">{project.error}</p>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}

      {project.id && (
        <div className="border-t border-[var(--border-color)] pt-3">
          {docs.isLoading && <p className="muted-copy">Loading documents…</p>}
          {docs.isError && <p role="alert" className="text-sm text-red-700">Could not load this project’s documents.</p>}
          {!docs.isLoading && !docs.isError && (
            <div className="mt-3">
              <button
                type="button"
                aria-expanded={documentsExpanded}
                onClick={() => setDocumentsExpanded((expanded) => !expanded)}
                className="btn"
              >
                {documentsExpanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                Uploaded Documents ({docs.data?.length ?? 0})
              </button>
              {documentsExpanded && (
                <>
                  <ul className="mt-2 space-y-2">
                    {docs.data?.map((doc) => (
                      <li key={doc.id} className="document-row flex flex-wrap items-center gap-2 text-sm">
                        <span className="min-w-0 flex-1 break-all font-medium" title={doc.filename}>{doc.filename}</span>
                        <span className="text-xs text-[var(--text-secondary)]">{doc.category.replaceAll("_", " ")}</span>
                        <span className="text-xs text-[var(--techwave-purple-2)]" title={doc.doc_type_override ? `Override: ${doc.doc_type_override}` : "Automatically detected"}>
                          {doc.detected_doc_type?.replaceAll("_", " ") ?? "type pending"}
                        </span>
                        <span className={`status-pill ${doc.status === "ready" ? "is-ready" : doc.status === "failed" ? "is-failed" : ""}`}>{doc.status}</span>
                        {doc.error && <span className="w-full text-xs text-red-700" title={doc.error}>{doc.error}</span>}
                        <div className="ml-auto flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            className="btn px-2 py-1"
                            aria-label={`View ${doc.filename}`}
                            title="View document"
                            onClick={() => void openProtectedFile(projectDocumentUrl(project.id!, doc.id, "knowledge", "preview"), false)
                              .catch(() => setError(`Could not view ${doc.filename}.`))}
                          >
                            <Eye size={15} />
                          </button>
                          <button
                            type="button"
                            className="btn px-2 py-1"
                            aria-label={`Download ${doc.filename}`}
                            title="Download document"
                            onClick={() => void openProtectedFile(projectDocumentUrl(project.id!, doc.id, "knowledge", "download"), true, doc.filename)
                              .catch(() => setError(`Could not download ${doc.filename}.`))}
                          >
                            <Download size={15} />
                          </button>
                          <button type="button" onClick={() => void removeDocument(doc.id)} className="btn px-2 py-1 text-red-700" title="Remove document" aria-label={`Remove ${doc.filename}`}>
                            Remove
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                  {docs.data?.length === 0 && <p className="mt-2 muted-copy">No documents uploaded yet.</p>}
                </>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default function KnowledgeBase() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const urlSessionId = searchParams.get("knowledge_base_session_id") || searchParams.get("upload_session_id");
  const [projects, setProjects] = useState<ProjectDraft[]>([]);
  const initializedForSession = useRef("");
  const [creatingSession, setCreatingSession] = useState(false);
  const [sessionName, setSessionName] = useState("");
  const [sessionError, setSessionError] = useState("");

  const sessions = useQuery({
    queryKey: ["knowledge-base-sessions"],
    queryFn: async () => (await api.get<KnowledgeBaseSession[]>("/knowledge-base-sessions")).data,
  });
  const storedSessionId = localStorage.getItem("proposalai.knowledge-base-session");
  const sessionId = urlSessionId
    || (sessions.data?.some((session) => session.id === storedSessionId) ? storedSessionId : null)
    || sessions.data?.[0]?.id
    || null;
  const session = useQuery({
    queryKey: ["knowledge-base-session", sessionId],
    queryFn: async () => (await api.get<KnowledgeBaseSession>(`/knowledge-base-sessions/${sessionId}`)).data,
    enabled: Boolean(sessionId),
    refetchInterval: (query) => query.state.data?.knowledge_base_status === "building" ? 2000 : false,
  });

  useEffect(() => {
    if (sessionId) localStorage.setItem("proposalai.knowledge-base-session", sessionId);
  }, [sessionId]);

  useEffect(() => {
    if (!sessionId || !session.data) return;
    setProjects((current) => {
      const drafts = current.filter((project) => !project.id);
      const existing = session.data.reference_projects?.map((project) => {
        const previous = current.find((item) => item.id === project.id);
        return { id: project.id, name: project.name, category: previous?.category ?? "past_proposal",
          docTypeOverride: previous?.docTypeOverride ?? "", files: [] };
      }) ?? [];
      if (initializedForSession.current !== sessionId) {
        initializedForSession.current = sessionId;
        return existing.length ? existing : [createDraft()];
      }
      return existing.length ? [...existing, ...drafts] : (drafts.length ? drafts : [createDraft()]);
    });
  }, [session.data, sessionId]);

  const createSession = useMutation({
    mutationFn: async () => (await api.post<KnowledgeBaseSession>("/knowledge-base-sessions", { name: sessionName.trim() })).data,
    onSuccess: async (created) => {
      localStorage.setItem("proposalai.knowledge-base-session", created.id);
      setSessionError("");
      setCreatingSession(false);
      setSessionName("");
      initializedForSession.current = "";
      await qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] });
      navigate(`/knowledge-base?knowledge_base_session_id=${encodeURIComponent(created.id)}`);
    },
    onError: (e: any) => setSessionError(e.response?.data?.detail ?? "Could not create the Knowledge Base Session."),
  });

  const buildKnowledgeBase = useMutation({
    mutationFn: async () => (await api.post(`/knowledge-base-sessions/${sessionId}/build`)).data,
    onSuccess: async () => {
      setSessionError("");
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["knowledge-base-session", sessionId] }),
        qc.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
      ]);
    },
    onError: (e: any) => setSessionError(e.response?.data?.detail ?? "Could not build the Knowledge Base."),
  });

  const projectDocuments = useMemo(
    () => session.data?.reference_projects?.reduce((total, project) => total + project.document_count, 0) ?? 0,
    [session.data],
  );
  const indexedDocuments = useMemo(
    () => session.data?.reference_projects?.reduce((total, project) => total + project.indexed_count, 0) ?? 0,
    [session.data],
  );
  const failedDocuments = useMemo(
    () => session.data?.reference_projects?.reduce((total, project) => total + project.failed_count, 0) ?? 0,
    [session.data],
  );

  const updateProject = (index: number, next: ProjectDraft) => {
    setProjects((current) => current.map((project, i) => i === index ? next : project));
  };

  return (
    <main className="page-section gap-4 px-4 py-4 sm:px-6 sm:py-5">
      <section className="page-hero p-5 sm:p-7">
        <div className="page-hero-content flex flex-wrap items-center justify-between gap-5">
          <div className="max-w-3xl">
            <p className="page-eyebrow"><span className="mr-2 inline-block h-2 w-2 rounded-full bg-[var(--techwave-mint)]" />Techwave · Enterprise Knowledge AI</p>
            <h2 className="mt-2 text-2xl font-bold leading-tight text-[var(--techwave-primary)] sm:text-[1.8rem]">
              A stronger proposal starts with <span className="page-hero-accent">better evidence.</span>
            </h2>
            <p className="mt-2 max-w-2xl text-sm text-[var(--text-secondary)]">
              Manage approved company knowledge that helps ProposalAI create relevant, evidence-backed RFP responses.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-primary shrink-0"
            onClick={() => {
              if (!sessionId) setCreatingSession(true);
              else document.getElementById("reference-projects")?.scrollIntoView({ behavior: "smooth", block: "start" });
            }}
          >
            <UploadCloud size={16} /> {sessionId ? "Add knowledge" : "Create knowledge base"}
          </button>
        </div>
      </section>

      {sessions.data && sessions.data.length > 0 && !creatingSession && (
        <button type="button" className="btn btn-secondary self-start" onClick={() => setCreatingSession(true)}>
          <Plus size={14} /> New Knowledge Base Session
        </button>
      )}

      {(creatingSession || (!sessions.isLoading && sessions.data?.length === 0)) && (
        <form className="card" onSubmit={(e) => { e.preventDefault(); createSession.mutate(); }}>
          <div className="mb-3">
            <h2 className="section-heading">Create Knowledge Base Session</h2>
            <p className="muted-copy mt-1">Start a reference library for one client proposal workspace.</p>
          </div>
          <div className="flex flex-wrap items-end gap-3">
            <label className="form-label min-w-[240px] flex-1">
              Session name
              <input
                value={sessionName}
                onChange={(e) => setSessionName(e.target.value)}
                placeholder="e.g. Proposal Reference Library"
                maxLength={200}
                required
                className="mt-1 w-full px-3 py-2 text-sm"
              />
            </label>
            <button disabled={createSession.isPending} className="btn btn-primary">
              {createSession.isPending ? "Creating…" : "Create Session"}
            </button>
            {sessions.data?.length ? <button type="button" onClick={() => setCreatingSession(false)} className="btn">Cancel</button> : null}
          </div>
          {sessionError && <p role="alert" className="mt-3 text-sm text-red-700">{sessionError}</p>}
        </form>
      )}

      {sessions.isLoading && <div className="card muted-copy">Loading Knowledge Base Sessions…</div>}
      {sessions.isError && <div role="alert" className="card text-sm text-red-700">Could not load Knowledge Base Sessions.</div>}

      {sessions.data && sessions.data.length > 0 && (
        <>
          <section className="card flex flex-wrap items-end justify-between gap-4">
            <label className="form-label min-w-[240px] flex-1 sm:max-w-xl">
              Knowledge Base Session
              <select
                value={sessionId ?? ""}
                onChange={(e) => {
                  const id = e.target.value;
                  if (id) {
                    localStorage.setItem("proposalai.knowledge-base-session", id);
                    navigate(`/knowledge-base?knowledge_base_session_id=${encodeURIComponent(id)}`);
                  }
                }}
                className="mt-1 w-full px-3 py-2.5 text-sm"
              >
                {sessions.data.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </label>
            {session.data && (
              <div className="flex flex-wrap items-center gap-2">
                <span className={`status-pill ${session.data.knowledge_base_status === "ready" ? "is-ready" : session.data.knowledge_base_status === "failed" ? "is-failed" : session.data.knowledge_base_status === "building" ? "is-building" : ""}`}>
                  {session.data.knowledge_base_status === "ready" && <CheckCircle2 size={14} />}
                  Knowledge Base {session.data.knowledge_base_status}
                </span>
                <button
                  type="button"
                  onClick={() => buildKnowledgeBase.mutate()}
                  disabled={buildKnowledgeBase.isPending || session.data.knowledge_base_status === "building" || projectDocuments === 0}
                  className="btn btn-primary"
                >
                  {buildKnowledgeBase.isPending ? "Building…" : session.data.knowledge_base_status === "failed" ? "Retry Build" : "Build Knowledge Base"}
                </button>
              </div>
            )}
            {session.isLoading && <p className="muted-copy">Loading session details…</p>}
            {session.isError && <p role="alert" className="text-sm text-red-700">Could not load this Knowledge Base Session.</p>}
            {(sessionError || buildKnowledgeBase.isError) && <p role="alert" className="w-full text-sm text-red-700">{sessionError || "Could not build the Knowledge Base."}</p>}
          </section>

          {session.data && (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <article className="metric-card">
                <div className="flex items-center justify-between"><span className="metric-label">Reference projects</span><span className="metric-icon"><Folder size={17} /></span></div>
                <p className="metric-value">{session.data.reference_projects?.length ?? 0}</p>
              </article>
              <article className="metric-card">
                <div className="flex items-center justify-between"><span className="metric-label">Reference documents</span><span className="metric-icon"><FileText size={17} /></span></div>
                <p className="metric-value">{projectDocuments}</p>
              </article>
              <article className="metric-card">
                <div className="flex items-center justify-between"><span className="metric-label">Indexed documents</span><span className="metric-icon"><CheckCircle2 size={17} /></span></div>
                <p className="metric-value">{indexedDocuments}</p>
              </article>
              <article className="metric-card">
                <div className="flex items-center justify-between"><span className="metric-label">RFP workspaces</span><span className="metric-icon"><MessageSquare size={17} /></span></div>
                <p className="metric-value">{session.data.rfp_sub_sessions?.length ?? session.data.rfp_session_count ?? 0}</p>
              </article>
            </div>
          )}

          <section id="reference-projects" className="scroll-mt-4">
            <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
              <div>
                <h2 className="section-heading">Reference Projects</h2>
                <p className="muted-copy mt-1">Keep each source project’s documents and metadata grouped independently.</p>
              </div>
              <button type="button" onClick={() => setProjects((current) => [...current, createDraft()])} className="btn btn-secondary">
                <Plus size={14} /> Add Reference Project
              </button>
            </div>
            <div className="space-y-3">
              {projects.map((project, index) => (
                <ProjectUploadCard
                  key={project.id ?? `draft-${index}`}
                  project={project}
                  sessionId={sessionId!}
                  onUpdate={(next) => updateProject(index, next)}
                  onRemove={() => setProjects((current) => current.filter((_, i) => i !== index))}
                />
              ))}
            </div>
          </section>
        </>
      )}
    </main>
  );
}
