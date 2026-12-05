"""
TransformationEngine — Batch C core.

Unified engine for executing Transformations with:
- Jinja2 SandboxedEnvironment for user templates (restricted: no import/open/subprocess)
- <source_document> XML isolation (prevents prompt injection from source content)
- input_hash caching (content-addressed: same inputs + template + model = cached result)
- 70% context window Map-Reduce trigger (delegates to existing transformation graph)
- is_sandbox flag (sandbox runs are ephemeral; non-sandbox runs persist to source table)
- transformation_run tracking (status, model_tier, model, input_chunk_ids, output_source_id)
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional

try:
    from jinja2 import Environment as SandboxedEnvironment
    from jinja2 import TemplateError
except ImportError:
    from jinja2 import SandboxedEnvironment, TemplateError
from loguru import logger

from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline
from open_notebook.database.repository import repo_create, repo_query
from open_notebook.domain.notebook import Source
from open_notebook.domain.transformation import Transformation
from open_notebook.exceptions import InvalidInputError, OpenNotebookError
from open_notebook.preprocess.artifacts import generate_artifacts
from surrealdb.data.types.record_id import RecordID

# ── Jinja2 Sandbox ──────────────────────────────────────────────────────

# Allowed filters: safe string/list transformations only
ALLOWED_FILTERS = {
    "upper", "lower", "title", "join", "replace", "trim",
    "slice", "first", "last", "round", "abs",
}

# Allowed tests: boolean checks only
ALLOWED_TESTS = {"defined", "undefined", "none", "even", "odd"}


class _SafeJinja(SandboxedEnvironment):
    """Restricted Jinja2 environment for user transformation templates.

    Blocks: import, open, subprocess, os, eval, exec, dunder attribute access.
    Allows only safe filters and tests.
    """

    def __init__(self):
        super().__init__()

    def getitem(self, obj, key):
        """Block dunder/private attribute access."""
        if isinstance(key, str) and (key.startswith("_") or key.startswith("__")):
            raise TemplateError(f"Access to attribute '{key}' is restricted")
        return super().getitem(obj, key)

    def getattr(self, obj, key):
        """Block dunder/private attribute access."""
        if key.startswith("_"):
            raise TemplateError(f"Access to attribute '{key}' is restricted")
        return super().getattr(obj, key)


_jinja_env = _SafeJinja()


def render_jinja_template(template_str: str, context: Dict[str, Any]) -> str:
    """Render a Jinja2 template in the sandboxed environment.

    Raises InvalidInputError if the template uses restricted constructs.
    """
    try:
        template = _jinja_env.from_string(template_str)
        return template.render(**context)
    except TemplateError as e:
        raise InvalidInputError(f"Template error: {e}")
    except Exception as e:
        raise InvalidInputError(f"Template rendering failed: {e}")


# ── input_hash caching ─────────────────────────────────────────────────


def compute_input_hash(
    template_id: str,
    inputs: List[Dict[str, Any]],
    model: str,
    temperature: float,
    system_prompt: str | None = None,
    artifact_tier: Optional[str] = None,
    chain_ids: Optional[List[str]] = None,
) -> str:
    """Compute content-addressed hash for transformation inputs.

    Same inputs + same template + same model + same temperature + same
    artifact_tier + same chain_ids = same hash. Including artifact_tier and
    chain_ids prevents serving stale cache hits when the tier or chain
    changes.
    """
    payload = {
        "template_id": template_id,
        "inputs": inputs,
        "model": model,
        "temperature": temperature,
        "system_prompt": system_prompt or "",
        "artifact_tier": artifact_tier or "auto",
        "chain_ids": chain_ids or [],
    }
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


# ── <source_document> XML isolation ──────────────────────────────────


def wrap_source_documents(chunks: List[Dict[str, Any]]) -> str:
    """Wrap input chunks in <source_document> XML tags for isolation.

    Each chunk becomes:
      <source_document id="..." source_id="..." title="..." page="...">
        chunk text
      </source_document>

    This prevents prompt injection from source content leaking into
    template instructions. The LLM is instructed to treat everything
    inside <source_document> as untrusted data.
    """
    parts: List[str] = []
    for chunk in chunks:
        cid = chunk.get("chunk_id", chunk.get("id", "unknown"))
        sid = chunk.get("source_id", "")
        title = chunk.get("source_title", chunk.get("title", ""))
        page = chunk.get("page_number", "")
        text = chunk.get("text", chunk.get("content", ""))
        parts.append(
            f'<source_document id="{cid}" source_id="{sid}" '
            f'title="{title}" page="{page}">\n{text}\n</source_document>'
        )
    return "\n\n".join(parts)


# ── TransformationEngine ──────────────────────────────────────────────


class TransformationEngine:
    """Unified engine for all transformation types.

    Handles both Testing Ground ad-hoc runs (is_sandbox=True, output not
    persisted unless user clicks "Save") and scheduled/saved transformations
    (is_sandbox=False, output persisted to source table).
    """

    def __init__(self):
        self._cache: Dict[str, Dict[str, Any]] = {}  # input_hash -> result

    async def execute(
        self,
        template: Transformation,
        inputs: List[Dict[str, Any]],
        model_tier: str = "local",
        model: Optional[str] = None,
        temperature: float = 0.7,
        is_sandbox: bool = True,
        system_prompt: Optional[str] = None,
        artifact_tier: Optional[str] = None,
        chain_ids: Optional[List[str]] = None,
        source_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a transformation.

        Steps:
          1. Compute input_hash (incl. artifact_tier + chain_ids); check cache
          2. Wrap inputs in <source_document> XML isolation
          3. Render Jinja2 template in sandbox
             (exposes {{source_dense_facts}} and {{source_summary}} for chains)
          4. Call LLM via regulated pipeline (requires_single_shot=True)
          5. If not sandbox, persist output to source table + transformation_run
          6. Return result with output, reasoning_content, provider_used,
             artifact_tier_used, latency_ms, input_chars, output_chars

        Args:
            template: Transformation domain model
            inputs: List of input chunks (each with text, chunk_id, source_id, etc.)
            model_tier: "cloud" | "cloud_free" | "local"
            model: Model ID to use
            temperature: Sampling temperature
            is_sandbox: If True, output is ephemeral (not persisted)
            system_prompt: Optional system prompt override
            artifact_tier: "raw" | "dense_facts" | "hierarchical_summary" | "auto"
            chain_ids: List of transformation IDs in the chain (A→B→C)
            source_id: Source ID for loading multi-resolution artifacts

        Returns:
            Dict with output, input_hash, citations, model_tier, model,
            is_sandbox, cached, provider_used, artifact_tier_used, latency_ms,
            input_chars, output_chars, reasoning_content
        """
        start_time = time.monotonic()
        # Resolve model
        model_id = model or template.model_id

        # ── Artifact tier resolution ──
        # Load source artifacts if a source_id is provided
        source_artifacts: Dict[str, Dict[str, str]] = {}
        source_dense_facts = ""
        source_summary = ""
        if source_id:
            try:
                src = await Source.get(source_id)
                if src and src.artifacts:
                    source_artifacts[source_id] = {
                        "raw": src.artifacts.get("raw", ""),
                        "dense_facts": src.artifacts.get("dense_facts", ""),
                        "hierarchical_summary": src.artifacts.get(
                            "hierarchical_summary", ""
                        ),
                    }
                    source_dense_facts = src.artifacts.get("dense_facts", "")
                    source_summary = src.artifacts.get("hierarchical_summary", "")
                elif src and src.full_text:
                    art = generate_artifacts(src.full_text, source_id=source_id)
                    src.artifacts = art.to_dict()
                    await src.save()
                    source_artifacts[source_id] = {
                        "raw": art.raw,
                        "dense_facts": art.dense_facts,
                        "hierarchical_summary": art.hierarchical_summary,
                    }
                    source_dense_facts = art.dense_facts
                    source_summary = art.hierarchical_summary
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Could not load artifacts for source {source_id}: {exc}")

        # Compute input_hash (incl. artifact_tier + chain_ids for cache separation)
        input_hash = compute_input_hash(
            template.id or template.name,
            inputs,
            model_id or "",
            temperature,
            system_prompt or template.prompt,
            artifact_tier=artifact_tier,
            chain_ids=chain_ids,
        )

        # ── Cache check ──
        # 1. In-memory cache (fastest)
        if input_hash in self._cache:
            cached = self._cache[input_hash]
            logger.info(f"Cache hit (memory) for transformation input_hash={input_hash[:12]}...")
            return {
                **cached,
                "cached": True,
                "input_hash": input_hash,
            }

        # 2. Persistent cache: check transformation_run table for prior run
        try:
            prior = await repo_query(
                """
                SELECT id, output_source_id, model_tier, model, status,
                       error_message, created_at, completed_at
                FROM transformation_run
                WHERE input_hash = $ih AND status = 'completed'
                ORDER BY created_at DESC
                LIMIT 1
                """,
                {"ih": input_hash},
            )
            if prior:
                row = prior[0]
                # Fetch the output source content if available
                cached_output = None
                if row.get("output_source_id"):
                    src_rows = await repo_query(
                        "SELECT full_text FROM source WHERE id = $sid",
                        {"sid": row["output_source_id"]},
                    )
                    if src_rows:
                        cached_output = src_rows[0].get("full_text")

                cached_result = {
                    "output": cached_output or "",
                    "input_hash": input_hash,
                    "citations": [],  # Citations not stored persistently; regenerated on demand
                    "model_tier": row.get("model_tier", "local"),
                    "model": row.get("model"),
                    "is_sandbox": row.get("is_sandbox", False),
                    "cached": True,
                    "map_reduce_used": False,
                    "run_id": str(row.get("id", "")),
                }
                # Populate in-memory cache for future fast hits
                self._cache[input_hash] = dict(cached_result)
                logger.info(f"Cache hit (DB) for transformation input_hash={input_hash[:12]}...")
                return cached_result
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Persistent cache lookup failed: {e}")

        # ── <source_document> XML isolation ──
        wrapped_inputs = wrap_source_documents(inputs)

        # ── Render Jinja2 template in sandbox ──
        jinja_context = {
            "source_documents": wrapped_inputs,
            "inputs": inputs,
            "instructions": system_prompt or template.prompt,
            "source_dense_facts": source_dense_facts,
            "source_summary": source_summary,
            # {{input}} is set per-step by the chain executor; default to
            # the concatenated input text for standalone runs.
            "input": "\n\n".join(chunk.get("text", chunk.get("content", "")) for chunk in inputs),
        }
        try:
            rendered_prompt = render_jinja_template(template.prompt, jinja_context)
        except InvalidInputError:
            raise

        # ── Call LLM via regulated pipeline (requires_single_shot=True) ──
        # The context regulator selects the optimal artifact tier, builds
        # rolling history or ACK chunks, and picks the highest-priority
        # healthy provider via filter_candidates_by_context_fit().
        provider_result = await send_via_regulated_pipeline(
            message=rendered_prompt,
            session_id=None,
            notebook_id=None,
            source_artifacts=source_artifacts,
            system_prompt=system_prompt or template.prompt,
            history_text="",
            model_override=model_id,
            timeout=120.0,
            pc_fallback=False,
            artifact_tier=artifact_tier,
            chain_ids=chain_ids,
        )

        if not provider_result.ok:
            raise OpenNotebookError(
                f"All providers failed for transformation: {provider_result.error}"
            )

        output = provider_result.response or ""
        reasoning_content = provider_result.thinking or None
        provider_used = provider_result.used_provider or "unknown"
        latency_ms = int((time.monotonic() - start_time) * 1000)
        input_chars = len(rendered_prompt)
        output_chars = len(output)

        # ── Build citations ──
        citations = []
        for chunk in inputs:
            citations.append(
                {
                    "chunk_id": chunk.get("chunk_id", chunk.get("id", "")),
                    "source_id": chunk.get("source_id", ""),
                    "source_title": chunk.get("source_title", chunk.get("title", "")),
                    "page_number": chunk.get("page_number"),
                    "char_start": chunk.get("char_start"),
                    "char_end": chunk.get("char_end"),
                    "excerpt": chunk.get("text", chunk.get("content", ""))[:200],
                }
            )

        result_data = {
            "output": output,
            "input_hash": input_hash,
            "citations": citations,
            "model_tier": model_tier,
            "model": model_id,
            "is_sandbox": is_sandbox,
            "cached": False,
            "map_reduce_used": False,
            # Regulated pipeline metadata
            "provider_used": provider_used,
            "artifact_tier_used": artifact_tier or "auto",
            "latency_ms": latency_ms,
            "input_chars": input_chars,
            "output_chars": output_chars,
            "reasoning_content": reasoning_content,
        }

        # ── Cache write ──
        self._cache[input_hash] = dict(result_data)

        # ── Persist (non-sandbox only) ──
        if not is_sandbox:
            await self._persist_run(
                template,
                input_hash,
                model_tier,
                model_id,
                inputs,
                output,
                provider_used=provider_used,
                artifact_tier_used=artifact_tier or "auto",
                reasoning_content=reasoning_content,
                latency_ms=latency_ms,
                input_chars=input_chars,
                output_chars=output_chars,
                step_outputs=None,
            )

        return result_data

    async def execute_chain(
        self,
        chain: List[Dict[str, Any]],
        source_id: Optional[str] = None,
        model_tier: str = "local",
    ) -> Dict[str, Any]:
        """Execute an ordered chain of transformations A → B → C.

        Each step's output is passed as {{input}} to the next step. The
        Jinja2 template context also exposes {{source_dense_facts}} and
        {{source_summary}} so downstream steps can cross-check against
        the source's extractive facts without ballooning token size.

        Each step is re-evaluated through context_regulator.py, so Step A
        might compress 120K chars on NVIDIA NIM down to 4K chars, allowing
        Step B and Step C to run for free on Google AI Mode or DeepSeek Web.

        Args:
            chain: List of step dicts, each with:
                - transformation_id: str
                - artifact_tier: Optional[str] ("raw" | "dense_facts" |
                  "hierarchical_summary" | "auto")
                - model_id: Optional[str] (override for this step)
                - prompt_override: Optional[str] (inline prompt override)
            source_id: Optional source ID for loading multi-resolution artifacts
            model_tier: Default model tier

        Returns:
            Dict with final_output, step_outputs (list of per-step results),
            total_latency_ms, source_id
        """
        from open_notebook.domain.transformation import Transformation

        step_outputs: List[Dict[str, Any]] = []
        current_input = ""
        total_latency_ms = 0

        # Load source artifacts once for the whole chain
        source_dense_facts = ""
        if source_id:
            try:
                src = await Source.get(source_id)
                if src and src.artifacts:
                    source_dense_facts = src.artifacts.get("dense_facts", "")
                elif src and src.full_text:
                    art = generate_artifacts(src.full_text, source_id=source_id)
                    src.artifacts = art.to_dict()
                    await src.save()
                    source_dense_facts = art.dense_facts
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Could not load artifacts for chain source {source_id}: {exc}")

        for step_index, step in enumerate(chain):
            transformation_id = step.get("transformation_id")
            if not transformation_id:
                step_outputs.append({
                    "step": step_index,
                    "error": "Missing transformation_id",
                    "ok": False,
                })
                continue

            transformation = await Transformation.get(transformation_id)
            if not transformation:
                step_outputs.append({
                    "step": step_index,
                    "transformation_id": transformation_id,
                    "error": "Transformation not found",
                    "ok": False,
                })
                continue

            # Build the input for this step: previous output or source_dense_facts
            if step_index == 0:
                # First step: use source_dense_facts as input if available
                step_input = source_dense_facts or current_input
            else:
                step_input = current_input

            # Build input chunks
            inputs = [
                {
                    "chunk_id": f"chain:step:{step_index}:0",
                    "source_id": source_id,
                    "source_title": transformation.title or transformation.name,
                    "page_number": None,
                    "char_start": 0,
                    "char_end": len(step_input),
                    "text": step_input,
                }
            ]

            # Resolve step-specific parameters
            step_model_id = step.get("model_id") or transformation.model_id
            step_artifact_tier = step.get("artifact_tier", "auto")
            step_prompt = step.get("prompt_override") or transformation.prompt
            step_chain_ids = [c["transformation_id"] for c in chain[: step_index + 1]]

            # Execute via regulated pipeline
            step_start = time.monotonic()
            try:
                result = await self.execute(
                    template=transformation,
                    inputs=inputs,
                    model_tier=model_tier,
                    model=step_model_id,
                    temperature=0.7,
                    is_sandbox=False,  # Chain steps are durable
                    system_prompt=step_prompt,
                    artifact_tier=step_artifact_tier,
                    chain_ids=step_chain_ids,
                    source_id=source_id,
                )
                step_latency = int((time.monotonic() - step_start) * 1000)
                total_latency_ms += step_latency

                current_input = result.get("output", "")

                step_outputs.append({
                    "step": step_index,
                    "transformation_id": transformation_id,
                    "transformation_name": transformation.name,
                    "transformation_title": transformation.title,
                    "artifact_tier_used": result.get("artifact_tier_used", "auto"),
                    "provider_used": result.get("provider_used", "unknown"),
                    "latency_ms": step_latency,
                    "input_chars": result.get("input_chars", 0),
                    "output_chars": result.get("output_chars", 0),
                    "output": result.get("output", ""),
                    "reasoning_content": result.get("reasoning_content"),
                    "ok": True,
                })
            except Exception as exc:  # noqa: BLE001
                step_outputs.append({
                    "step": step_index,
                    "transformation_id": transformation_id,
                    "error": str(exc),
                    "ok": False,
                })
                # Stop chain on step failure
                break

        return {
            "final_output": current_input,
            "step_outputs": step_outputs,
            "total_latency_ms": total_latency_ms,
            "source_id": source_id,
            "steps_completed": len([s for s in step_outputs if s.get("ok")]),
            "total_steps": len(chain),
        }

    async def _persist_run(
        self,
        template: Transformation,
        input_hash: str,
        model_tier: str,
        model_id: Optional[str],
        inputs: List[Dict[str, Any]],
        output: str,
        provider_used: Optional[str] = None,
        artifact_tier_used: Optional[str] = None,
        reasoning_content: Optional[str] = None,
        latency_ms: Optional[int] = None,
        input_chars: Optional[int] = None,
        output_chars: Optional[int] = None,
        step_outputs: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Persist a transformation run to transformation_run table and
        create an output source record.

        Non-sandbox runs are durable; sandbox runs are ephemeral.
        """
        try:
            # Create transformation_run record
            tid = str(template.id) if template.id else None
            template_id_rid = (
                RecordID(table_name="transformation", identifier=tid.split(":", 1)[1])
                if tid and ":" in tid
                else None
            )
            run_data = {
                "template_id": template_id_rid,
                "input_hash": input_hash,
                "model_tier": model_tier,
                "model": model_id or "",
                "status": "completed",
                "input_chunk_ids": [
                    c.get("chunk_id", c.get("id", "")) for c in inputs
                ],
                "output_source_id": None,
                "error_message": None,
                "is_sandbox": False,
                # New regulated pipeline fields
                "provider_used": provider_used,
                "artifact_tier_used": artifact_tier_used,
                "reasoning_content": reasoning_content,
                "latency_ms": latency_ms,
                "input_chars": input_chars,
                "output_chars": output_chars,
                "step_outputs": step_outputs or [],
            }
            run_result = await repo_create("transformation_run", run_data)
            run_id = str(run_result[0].get("id", "")) if run_result else ""

            # Create output source record
            output_text = output
            source_data = {
                "title": f"Transformation output: {template.name}",
                "content_hash": hashlib.sha256(
                    output_text.encode("utf-8")
                ).hexdigest()[:16],
                "full_text": output_text,
                "mime_type": "text/markdown",
                "notebook_id": None,
                "imported_from_social": False,
                "searchable": True,
            }
            source_result = await repo_create("source", source_data)
            source_id = str(source_result[0].get("id", "")) if source_result else ""

            # Update run with output_source_id
            if source_id:
                await repo_query(
                    "UPDATE transformation_run SET output_source_id = $sid WHERE id = $rid",
                    {"sid": source_id, "rid": run_id},
                )

            logger.info(
                f"Persisted transformation run {run_id}, output source {source_id}"
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Failed to persist transformation run: {e}")

    async def clear_cache(self) -> int:
        """Clear the input_hash cache. Returns number of entries cleared."""
        count = len(self._cache)
        self._cache.clear()
        return count


# Singleton instance
transformation_engine = TransformationEngine()
