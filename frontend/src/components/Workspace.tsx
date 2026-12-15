import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Download, Eye, Loader2, RefreshCw, XCircle, Trash2 } from "lucide-react";
import { api, apiBaseUrl, authHeaders, downloadUrl, openProtectedFile, previewUrl, projectDocumentUrl, type Doc, type DType, type Deliv, type RespList, type Rfp } from "../api";
import { useStore } from "../store";
import { RfpUpload } from "./AskPanels";

function Fold({ title, children, open = false }: { title: string; children: React.ReactNode; open?: boolean }) {
  const [o, setO] = useState(open);
  return <div className="border-t border-slate-100 py-1"><button className="flex w-full items-center gap-1 py-1 text-left text-sm font-medium" onClick={() => setO(!o)} aria-expanded={o}>
    {o ? <ChevronDown size={14} /> : <ChevronRight size={14} />}{title}</button>{o && <div className="pb-2 pl-5 text-sm">{children}</div>}</div>;
}
const List = ({ items }: { items: string[] }) => (items?.length ? <ul className="list-disc pl-4">{items.map((x, i) => <li key={i}>{x}</li>)}</ul> : <p className="text-slate-500">Not stated in RFP.</p>);

function Overview({ r, pid }: { r: Rfp; pid: string }) {
  const qc = useQueryClient();
  const [drafts, setDrafts] = useState<Record<string, { description: string; category: string; priority: string; source_document: string; page?: number; section?: string }>>({});
  const [newDescription, setNewDescription] = useState("");
  const [error, setError] = useState("");
  const draftFor = (requirement: Rfp["requirements"][number]) => drafts[requirement.id] ?? {
    description: requirement.description, category: requirement.category, priority: requirement.priority, source_document: requirement.source_document,
    page: requirement.page, section: requirement.section,
  };
  const saveRequirement = async (id: string) => {
    setError("");
    try {
      await api.put(`/projects/${pid}/requirements/${id}`, draftFor(r.requirements.find((item) => item.id === id)!));
      setDrafts((value) => { const next = { ...value }; delete next[id]; return next; });
      await qc.invalidateQueries({ queryKey: ["analysis", pid] });
    } catch (e: any) { setError(e.response?.data?.detail ?? "Could not save requirement."); }
  };
  const removeRequirement = async (id: string) => {
    if (!window.confirm(`Delete ${id}?`)) return;
    setError("");
    try {
      await api.delete(`/projects/${pid}/requirements/${id}`);
      await qc.invalidateQueries({ queryKey: ["analysis", pid] });
    } catch (e: any) { setError(e.response?.data?.detail ?? "Could not delete requirement."); }
  };
  const addRequirement = async () => {
    if (!newDescription.trim()) return;
    setError("");
    try {
      await api.post(`/projects/${pid}/requirements`, { description: newDescription.trim(), category: "Functional", priority: "Mandatory", source_document: "User-added" });
      setNewDescription("");
      await qc.invalidateQueries({ queryKey: ["analysis", pid] });
    } catch (e: any) { setError(e.response?.data?.detail ?? "Could not add requirement."); }
  };
  return (
    <section className="card">
      <h2 className="text-sm font-semibold">{r.project_name} <span className="font-normal text-slate-500">- {r.customer_name}</span></h2>
      <p className="mb-1 text-[13px] text-slate-500">{r.requirements.length} requirements extracted. Review before generating.</p>
      <Fold title="RFP Details">
        <Fold title="Business objectives"><List items={r.objectives} /></Fold>
        <Fold title={`Key requirements (${r.requirements.length})`}>
          <div className="space-y-3">
            {r.requirements.map((q) => {
              const draft = draftFor(q);
              return <div key={q.id} className="rounded border border-slate-200 p-2">
                <p className="mb-1 text-xs font-semibold">{q.id}</p>
                <textarea className="w-full rounded border p-1.5 text-xs" rows={2} value={draft.description}
                  onChange={(event) => setDrafts((value) => ({ ...value, [q.id]: { ...draft, description: event.target.value } }))} aria-label={`Requirement ${q.id}`} />
                <div className="mt-1 grid grid-cols-2 gap-1">
                  <input className="rounded border p-1 text-xs" aria-label={`${q.id} category`} value={draft.category}
                    onChange={(event) => setDrafts((value) => ({ ...value, [q.id]: { ...draft, category: event.target.value } }))} />
                  <input className="rounded border p-1 text-xs" aria-label={`${q.id} priority`} value={draft.priority}
                    onChange={(event) => setDrafts((value) => ({ ...value, [q.id]: { ...draft, priority: event.target.value } }))} />
                  <input className="rounded border p-1 text-xs" aria-label={`${q.id} source document`} value={draft.source_document}
                    onChange={(event) => setDrafts((value) => ({ ...value, [q.id]: { ...draft, source_document: event.target.value } }))} />
                  <div className="flex gap-1">
                    <button className="btn px-2 py-1 text-xs" onClick={() => void saveRequirement(q.id)}>Save</button>
                    <button className="btn px-2 py-1 text-xs" onClick={() => void removeRequirement(q.id)}>Delete</button>
                  </div>
                </div>
                {q.page && <p className="mt-1 text-xs text-slate-500">Original location: p.{q.page}{q.section ? ` / ${q.section}` : ""}</p>}
              </div>;
            })}
            <div className="flex gap-2">
              <input className="min-w-0 flex-1 rounded border p-1.5 text-xs" value={newDescription} onChange={(event) => setNewDescription(event.target.value)} placeholder="Add a requirement" />
              <button className="btn px-2 py-1 text-xs" onClick={() => void addRequirement()}>Add</button>
            </div>
            {error && <p className="text-xs text-red-700" role="alert">{error}</p>}
          </div>
        </Fold>
        <Fold title="Scope of work"><List items={r.scope} /></Fold>
        <Fold title="Technical requirements"><List items={r.requirements.filter((q) => /technical|security|integration|platform/i.test(q.category)).map((q) => q.description)} /></Fold>
        <Fold title="Constraints"><List items={r.constraints} /></Fold>
        <Fold title="Expected deliverables"><List items={r.deliverables} /></Fold>
        <Fold title="Evaluation criteria"><List items={r.evaluation_criteria} /></Fold>
        <Fold title="Timeline and budget"><p>Timeline: {r.timeline || "Not stated"}</p><p>Budget: {r.budget || "Not stated"}</p></Fold>
      </Fold>
    </section>
  );
}

