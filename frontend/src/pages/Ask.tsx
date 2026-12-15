import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { MessageSquare, PanelRightOpen, UploadCloud } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type KnowledgeBaseSession, type ProjectRecord } from "../api";
import { useStore } from "../store";
import { ChatPanel } from "../components/AskPanels";
import Workspace from "../components/Workspace";

const knowledgeBaseStorageKey = "proposalai.knowledge-base-session";

export default function Ask() {
  const { projectId, projectName, sessionId, setProject, setSession, setSelectedDocument, clearChat } = useStore();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [chatOpen, setChatOpen] = useState(false);
  const [creatingRfp, setCreatingRfp] = useState(!projectId);
  const [knowledgeBaseId, setKnowledgeBaseId] = useState(() => localStorage.getItem(knowledgeBaseStorageKey) ?? "");
  const [rfpFiles, setRfpFiles] = useState<File[]>([]);
  const [rfpName, setRfpName] = useState("");
  const [clientName, setClientName] = useState("");
  const [rfpError, setRfpError] = useState("");
  const [suggestingName, setSuggestingName] = useState(false);
  const [draggingRfp, setDraggingRfp] = useState(false);

  const project = useQuery({
    queryKey: ["project", projectId],
    enabled: Boolean(projectId),
    queryFn: async () => (await api.get<ProjectRecord>(`/projects/${projectId}`)).data,
  });
  const knowledgeBases = useQuery({
    queryKey: ["knowledge-base-sessions"],
    queryFn: async () => (await api.get<KnowledgeBaseSession[]>("/knowledge-base-sessions")).data,
  });
  const sessions = useQuery({
    queryKey: ["sessions", projectId],
    enabled: Boolean(projectId) && project.data?.project_type === "rfp",
    queryFn: async () => (await api.get<{ id: string; selected_document_id?: string | null }[]>(`/projects/${projectId}/sessions`)).data,
  });

  const readyKnowledgeBases = knowledgeBases.data?.filter((item) => item.knowledge_base_status === "ready") ?? [];
  const preferredKnowledgeBaseId = readyKnowledgeBases[0]?.id ?? knowledgeBases.data?.[0]?.id ?? "";
  const selectedKnowledgeBase = knowledgeBases.data?.find((item) => item.id === knowledgeBaseId);
  const activeRfpProject = project.data?.project_type === "rfp" ? project.data : null;

  useEffect(() => {
    if (project.data?.project_type === "reference") {
      setProject(null);
      setSession(null);
      setSelectedDocument(null);
      navigate("/knowledge-base", { replace: true });
    } else if (activeRfpProject) {
      setProject(activeRfpProject.id, activeRfpProject.name);
      if (activeRfpProject.upload_session_id) {
        setKnowledgeBaseId(activeRfpProject.upload_session_id);
        localStorage.setItem(knowledgeBaseStorageKey, activeRfpProject.upload_session_id);
      }
    }
  }, [activeRfpProject, project.data?.project_type, setProject, setSession, setSelectedDocument, navigate]);

  useEffect(() => {
    if (activeRfpProject?.upload_session_id || !knowledgeBases.data?.length) return;
    const storedIsValid = knowledgeBases.data.some((item) => item.id === knowledgeBaseId);
    if (storedIsValid) return;
    setKnowledgeBaseId(preferredKnowledgeBaseId);
    localStorage.setItem(knowledgeBaseStorageKey, preferredKnowledgeBaseId);
  }, [activeRfpProject?.upload_session_id, knowledgeBases.data, knowledgeBaseId, preferredKnowledgeBaseId]);

  useEffect(() => {
    if (!sessions.data) return;
    const active = sessions.data.find((item) => item.id === sessionId) ?? sessions.data[0];
    if (active?.id !== sessionId) setSession(active?.id ?? null);
    setSelectedDocument(active?.selected_document_id ?? null);
  }, [sessions.data, sessionId, setSession, setSelectedDocument]);

  const suggestRfpName = async (file: File) => {
    if (!knowledgeBaseId) {
      setRfpError("Select a Knowledge Base Session to suggest an RFP name.");
      return;
    }
    setSuggestingName(true);
    setRfpError("");
    try {
      const form = new FormData();
      form.append("file", file);
      const response = await api.post<{ suggested_name: string; client_name: string }>(
        `/knowledge-base-sessions/${knowledgeBaseId}/rfp-name-suggestion`,
        form,
      );
      setRfpName(response.data.suggested_name);
      setClientName(response.data.client_name);
    } catch (e: any) {
      setRfpError(e.response?.data?.detail ?? "Could not suggest a name from this RFP. Enter one manually.");
    } finally {
      setSuggestingName(false);
    }
  };

  const applyRfpFiles = (files: File[]) => {
    setRfpFiles(files);
    setRfpName("");
    setClientName("");
    setRfpError("");
    if (files[0]) void suggestRfpName(files[0]);
  };

  const createRfp = useMutation({
    mutationFn: async () => {
      if (!knowledgeBaseId || selectedKnowledgeBase?.knowledge_base_status !== "ready") {
        throw new Error("Select a prepared Knowledge Base before uploading an RFP.");
      }
      if (!rfpFiles.length || !rfpName.trim()) throw new Error("Choose an RFP document and enter a proposal name.");
      const form = new FormData();
      form.append("name", rfpName.trim());
      if (clientName.trim()) form.append("client_name", clientName.trim());
      rfpFiles.forEach((file) => form.append("files", file));
      return (await api.post<ProjectRecord>(`/knowledge-base-sessions/${knowledgeBaseId}/rfp-sessions`, form, {
        headers: { "Content-Type": "multipart/form-data" },
      })).data;
    },
    onSuccess: async (created) => {
      localStorage.setItem(knowledgeBaseStorageKey, knowledgeBaseId);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["knowledge-base-sessions"] }),
        queryClient.invalidateQueries({ queryKey: ["knowledge-base-session", knowledgeBaseId] }),
      ]);
      setProject(created.id, created.name);
      setSession(null);
      setSelectedDocument(null);
      clearChat();
      setRfpFiles([]);
      setRfpName("");
      setClientName("");
      setRfpError("");
      setCreatingRfp(false);
    },
    onError: (e: any) => setRfpError(e.response?.data?.detail ?? e.message ?? "Could not create the RFP sub-session."),
  });

  const hasProjectSelection = Boolean(projectId);
  const showWorkspace = Boolean(activeRfpProject && !creatingRfp);
  const projectError = project.isError ? "The selected RFP sub-session could not be found." : "";

  return (
    <main className="ask-page">
      <header className="workspace-toolbar flex min-h-14 shrink-0 items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <div className="min-w-0">
          {activeRfpProject && !creatingRfp ? (
            <>
              <p className="page-eyebrow">Active proposal workspace</p>
              <h2 className="truncate text-base font-bold text-[var(--techwave-primary)]">{activeRfpProject.name}</h2>
            </>
          ) : (
            <>
              <p className="page-eyebrow">New proposal</p>
              <h2 className="truncate text-base font-bold text-[var(--techwave-primary)]">Start with a client RFP</h2>
            </>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {hasProjectSelection && (
            <button
              className="btn btn-primary"
              onClick={() => {
                setRfpError("");
                setCreatingRfp((open) => !open);
              }}
            >
              {creatingRfp ? "Cancel" : "New proposal"}
            </button>
          )}
          {showWorkspace && (
            <button className="btn" onClick={() => setChatOpen((open) => !open)} aria-expanded={chatOpen} aria-controls="ask-chat-panel">
              {chatOpen ? <MessageSquare size={16} /> : <PanelRightOpen size={16} />}
              {chatOpen ? "Hide Chat" : "Open Chat"}
            </button>
          )}
        </div>
      </header>

      {projectError && !creatingRfp && <div className="bg-red-50 p-3 text-sm text-red-800" role="alert">{projectError}</div>}

      {creatingRfp || !hasProjectSelection ? (
        <section aria-label="Create proposal from RFP" className="flex-none bg-white px-4 py-6 sm:px-6">
          <form
            className="ask-create-card mx-auto w-full max-w-3xl bg-white p-4 sm:p-6"
            onSubmit={(event) => {
              event.preventDefault();
              setRfpError("");
              createRfp.mutate();
            }}
          >
            <p className="page-eyebrow">Upload client RFP</p>
            <h2 className="mt-1 text-xl font-bold text-[var(--text-primary)]">Create a proposal from a client RFP</h2>
            <p className="mt-1 text-sm text-[var(--text-secondary)]">Choose a built Knowledge Base. Its reference documents will be available to this proposal without mixing them with the client RFP.</p>

            <label className="mt-5 block">
              <span className="mb-1 block text-sm font-medium text-[var(--text-primary)]">Knowledge Base Session</span>
              <select
                value={knowledgeBaseId}
                onChange={(event) => {
                  setKnowledgeBaseId(event.target.value);
                  localStorage.setItem(knowledgeBaseStorageKey, event.target.value);
                  setRfpError("");
                  setRfpName("");
                  setClientName("");
                }}
                className="w-full rounded-lg border border-[var(--border-color)] bg-white px-3 py-2.5 text-sm text-[var(--text-primary)]"
                required
              >
                <option value="" disabled>Select a Knowledge Base</option>
                {(knowledgeBases.data ?? []).map((item) => (
                  <option key={item.id} value={item.id} disabled={item.knowledge_base_status !== "ready"}>
                    {item.name} {item.knowledge_base_status !== "ready" ? `(${item.knowledge_base_status})` : ""}
                  </option>
                ))}
              </select>
              {selectedKnowledgeBase && (
                <span className="mt-1 block text-xs text-[var(--text-secondary)]">
                  Status: {selectedKnowledgeBase.knowledge_base_status}
                </span>
              )}
            </label>

            <label className="mt-4 block">
              <span className="mb-1 block text-sm font-medium text-[var(--text-primary)]">Client RFP documents</span>
              <div
                onDragOver={(event) => { event.preventDefault(); setDraggingRfp(true); }}
                onDragLeave={() => setDraggingRfp(false)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDraggingRfp(false);
                  applyRfpFiles(Array.from(event.dataTransfer.files));
                }}
                className={`ask-dropzone mt-1 flex min-h-28 cursor-pointer flex-col items-center justify-center gap-2 px-4 py-4 text-center ${draggingRfp ? "is-dragging" : ""}`}
              >
                <input
                  type="file"
                  multiple
                  accept=".pdf,.docx,.pptx,.xlsx,.txt"
                  required
                  onChange={(event) => applyRfpFiles(Array.from(event.target.files ?? []))}
                  className="sr-only"
                />
                <UploadCloud size={24} className="text-[var(--techwave-purple-2)]" />
                <span className="text-sm font-semibold text-[var(--text-primary)]">{rfpFiles.length ? `${rfpFiles.length} document(s) selected` : "Drop client RFP files here"}</span>
                <span className="form-hint">or browse your device · PDF, DOCX, PPTX, XLSX, TXT</span>
              </div>
            </label>
            <button
              type="button"
              disabled={!rfpFiles.length || suggestingName}
              onClick={() => rfpFiles[0] && void suggestRfpName(rfpFiles[0])}
              className="ask-quiet-button mt-2"
            >
              {suggestingName ? "Reading RFP…" : "Suggest proposal name"}
            </button>

            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label>
                <span className="mb-1 block text-sm font-medium text-[var(--text-primary)]">Proposal name</span>
                <input
                  value={rfpName}
                  onChange={(event) => setRfpName(event.target.value)}
                  required
                  maxLength={200}
                  placeholder="e.g. Healthcare Analytics Platform"
                  className="mt-1 w-full px-3 py-2 text-sm"
                />
              </label>
              <label>
                <span className="mb-1 block text-sm font-medium text-[var(--text-primary)]">Client name (optional)</span>
                <input
                  value={clientName}
                  onChange={(event) => setClientName(event.target.value)}
                  maxLength={200}
                  placeholder="Client organization"
                  className="mt-1 w-full px-3 py-2 text-sm"
                />
              </label>
            </div>
            {rfpFiles.length > 0 && <p className="mt-2 text-xs text-[var(--text-secondary)]">{rfpFiles.length} document(s) selected</p>}
            {knowledgeBases.isLoading && <p className="mt-3 text-sm text-[var(--text-secondary)]">Loading Knowledge Base Sessions…</p>}
            {knowledgeBases.isError && <p role="alert" className="mt-3 text-sm text-red-700">Could not load Knowledge Base Sessions.</p>}
            {!knowledgeBases.isLoading && readyKnowledgeBases.length === 0 && (
              <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                Build a Knowledge Base on the Upload page before creating a proposal.
                <button type="button" className="ml-2 font-semibold underline" onClick={() => navigate("/knowledge-base")}>Go to Upload</button>
              </div>
            )}
            {rfpError && <p role="alert" className="mt-3 text-sm text-red-700">{rfpError}</p>}
            <div className="mt-5 flex flex-wrap gap-2">
              <button
                disabled={createRfp.isPending || !rfpFiles.length || !rfpName.trim() || selectedKnowledgeBase?.knowledge_base_status !== "ready"}
                className="btn btn-primary"
              >
                {createRfp.isPending ? "Creating Proposal…" : "Create Proposal"}
              </button>
              {hasProjectSelection && <button type="button" onClick={() => setCreatingRfp(false)} className="btn">Cancel</button>}
            </div>
          </form>
        </section>
      ) : project.isLoading ? (
        <p className="p-5 text-sm text-[var(--text-secondary)]">Loading proposal session…</p>
      ) : showWorkspace ? (
        <div className="relative flex min-w-0 flex-none bg-white">
          <section aria-label="Ask workspace" className="ask-workspace min-w-0 flex-1">
            <Workspace pid={projectId!} projectName={activeRfpProject?.name ?? projectName} />
          </section>
          {chatOpen && <div className="absolute inset-x-0 top-0 z-10 h-[min(70dvh,520px)] bg-black/20 md:hidden" onClick={() => setChatOpen(false)} aria-hidden="true" />}
          {chatOpen && (
            <aside id="ask-chat-panel" className="resizable-panel absolute right-0 top-0 z-20 flex h-[min(70dvh,520px)] w-[min(92vw,380px)] min-w-0 shadow-xl md:w-[360px] lg:sticky lg:top-0 lg:h-[calc(100dvh-4rem)] lg:max-h-none lg:bottom-auto lg:self-start lg:z-auto lg:shadow-none">
              <ChatPanel pid={projectId!} onClose={() => setChatOpen(false)} />
            </aside>
          )}
        </div>
      ) : (
        <div className="p-5 text-sm text-[var(--text-secondary)]" role="alert">
          Select an RFP proposal from Recent Sessions, or create one using a prepared Knowledge Base.
        </div>
      )}
    </main>
  );
}
