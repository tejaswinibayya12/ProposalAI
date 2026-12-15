import { create } from "zustand";
import type { Msg } from "./api";

type S = {
  projectId: string | null; projectName: string; sessionId: string | null; selectedDocumentId: string | null;
  setProject: (id: string | null, name?: string) => void; setSession: (id: string | null) => void;
  setSelectedDocument: (id: string | null) => void;
  messages: Msg[]; addMessage: (m: Msg) => void; clearChat: () => void;
  instructions: string; setInstructions: (s: string) => void;
  selected: string[]; setSelected: (s: string[]) => void;
  generationRequest: string[] | null; setGenerationRequest: (s: string[] | null) => void;
};
export const useStore = create<S>((set) => ({
  projectId: localStorage.getItem("proposalai.project"), projectName: localStorage.getItem("proposalai.projectName") ?? "",
  sessionId: localStorage.getItem("proposalai.session"),
  selectedDocumentId: localStorage.getItem("proposalai.selected-document"),
  setProject: (projectId, projectName) => {
    if (projectId) localStorage.setItem("proposalai.project", projectId);
    else localStorage.removeItem("proposalai.project");
    if (projectName) localStorage.setItem("proposalai.projectName", projectName);
    else if (!projectId) localStorage.removeItem("proposalai.projectName");
    set((state) => {
      if (state.projectId !== projectId) localStorage.removeItem("proposalai.selected-document");
      return { projectId, projectName: projectName ?? (projectId ? state.projectName : ""), selectedDocumentId: state.projectId === projectId ? state.selectedDocumentId : null };
    });
  },
  setSession: (sessionId) => { if (sessionId) localStorage.setItem("proposalai.session", sessionId); else localStorage.removeItem("proposalai.session"); set({ sessionId }); },
  setSelectedDocument: (selectedDocumentId) => {
    if (selectedDocumentId) localStorage.setItem("proposalai.selected-document", selectedDocumentId);
    else localStorage.removeItem("proposalai.selected-document");
    set({ selectedDocumentId });
  },
  messages: [], addMessage: (m) => set((s) => ({ messages: [...s.messages, m] })), clearChat: () => set({ messages: [] }),
  instructions: "", setInstructions: (instructions) => set({ instructions }),
  selected: [], setSelected: (selected) => set({ selected }),
  generationRequest: null, setGenerationRequest: (generationRequest) => set({ generationRequest }),
}));