function Generate({ pid }: { pid: string }) {
  const qc = useQueryClient(); const { instructions, selected, setSelected, generationRequest, setGenerationRequest } = useStore();
  const selectedDocumentId = useStore((state) => state.selectedDocumentId);
  const types = useQuery({ queryKey: ["types"], queryFn: async () => (await api.get<DType[]>("/deliverable-types")).data });
  const responseReviews = useQuery({
    queryKey: ["responses", pid],
    queryFn: async () => (await api.get<RespList>(`/projects/${pid}/responses`)).data,
  });
  const analysis = qc.getQueryData<{ ready: boolean }>(["analysis", pid]);
  const [events, setEvents] = useState<any[]>([]); const [running, setRunning] = useState(false); const [err, setErr] = useState("");
  const [clearError, setClearError] = useState("");
  const [approving, setApproving] = useState(false); const [approvalError, setApprovalError] = useState("");
  const [rateInputs, setRateInputs] = useState<Record<string, { rate: string; currency: string }>>({});
  const es = useRef<AbortController | null>(null);
  const del = useQuery({ queryKey: ["deliv", pid], queryFn: async () => (await api.get<Deliv[]>(`/projects/${pid}/deliverables`)).data });
  const clear = useMutation({
    mutationFn: () => api.delete(`/projects/${pid}/deliverables`),
    onSuccess: () => {
      setClearError(""); setEvents([]);
      qc.invalidateQueries({ queryKey: ["deliv", pid] });
    },
    onError: (e: any) => setClearError(e.response?.data?.detail ?? "Could not clear generated deliverables."),
  });
  const toggle = (id: string) => setSelected(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  useEffect(() => () => es.current?.abort(), []);

  const listen = () => {
    setRunning(true); setEvents([]); es.current?.abort();
    const controller = new AbortController(); es.current = controller;
    void (async () => {
      let lastEventId = "";
      while (!controller.signal.aborted) {
        try {
          const response = await fetch(`${apiBaseUrl}/projects/${pid}/generation-status`, {
            headers: { ...authHeaders(), ...(lastEventId ? { "Last-Event-ID": lastEventId } : {}) },
            signal: controller.signal,
          });
          if (!response.ok || !response.body) throw new Error(`Generation status connection failed (${response.status}).`);
          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = "";
          while (!controller.signal.aborted) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
            let boundary = buffer.indexOf("\n\n");
            while (boundary >= 0) {
              const block = buffer.slice(0, boundary);
              buffer = buffer.slice(boundary + 2);
              const id = block.split("\n").find((line) => line.startsWith("id:"))?.slice(3).trim();
              const data = block.split("\n").find((line) => line.startsWith("data:"))?.slice(5).trim();
              if (id) lastEventId = id;
              if (data) {
                const event = JSON.parse(data);
                setEvents((previous) => previous.some((old) => old.i === event.i) ? previous : [...previous, event]);
                if (["done", "failed", "awaiting_approval"].includes(event.type)) {
                  controller.abort(); setRunning(false);
                  void qc.invalidateQueries({ queryKey: ["deliv", pid] });
                  void qc.invalidateQueries({ queryKey: ["responses", pid] });
                  return;
                }
              }
              boundary = buffer.indexOf("\n\n");
            }
          }
          if (!controller.signal.aborted) throw new Error("Generation status stream ended unexpectedly.");
        } catch (error) {
          if (controller.signal.aborted) return;
          void qc.invalidateQueries({ queryKey: ["deliv", pid] });
          await new Promise((resolve) => window.setTimeout(resolve, 1000));
        }
      }
    })();
  };
  const start = async (ids: string[]) => {
    setErr("");
    if (!analysis?.ready) return setErr("Upload an RFP and wait until its status is Ready.");
    if (!ids.length) return setErr("Select at least one deliverable.");
    if (ids.includes("rfp_responses") &&
        (!responseReviews.data?.items.length || responseReviews.data.items.some((item) => item.status !== "approved"))) {
      return setErr("The RFP Response Draft requires approved response drafts; review is unavailable in this workspace.");
    }
    const generationInstructions = instructions.trim() || "Generate the selected deliverables using the RFP and verified company evidence. State assumptions and missing information explicitly.";
    try { const url = ids.length === 1 && del.data?.some((d) => d.type === ids[0]) ? `/projects/${pid}/deliverables/${ids[0]}/regenerate` : `/projects/${pid}/generate`;
      await api.post(url, { selected_deliverables: ids, generation_instructions: generationInstructions, assumptions: [], selected_document_id: selectedDocumentId }); listen(); }
    catch (e: any) { setErr(e.response?.data?.detail ?? "Generation failed to start"); }
  };
  useEffect(() => {
    if (!generationRequest) return;
    setSelected(generationRequest);
    setGenerationRequest(null);
    void start(generationRequest);
  }, [generationRequest, setGenerationRequest, setSelected]);
  const approve = async (applyEnteredRates: boolean) => {
    setApproving(true);
    setApprovalError("");
    try {
      const rateOverrides = applyEnteredRates
        ? Object.fromEntries(Object.entries(rateInputs)
          .filter(([, value]) => value.rate.trim() !== "")
          .map(([role, value]) => [role, { rate: Number(value.rate), currency: value.currency }]))
        : {};
      const response = await api.post<{ resumed: boolean }>(`/projects/${pid}/approvals`, {
        approved: true,
        note: applyEnteredRates ? "Apply user-provided rates" : "Proceed at 0 with missing rates flagged",
        rate_overrides: rateOverrides,
      });
      if (!response.data.resumed) {
        setApprovalError("Approval was not accepted. Restart generation and try again.");
        return;
      }
      listen();
    } catch (e: any) {
      setApprovalError(e.response?.data?.detail ?? "Could not approve and resume generation.");
    } finally {
      setApproving(false);
    }
  };
  const last = events[events.length - 1]; const done = events.filter((e) => e.type === "agent_completed"); const failed = events.filter((e) => e.type === "agent_failed");
  const active = [...events].reverse().find((e) => e.type === "agent_started" || e.type === "generating");
  const validationWarning = del.data?.find((d) => d.status === "generated" && d.validation_status === "issues_found");

  return (
    <>
      <section className="card">
        <h2 className="text-sm font-semibold">Select Deliverables <span className="font-normal text-slate-500">({selected.length} selected)</span></h2>
        <details className="group relative mt-2">
          <summary className="flex cursor-pointer list-none items-center justify-between rounded-md border border-[var(--border-color)] bg-white px-3 py-2 text-sm text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--techwave-purple-2)] [&::-webkit-details-marker]:hidden">
            <span>{selected.length ? `${selected.length} deliverable(s) selected` : "Choose deliverables"}</span>
            <ChevronDown size={16} className="transition-transform group-open:rotate-180" />
          </summary>
          <div className="absolute z-20 mt-1 max-h-80 w-full overflow-y-auto rounded-md border border-[var(--border-color)] bg-white p-3 shadow-lg">
            <div className="mb-2 flex justify-end gap-2">
              <button type="button" className="btn" onClick={() => setSelected(types.data?.map((t) => t.id) ?? [])}>Select All</button>
              <button type="button" className="btn" onClick={() => setSelected([])}>Clear Selection</button>
            </div>
            <div className="space-y-1">
              {types.data?.map((t) => (
                <label key={t.id} className={`ask-choice flex cursor-pointer gap-2 p-2 text-sm ${selected.includes(t.id) ? "is-selected" : ""}`}>
                  <input type="checkbox" checked={selected.includes(t.id)} onChange={() => toggle(t.id)} className="mt-1" />
                  <span><span className="font-medium">{t.label}</span><br /><span className="text-xs text-slate-600">{t.description}</span></span>
                </label>
              ))}
            </div>
          </div>
        </details>
        <button className="btn btn-primary mt-3 w-full justify-center" disabled={running} onClick={() => start(selected)}>{running && <Loader2 size={16} className="animate-spin" />} Generate</button>
        {err && <p className="mt-1 text-sm text-red-700" role="alert">{err}</p>}
      </section>

      {events.length > 0 && (
        <section className="card" aria-live="polite">
          <h2 className="text-sm font-semibold">Generation</h2>
          {events[0]?.reused?.length > 0 && <p className="text-xs text-slate-600">Reused earlier results: {events[0].reused.join(", ")}</p>}
          {running && active && <p className="flex items-center gap-1 text-sm"><Loader2 size={14} className="animate-spin" /> {active.type === "generating" ? `Generating: ${active.label}` : `Running agent: ${active.label}`}</p>}
          {done.length > 0 && <p className="mt-1 text-xs text-slate-500">{done.length} steps complete</p>}
          {failed.length > 0 && <ul className="mt-1 space-y-0.5 text-xs">{failed.map((e, i) => <li key={i} className="flex items-center gap-1 text-red-700"><XCircle size={12} /> {e.label}: {e.error}</li>)}</ul>}
          {last?.type === "awaiting_approval" && <div className="mt-2 rounded bg-amber-50 p-3 text-sm">
            <p>Rates are missing for the roles below. Enter a rate and currency, or explicitly continue with those costs set to 0.</p>
            <div className="mt-2 space-y-2">{(last.missing_rates ?? []).map((role: string) => (
              <div key={role} className="grid grid-cols-[1fr_8rem_6rem] items-center gap-2">
                <label htmlFor={`rate-${role}`}>{role}</label>
                <input id={`rate-${role}`} type="number" min="0" step="0.01" className="rounded border border-slate-300 px-2 py-1"
                  value={rateInputs[role]?.rate ?? ""}
                  onChange={(e) => setRateInputs((current) => ({ ...current, [role]: { rate: e.target.value, currency: current[role]?.currency ?? "INR" } }))} />
                <select aria-label={`Currency for ${role}`} className="rounded border border-slate-300 px-2 py-1"
                  value={rateInputs[role]?.currency ?? "INR"}
                  onChange={(e) => setRateInputs((current) => ({ ...current, [role]: { rate: current[role]?.rate ?? "", currency: e.target.value } }))}>
                  {["INR", "USD", "EUR", "GBP"].map((currency) => <option key={currency}>{currency}</option>)}
                </select>
              </div>
            ))}</div>
            <div className="mt-3 flex flex-wrap gap-2">
              <button className="btn btn-primary" disabled={approving || !Object.values(rateInputs).some((value) => value.rate.trim() !== "")}
                onClick={() => approve(true)}>{approving ? "Applying…" : "Apply rates and continue"}</button>
              <button className="btn" disabled={approving} onClick={() => approve(false)}>Proceed at 0</button>
            </div>
            {approvalError && <p className="mt-1 text-sm text-red-700" role="alert">{approvalError}</p>}
          </div>}
          {last?.type === "done" && <p className="mt-1 text-sm text-green-700">Complete.</p>}
        </section>)}

      <section className="card">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">Generated deliverables</h2>
          <button className="btn" disabled={clear.isPending || running || !del.data?.length} onClick={() => clear.mutate()}>
            {clear.isPending ? <Loader2 size={14} className="animate-spin" /> : <Trash2 size={14} />} Clear
          </button>
        </div>
        {clearError && <p className="mt-1 text-sm text-red-700" role="alert">{clearError}</p>}
        {(!del.data || del.data.length === 0) && <p className="mt-1 text-sm text-slate-500">Nothing generated yet. Select deliverables and click Generate.</p>}
        {validationWarning && (
          <div className="mt-2 rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-800" role="alert">
            <p className="font-semibold">Validation issues were found in the generated files:</p>
            {validationWarning.validation_issues?.length ? (
              <ul className="mt-1 list-disc space-y-1 pl-5">
                {validationWarning.validation_issues.map((issue) => (
                  <li key={issue.name}>
                    <span className="font-medium">{issue.name}</span>{issue.detail ? `: ${issue.detail}` : ""}
                  </li>
                ))}
              </ul>
            ) : <p className="mt-1">See the Validation Report for details.</p>}
            <p className="mt-2">Review the Validation Report before using these deliverables.</p>
          </div>
        )}
        <ul className="mt-2">{del.data?.map((d) => (
          <li key={d.id} className="ask-deliverable-item flex flex-wrap items-center justify-between gap-2 text-sm">
            <div className="min-w-0 flex-1"><p className="font-medium">{d.label}</p>
              <p className="text-xs">Status: <b>{d.status}</b> | Validation: <b className={d.validation_status === "passed" ? "text-green-700" : d.validation_status === "issues_found" ? "text-red-700" : "text-amber-700"}>{d.validation_status.replace("_", " ")}</b>{d.error && <span className="text-red-700"> | {d.error}</span>}</p></div>
            <div className="ask-actions flex gap-1">
              <button className="btn" aria-label={`Preview ${d.label}`} title="Preview" onClick={() => void openProtectedFile(previewUrl(pid, d.id), false).catch(() => setErr("Could not open this deliverable."))}><Eye size={15} /></button>
              <button className="btn" aria-label={`Download ${d.label}`} title="Download" onClick={() => void openProtectedFile(downloadUrl(pid, d.id), true, d.filename).catch(() => setErr("Could not download this deliverable."))}><Download size={15} /></button>
              <button className="btn" aria-label={`Regenerate ${d.label}`} title="Regenerate" disabled={running} onClick={() => start([d.type])}><RefreshCw size={15} /></button>
            </div>
          </li>))}</ul>
      </section>
    </>
  );
}

