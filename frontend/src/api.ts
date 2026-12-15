import axios from "axios";

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000/api/v1";
export const apiBaseUrl = BASE.replace(/\/$/, "");
export const api = axios.create({ baseURL: BASE });
export const getApiToken = () => sessionStorage.getItem("proposalai.api-token") ?? "";
export const setApiToken = (token: string) => {
  if (token) {
    sessionStorage.setItem("proposalai.api-token", token);
    api.defaults.headers.common.Authorization = `Bearer ${token}`;
  } else {
    sessionStorage.removeItem("proposalai.api-token");
    delete api.defaults.headers.common.Authorization;
  }
};
const initialToken = getApiToken();
if (initialToken) api.defaults.headers.common.Authorization = `Bearer ${initialToken}`;
export const authHeaders = (): Record<string, string> => {
  const token = getApiToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
};
export const downloadUrl = (pid: string, did: string) => `/projects/${pid}/deliverables/${did}/download`;
export const previewUrl = (pid: string, did: string) => `/projects/${pid}/deliverables/${did}/preview`;
export const projectDocumentUrl = (pid: string, did: string, kind: "rfp" | "knowledge", action: "preview" | "download") =>
  `/projects/${pid}/${kind === "rfp" ? "documents" : "kb-documents"}/${did}/${action}`;
export async function openProtectedFile(path: string, download: boolean, filename?: string) {
  const previewWindow = download ? null : window.open("about:blank", "_blank");
  if (previewWindow) previewWindow.opener = null;
  try {
    const response = await api.get<Blob>(path, { responseType: "blob" });
    const objectUrl = URL.createObjectURL(response.data);
    if (download) {
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = filename ?? "download";
      anchor.click();
    } else if (previewWindow) {
      previewWindow.location.href = objectUrl;
    } else {
      throw new Error("The browser blocked the preview window.");
    }
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
  } catch (error) {
    previewWindow?.close();
    throw error;
  }
}

export type Doc = { id: string; filename: string; status: string; error?: string; uploaded_at?: string; version?: number };
export type Req = { id: string; description: string; category: string; priority: string; source_document: string; page?: number; section?: string };
export type Rfp = { customer_name: string; customer_background: string; project_name: string; objectives: string[]; requirements: Req[]; scope: string[];
  constraints: string[]; deliverables: string[]; evaluation_criteria: string[]; timeline: string; budget: string };
export type DType = { id: string; label: string; description: string };
export type Deliv = { id: string; type: string; label: string; description: string; filename: string; status: string; validation_status: string;
  validation_issues?: { name: string; detail: string }[]; error?: string };
export type Msg = { role: "user" | "assistant"; content: string; sources?: { source: string; page?: number; section?: string }[]; mode?: string; suggested?: string[] };
// Knowledge base (Upload page)
export type KbDoc = { id: string; filename: string; category: string; status: string; error?: string; chunks: number;
  doc_type_override?: string | null; detected_doc_type?: string | null; uploaded_at: string; version?: number };
export type KbStats = { documents: number; chunks: number; chunks_by_type: Record<string, number>; backend: string };
export type KbHit = { text: string; source: string; page?: number; section?: string; doc_type?: string; score: number };
export type KnowledgeBaseSession = {
  id: string;
  name: string;
  knowledge_base_status: "empty" | "building" | "ready" | "failed";
  created_at?: string;
  updated_at?: string;
  reference_project_count?: number;
  rfp_session_count?: number;
  reference_projects?: Array<{ id: string; name: string; status: string; document_count: number; indexed_count: number; failed_count: number }>;
  rfp_sub_sessions?: Array<{ id: string; name: string; client_name?: string | null; status: string; document_count: number }>;
};
export type ProjectRecord = {
  id: string;
  name: string;
  status: string;
  upload_session_id: string | null;
  project_type: "reference" | "rfp";
  client_name?: string | null;
};
// Draft responses (human review)
export type Cite = { source: string; chunk_id?: string | null; doc_id?: string | null; project_id?: string | null;
  project_name?: string | null; display?: string | null; page?: number | null; section?: string | null };
export type RespItem = { req_id: string; requirement: string; category: string; priority: string; draft: string; edited: string | null; final: string;
  evidence: Cite[]; mapping_status: string; needs_input: boolean; status: "draft" | "approved" | "rejected"; note: string;
  draft_changed_since_approval: boolean };
export type RespList = { items: RespItem[]; summary: { total: number; approved: number; rejected: number; draft: number; needs_input: number } };
