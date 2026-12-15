import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, PanelRightClose, Send, UploadCloud, X } from "lucide-react";
import { api } from "../api";
import { useStore } from "../store";
import MarkdownText from "./MarkdownText";

export function RfpUpload({ pid, hasDocuments = false }: { pid: string; hasDocuments?: boolean }) {
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState<number | null>(null);
  const [drag, setDrag] = useState(false);
  const [error, setError] = useState("");

  const addFiles = (selected: FileList | File[]) => setFiles((current) => {
    const merged = [...current, ...Array.from(selected)];
    return merged.filter((file, index) => merged.findIndex((other) =>
      other.name === file.name && other.size === file.size && other.lastModified === file.lastModified) === index);
  });

  const upload = async () => {
    if (!files.length) return;
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    setError("");
    setProgress(0);
    try {
      await api.post(`/projects/${pid}/upload-rfp`, form, {
        onUploadProgress: (event) => setProgress(Math.round((event.loaded * 100) / (event.total ?? 1))),
      });
      setFiles([]);
      qc.invalidateQueries({ queryKey: ["docs", pid] });
      qc.invalidateQueries({ queryKey: ["analysis", pid] });
    } catch (e: any) {
      setError(e.response?.data?.detail ?? "Upload failed.");
    } finally {
      setProgress(null);
      if (input.current) input.current.value = "";
    }
  };

  return (
    <section className={`card ${hasDocuments ? "p-3" : "mx-auto max-w-3xl p-6 sm:p-8"}`}>
      <h2 className={`${hasDocuments ? "mb-2 text-sm" : "mb-2 text-xl"} font-semibold`}>
        {hasDocuments ? "Add RFP documents" : "Upload an RFP"}
      </h2>
      {!hasDocuments && <p className="mb-5 text-sm text-slate-600">Upload a Request for Proposal to extract its requirements and prepare project deliverables.</p>}
      <div
        onDragOver={(event) => { event.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(event) => { event.preventDefault(); setDrag(false); addFiles(event.dataTransfer.files); }}
        className={`flex flex-col items-center gap-2 rounded-md border-2 border-dashed p-5 text-center text-sm ${drag ? "border-blue-500 bg-blue-50" : "border-slate-300"}`}
      >
        <UploadCloud size={hasDocuments ? 22 : 32} className="text-[var(--techwave-purple-2)]" />
        <p>Drag and drop files here</p>
        <p className="text-[13px] text-slate-600">PDF, DOCX, PPTX, XLSX, or TXT</p>
        <button className="btn" type="button" onClick={() => input.current?.click()}>Browse Files</button>
        <input ref={input} type="file" multiple hidden accept=".pdf,.docx,.pptx,.xlsx,.txt,.zip"
          onChange={(event) => event.target.files && addFiles(event.target.files)} />
      </div>
      {files.length > 0 && (
        <ul className="mt-3 space-y-1">
          {files.map((file, index) => (
            <li key={`${file.name}-${file.lastModified}`} className="flex items-center justify-between rounded bg-slate-50 px-2 py-1 text-sm">
              <span className="truncate">{file.name}</span>
              <button aria-label={`Remove ${file.name}`} onClick={() => setFiles((all) => all.filter((_, n) => n !== index))}><X size={14} /></button>
            </li>
          ))}
        </ul>
      )}
      {progress !== null && <div className="mt-2 h-1.5 rounded bg-slate-200"><div className="h-1.5 rounded bg-blue-600" style={{ width: `${progress}%` }} /></div>}
      {error && <p className="mt-2 text-sm text-red-700" role="alert">{error}</p>}
      <div className="mt-3 flex justify-end">
        <button className="btn btn-primary" disabled={!files.length || progress !== null} onClick={upload}>
          {progress !== null && <Loader2 size={14} className="animate-spin" />} Upload RFP
        </button>
      </div>
    </section>
  );
}

export function ChatPanel({ pid, onClose }: { pid: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { messages, addMessage, clearChat, instructions, selected, sessionId, selectedDocumentId, setSession, setGenerationRequest } = useStore();
  const [text, setText] = useState("");
  const [historyError, setHistoryError] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const messagesContainer = useRef<HTMLDivElement>(null);

  useEffect(() => {
    clearChat();
    setHistoryError("");
    if (!sessionId) return;
    let active = true;
    api.get<{ role: "user" | "assistant"; content: string; sources?: { source: string; page?: number; section?: string }[] }[]>(`/sessions/${sessionId}/messages`)
      .then((response) => {
        if (active) response.data.forEach((message) => addMessage({ role: message.role, content: message.content, sources: message.sources }));
      })
      .catch((e: any) => {
        if (active) {
          clearChat();
          setHistoryError(e.response?.data?.detail ?? "Could not restore this conversation.");
        }
      });
    return () => { active = false; };
  }, [pid, sessionId, clearChat, addMessage]);

  const send = useMutation({
    mutationFn: async (message: string) => (await api.post(`/projects/${pid}/chat`, {
      message,
      history: messages.map(({ role, content }) => ({ role, content })),
      instructions,
      selected_deliverables: selected,
      session_id: sessionId,
      selected_document_id: selectedDocumentId,
    })).data,
    onSuccess: (response) => {
      qc.invalidateQueries({ queryKey: ["sessions", pid] });
      if (sessionId !== response.session_id) setSession(response.session_id);
      addMessage({ role: "assistant", content: response.answer, sources: response.sources, mode: response.mode, suggested: response.suggested_deliverables });
    },
    onError: (e: any) => addMessage({ role: "assistant", content: `Error: ${e.response?.data?.detail ?? e.message}` }),
  });

  useEffect(() => {
    const container = messagesContainer.current;
    if (container) container.scrollTop = container.scrollHeight;
  }, [messages.length, send.isPending]);

  const submit = (message: string) => {
    if (!message.trim() || send.isPending) return;
    addMessage({ role: "user", content: message });
    send.mutate(message);
    setText("");
    if (input.current) input.current.style.height = "40px";
  };

  return (
    <section aria-label="Chat panel" className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden border-l border-violet-100 bg-white">
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-violet-100 px-4">
        <h2 className="text-sm font-semibold">Chat</h2>
        <button className="rounded p-1.5 hover:bg-violet-50" aria-label="Collapse chat panel" onClick={onClose}><PanelRightClose size={17} /></button>
      </header>
      <div ref={messagesContainer} aria-label="Chat messages" className="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain p-3" aria-live="polite">
        {historyError && <p className="rounded-md bg-red-50 p-2 text-sm text-red-700" role="alert">{historyError}</p>}
        {messages.length === 0 && <p className="mr-8 rounded-md bg-violet-50 p-3 text-sm text-slate-700">Ask a question about the project documents.</p>}
        {messages.map((message, index) => (
          <div key={index} className={`rounded-md p-2 text-sm ${message.role === "user" ? "ml-8 bg-blue-50" : "mr-8 bg-slate-100"}`}>
            {message.role === "assistant"
              ? <MarkdownText text={message.content} />
              : <p className="whitespace-pre-wrap break-words leading-6">{message.content}</p>}
            {message.sources && message.sources.length > 0 && (
              <details className="mt-1 text-[13px] text-slate-600">
                <summary>Sources ({message.sources.length})</summary>
                <ul>{message.sources.map((source, i) => <li key={i}>{source.source}{source.page ? `, p.${source.page}` : ""}{source.section ? ` - ${source.section}` : ""}</li>)}</ul>
              </details>
            )}
            {message.role === "assistant" && message.suggested?.length ? (
              <button className="btn mt-2" onClick={() => setGenerationRequest(message.suggested!)}>
                Generate {message.suggested.join(", ").replaceAll("_", " ")}?
              </button>
            ) : null}
          </div>
        ))}
        {send.isPending && <p className="flex items-center gap-1 text-[13px] text-slate-500"><Loader2 size={12} className="animate-spin" /> Retrieving evidence and answering...</p>}
      </div>
      <div className="flex shrink-0 items-end gap-2 border-t border-violet-100 p-3">
        <textarea
          ref={input}
          className="max-h-32 min-h-10 flex-1 resize-none rounded-md border border-slate-300 p-2 text-sm"
          rows={1}
          value={text}
          placeholder="Type a message..."
          onChange={(event) => {
            setText(event.target.value);
            event.currentTarget.style.height = "auto";
            event.currentTarget.style.height = `${Math.min(event.currentTarget.scrollHeight, 128)}px`;
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              submit(text);
            }
          }}
        />
        <button className="btn btn-primary h-10 w-10 justify-center p-0" aria-label="Send" onClick={() => submit(text)} disabled={send.isPending}>
          <Send size={16} />
        </button>
      </div>
    </section>
  );
}