const STATUS_LABEL: Record<string, string> = {
  uploaded: "Uploaded",
  extracting: "Extracting",
  analyzing: "Analyzing",
  indexing: "Indexing",
  ready: "Ready",
  failed: "Failed",
};

export default function Workspace({ pid, projectName }: { pid: string; projectName: string }) {
  const selectedDocumentId = useStore((state) => state.selectedDocumentId);
  const setSelectedDocument = useStore((state) => state.setSelectedDocument);
  const rfpDocs = useQuery({
    queryKey: ["docs", pid],
    queryFn: async () => (await api.get<Doc[]>(`/projects/${pid}/documents`)).data,
    refetchInterval: (query) => query.state.data?.some((doc) => !["ready", "failed"].includes(doc.status)) ? 1500 : false,
  });
  const analysis = useQuery({
    queryKey: ["analysis", pid],
    queryFn: async () => (await api.get(`/projects/${pid}/analysis`)).data as { ready: boolean; rfp: Rfp | null; errors: { error: string }[] },
    refetchInterval: (query) => query.state.data?.ready ? false : 2000,
  });
  const docs = rfpDocs.data ?? [];
  const hasRfp = docs.length > 0;
  const ready = Boolean(hasRfp && analysis.data?.ready && analysis.data.rfp);

  useEffect(() => {
    if (rfpDocs.isLoading || rfpDocs.isError) return;
    const defaultDocumentId = docs[0]?.id ?? null;
    if ((!selectedDocumentId || !docs.some((doc) => doc.id === selectedDocumentId)) && selectedDocumentId !== defaultDocumentId) {
      setSelectedDocument(defaultDocumentId);
    }
  }, [docs, rfpDocs.isError, rfpDocs.isLoading, selectedDocumentId, setSelectedDocument]);

  return (
    <div className="ask-workspace-content space-y-2 p-2 sm:p-3">
      <section className="card">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-sm font-semibold">Client RFP · {projectName}</h2>
          {hasRfp && (
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-600">{docs.length} document(s)</span>
              <button className="btn" onClick={() => void openProtectedFile(projectDocumentUrl(pid, docs[0].id, "rfp", "preview"), false).catch(() => window.alert("Could not open this RFP."))}><Eye size={14} /> Preview RFP</button>
            </div>
          )}
        </div>
        <p className="mt-1 text-xs text-slate-600">Reference material from the parent Knowledge Base is retrieved automatically.</p>
        {rfpDocs.isLoading ? (
          <p className="mt-2 text-sm text-slate-600">Loading uploaded RFP documents…</p>
        ) : rfpDocs.isError ? (
          <p className="mt-2 text-sm text-red-700" role="alert">Could not load this project&apos;s RFP documents.</p>
        ) : hasRfp ? (
          <ul className="mt-2 divide-y divide-violet-100">
            {docs.map((doc) => (
              <li key={doc.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                <span className="min-w-0 break-all font-medium">{doc.filename}</span>
                <div className="flex items-center gap-2">
                  <span className={`rounded-full px-2 py-0.5 text-xs ${doc.status === "ready" ? "bg-green-100 text-green-800" : doc.status === "failed" ? "bg-red-100 text-red-800" : "bg-violet-100 text-violet-800"}`}>
                    {STATUS_LABEL[doc.status] ?? doc.status}
                  </span>
                  {doc.id !== docs[0]?.id && <button className="btn" onClick={() => void openProtectedFile(projectDocumentUrl(pid, doc.id, "rfp", "preview"), false).catch(() => window.alert("Could not open this RFP."))}><Eye size={14} /> Preview</button>}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-sm text-slate-600">No client RFP documents are attached yet.</p>
        )}
      </section>
      {!rfpDocs.isLoading && !rfpDocs.isError && !hasRfp && <RfpUpload pid={pid} />}
      {hasRfp && !ready && (
        <section className="card flex items-center gap-2 text-sm" role="status">
          {analysis.isError || analysis.data?.errors?.length || docs.every((doc) => doc.status === "failed")
            ? <XCircle size={17} className="text-red-700" />
            : <Loader2 size={17} className="animate-spin text-[var(--techwave-purple-2)]" />}
          <span>{analysis.isError ? "Could not load RFP analysis status."
            : analysis.data?.errors?.[0]?.error ?? (docs.every((doc) => doc.status === "failed") ? docs.find((doc) => doc.error)?.error : "Processing the uploaded RFP. Details and generation will appear when analysis is complete.")}</span>
        </section>
      )}
      {ready && analysis.data?.rfp && <>
        <Overview r={analysis.data.rfp} pid={pid} />
        <Generate pid={pid} />
      </>}
    </div>
  );
}
