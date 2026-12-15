import json, math, time
from pathlib import Path
from pydantic import BaseModel, ValidationError
from .. import llm

DEFS = Path(__file__).parent / "definitions"
MAX_INPUT_TOKENS = 14000


def _transient_error(error):
    name = type(error).__name__.casefold()
    status = getattr(error, "status_code", None)
    return (
        isinstance(error, (TimeoutError, ConnectionError))
        or any(token in name for token in ("timeout", "ratelimit", "connectionerror"))
        or status == 429
        or isinstance(status, int) and status >= 500
    )


def _schema_error(error):
    return isinstance(error, ValidationError) or "outputparser" in type(error).__name__.casefold()


class BaseAgent:
    name: str = ""
    definition: str = ""            # markdown file name in definitions/
    state_key: str = ""             # where output is stored in ProposalState
    Out: type[BaseModel]
    uses_llm: bool = True
    allowed_tools: tuple = ()
    max_retries = 3

    def __init__(self):
        self.instructions = (DEFS / self.definition).read_text(encoding="utf-8")   # behaviour lives in markdown
        self.tools: dict = {}

    def register_tool(self, name, fn):
        if name not in self.allowed_tools:
            raise PermissionError(f"{self.name} is not permitted to use tool '{name}'")
        self.tools[name] = fn

    # --- to override -------------------------------------------------------
    def build_input(self, state: dict) -> dict: raise NotImplementedError
    def demo(self, inp: dict) -> dict: raise NotImplementedError    # local heuristic; only used when Azure OpenAI is unconfigured
    def post(self, out: dict, inp: dict) -> dict: return out         # deterministic guardrails
    def validate_input(self, inp: dict) -> None: pass

    def _batch_inputs(self, inp: dict) -> list[dict]:
        if self.name in ("mapping", "gap", "responses") and len(inp.get("requirements", [])) > 10:
            batches = []
            requirements = inp["requirements"]
            mappings = {item["requirement_id"]: item for item in inp.get("mapping", [])}
            for start in range(0, len(requirements), 10):
                group = requirements[start:start + 10]
                batch = {**inp, "requirements": group}
                if "mapping" in inp:
                    batch["mapping"] = [mappings[item["id"]] for item in group if item["id"] in mappings]
                batches.append(batch)
            return batches
        if self.name == "rfp" and len(inp.get("chunks", [])) > 1:
            grouped = {}
            for chunk in inp["chunks"]:
                grouped.setdefault((chunk.get("source"), chunk.get("section")), []).append(chunk)
            chunks = [chunk for group in grouped.values() for chunk in group]
            batches, current = [], []
            for chunk in chunks:
                candidate = current + [chunk]
                estimated = math.ceil(len(json.dumps({"chunks": candidate}, default=str)) / 4)
                if current and estimated > MAX_INPUT_TOKENS - 256:
                    batches.append({**inp, "chunks": current})
                    current = [chunk]
                else:
                    current = candidate
            if current:
                batches.append({**inp, "chunks": current})
            return batches
        return [inp]

    def _run_one(self, inp: dict):
        serialized = json.dumps(inp, default=str)
        estimated_tokens = math.ceil(len(serialized) / 4)
        if self.uses_llm and estimated_tokens > MAX_INPUT_TOKENS:
            raise ValueError(
                f"{self.name} input exceeds the {MAX_INPUT_TOKENS}-token limit "
                f"(estimated {estimated_tokens}); split the input into smaller batches."
            )
        prompt = serialized
        repair_used = False
        mode = "azure-openai"
        last = None
        for attempt in range(1, self.max_retries + 1):
            try:
                if not self.uses_llm:
                    mode, raw = "tool", self.demo(inp)
                else:
                    try:
                        response = llm.structured(self.instructions, prompt, self.Out)
                        raw = response.model_dump() if hasattr(response, "model_dump") else response
                    except llm.DemoMode:
                        mode, raw = "local-demo-heuristic", self.demo(inp)
                try:
                    validated = self.Out(**raw).model_dump()
                except ValidationError as exc:
                    if mode == "azure-openai" and attempt < self.max_retries and not repair_used:
                        repair_used = True
                        prompt = (
                            serialized + "\n\nYour previous response failed schema validation: "
                            + str(exc)[:1500] + "\nReturn a corrected response matching the requested schema exactly."
                        )
                        continue
                    raise
                return self.post(validated, inp), mode, attempt
            except Exception as exc:
                last = exc
                if _schema_error(exc) and mode == "azure-openai" and attempt < self.max_retries and not repair_used:
                    repair_used = True
                    prompt = (
                        serialized + "\n\nYour previous response failed schema validation: "
                        + str(exc)[:1500] + "\nReturn a corrected response matching the requested schema exactly."
                    )
                    continue
                if mode != "azure-openai" or not _transient_error(exc) or attempt >= self.max_retries:
                    break
                time.sleep(min(2 ** attempt, 8))
        raise RuntimeError(f"{self.name} failed after {self.max_retries} attempts: {last}")

    def _merge_batch_outputs(self, outputs: list[dict]) -> dict:
        if len(outputs) == 1:
            return outputs[0]
        if self.name == "rfp":
            merged = self.Out().model_dump()
            seen_requirements, seen_values = set(), {key: set() for key in merged if isinstance(merged[key], list)}
            for output in outputs:
                for key, value in output.items():
                    if key == "requirements":
                        for requirement in value:
                            stable_key = requirement.get("stable_key") or (
                                requirement["source_document"], requirement["description"].casefold()
                            )
                            if stable_key not in seen_requirements:
                                seen_requirements.add(stable_key)
                                merged[key].append(requirement)
                    elif isinstance(value, list):
                        for item in value:
                            marker = json.dumps(item, sort_keys=True, default=str)
                            if marker not in seen_values[key]:
                                seen_values[key].add(marker)
                                merged[key].append(item)
                    elif value and (not merged.get(key) or merged[key] == "Not stated"):
                        merged[key] = value
            for index, requirement in enumerate(merged["requirements"], 1):
                requirement["id"] = f"REQ-{index:03d}"
            return self.post(merged, {})
        merged = self.Out().model_dump()
        for key in merged:
            if not isinstance(merged[key], list):
                continue
            seen = set()
            for output in outputs:
                for item in output.get(key, []):
                    marker = json.dumps(item, sort_keys=True, default=str)
                    if marker not in seen:
                        seen.add(marker)
                        merged[key].append(item)
        return merged

    # --- execution ---------------------------------------------------------
    def run(self, state: dict) -> tuple[dict, dict]:
        inp = self.build_input(state)
        generation_context = {}
        if state.get("generation_instructions"):
            generation_context["generation_instructions"] = state["generation_instructions"]
        if state.get("selected_deliverables"):
            generation_context["selected_deliverables"] = state["selected_deliverables"]
        if state.get("selected_document_context"):
            generation_context["selected_document_context"] = state["selected_document_context"]
        inp = {**generation_context, **inp}
        self.validate_input(inp)
        start = time.time()
        outputs, modes, attempts = [], [], 0
        for batch in self._batch_inputs(inp):
            out, mode, count = self._run_one(batch)
            outputs.append(out)
            modes.append(mode)
            attempts += count
        out = self._merge_batch_outputs(outputs)
        log = {"agent": self.name, "status": "ok", "mode": modes[0] if len(set(modes)) == 1 else "mixed",
               "attempts": attempts, "seconds": round(time.time() - start, 2)}
        return out, log
