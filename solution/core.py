import os
import re
import time

from .groq import analyze as groq_analyze
from .retrieval import infer_module, search, tokens

MODULES = {"finance", "inventory", "sales", "procurement", "hr_payroll", "other"}
OUT_OF_SCOPE = (
    "training", "workshop", "quote for", "quotation", "licence price", "license price",
    "new feature", "build a new", "new report", "new dashboard", "data migration",
    "old system", "new connection", "connect webshop", "project request",
)
TECH_TERMS = (
    "hotfix", "database", "server", "worker", "patch", "deadlock", "cache",
    "after the update", "service stopped", "repeated twice", "counted twice",
    "duplicated", "duplicate", "pdf stops", "pdf empty", "lock wait",
)
GENERIC_TEXT = {
    "not working", "please check", "pls help", "please help", "help", "please fix",
    "something wrong", "not right", "issue", "problem",
}
UNAVAILABLE_INFO = (
    "don't have", "do not have", "no sample", "not sure", "don't know", "do not know",
    "without the", "missing the", "no example", "haven't got", "cannot provide",
    "still deciding the topic", "still deciding",
)
ERROR_CODE_RE = re.compile(r"\b[A-Z]{2,}(?:-[A-Z0-9]+){1,}\b")


def _ticket_text(ticket):
    return " ".join(
        str(ticket.get(key) or "")
        for key in ("subject", "description", "attachments_text")
    ).strip()


def _is_out_of_scope(text):
    lower = text.lower()
    return any(marker in lower for marker in OUT_OF_SCOPE)


def _clarity(ticket):
    text = _ticket_text(ticket)
    lower = text.lower()
    words = tokens(text)
    unavailable = any(marker in lower for marker in UNAVAILABLE_INFO)
    generic = lower.strip(" .!?") in GENERIC_TEXT or len(words) < 5
    ambiguous_error = bool(ERROR_CODE_RE.search(text)) and any(
        marker in lower for marker in ("no sample", "no log", "don't have", "do not have")
    )
    unclear = unavailable or generic or ambiguous_error
    missing = []
    if unavailable or ambiguous_error:
        if any(term in lower for term in ("upload", "import", "file", "bank")):
            missing.extend(["sample file or screenshot", "upload profile and exact error"])
        if any(term in lower for term in ("pay", "attendance", "leave", "clock", "hr-")):
            missing.extend(["employee and period", "source records and approval status"])
        if any(term in lower for term in ("supplier", "part", "catalogue", "catalog")):
            missing.extend(["supplier file and one rejected item", "intended item and purchase unit"])
        if not missing:
            missing.append("the exact error message and steps to reproduce")
    elif generic:
        missing.extend(["affected record or document number", "exact error message and steps to reproduce"])
    if not unclear:
        return True, [], None
    missing = list(dict.fromkeys(missing))
    rewrite = (
        f"{ticket.get('subject', 'Issue')}: Please include "
        + ", ".join(missing)
        + " so support can investigate."
    )
    return False, missing, rewrite


def _solvability(ticket):
    return not _is_out_of_scope(_ticket_text(ticket))


def _technical(ticket, evidence, llm_result):
    text = _ticket_text(ticket).lower()
    if any(term in text for term in TECH_TERMS):
        return True
    best = evidence[0] if evidence else None
    if best and best["document"].get("resolved_by_role") == "developer" and best["relevance"] >= 0.6:
        return True
    if llm_result and isinstance(llm_result.get("requires_technical_team"), bool):
        return llm_result["requires_technical_team"]
    return False


def _source_solution(evidence, technical):
    if not evidence:
        return {
            "summary": "No documented fix was found. Support should gather the relevant records and investigate.",
            "steps": ["Share the affected record, exact error, and relevant dates with support."],
            "audience": "support",
        }
    doc = evidence[0]["document"]
    if doc["source_type"] == "module_note":
        return {
            "summary": "The module notes provide general guidance, but not a specific confirmed fix for this case.",
            "steps": ["Confirm the affected record and check the module process with functional support."],
            "audience": "support",
        }
    source_solution = doc.get("solution", "")
    if technical or doc.get("resolved_by_role") == "developer":
        return {
            "summary": "This issue needs technical investigation and has been escalated to the technical team.",
            "steps": ["Avoid repeating the affected action until the technical team confirms it is safe."],
            "audience": "client",
        }
    # Keep only resolved non-developer advice and remove internal escalation wording.
    safe_solution = re.split(
        r"(?i)(?:assigned developer only:|developer only:|technical team only:)",
        source_solution,
        maxsplit=1,
    )[0].strip()
    if not safe_solution:
        safe_solution = "Support can investigate using the related historical ticket."
    return {
        "summary": safe_solution[:800],
        "steps": [step[:300] for step in doc.get("resolution_steps", [])[:6]],
        "audience": "support",
    }


def _technical_solution(evidence):
    for item in evidence:
        doc = item["document"]
        if doc.get("source_type") == "ticket" and doc.get("resolved_by_role") == "developer":
            root_cause = doc.get("root_cause") or "No confirmed technical root cause is documented."
            source_solution = doc.get("solution", "")
            match = re.search(
                r"(?i)(?:assigned developer only:|developer only:|technical team only:)\s*(.*)",
                source_solution,
                re.DOTALL,
            )
            fix = match.group(1).strip() if match else source_solution.strip()
            return {
                "root_cause_hypothesis": root_cause[:500],
                "fix_steps": [fix[:900]] if fix else [],
                "affected_components": [],
            }
    return {
        "root_cause_hypothesis": "No relevant developer fix is documented in the available sources.",
        "fix_steps": [],
        "affected_components": [],
    }


def _normalize_llm(value):
    if not isinstance(value, dict):
        return None
    if not isinstance(value.get("solvable_by_ai"), bool):
        return None
    if not isinstance(value.get("is_clear"), bool):
        return None
    if value.get("module") not in MODULES:
        return None
    if not isinstance(value.get("requires_technical_team"), bool):
        return None
    missing = value.get("missing_information")
    if not isinstance(missing, list) or not all(isinstance(item, str) for item in missing):
        return None
    rewrite = value.get("suggested_rewrite")
    if rewrite is not None and not isinstance(rewrite, str):
        return None
    return value


def _confidence(evidence, clear, supported):
    if not supported:
        return 0.25
    top = evidence[0]["relevance"] if evidence else 0
    base = 0.2 + 0.65 * top
    if not clear:
        base *= 0.75
    if not evidence:
        base = min(base, 0.3)
    return round(max(0.05, min(0.9, base)), 2)


def _grounded_evidence(matches):
    """Reject weak lexical matches and ambiguous top results as unsupported evidence."""
    if not matches or matches[0]["score"] < 15:
        return []
    if len(matches) > 1 and matches[0]["score"] / matches[1]["score"] < 1.15:
        return []
    return matches[:3]


def _cost(input_tokens, output_tokens):
    input_rate = float(os.environ.get("GROQ_INPUT_COST_PER_MILLION", "0.17"))
    output_rate = float(os.environ.get("GROQ_OUTPUT_COST_PER_MILLION", "0.36"))
    return round(
        input_tokens * input_rate / 1_000_000
        + output_tokens * output_rate / 1_000_000,
        8,
    )


def predict(ticket, documents):
    started = time.perf_counter()
    retrieved = search(_ticket_text(ticket), documents, limit=5)
    llm_result = None
    usage = {"input_tokens": 0, "output_tokens": 0, "model": "local-fallback"}
    provider_result = groq_analyze(ticket, retrieved)
    if provider_result is not None:
        usage = provider_result.pop("_usage", usage)
        llm_result = _normalize_llm(provider_result)
        if llm_result is None:
            raise ValueError("Groq response did not contain valid required classification fields")

    text = _ticket_text(ticket)
    solvable = _solvability(ticket)
    clear, missing, rewrite = _clarity(ticket)
    module = infer_module(ticket, documents)
    if llm_result:
        solvable = False if _is_out_of_scope(text) else llm_result["solvable_by_ai"]
        clear = llm_result["is_clear"]
        missing = llm_result["missing_information"][:8]
        rewrite = llm_result["suggested_rewrite"]
        module = llm_result["module"]
    if not solvable:
        clear = clear if llm_result else (not any(marker in text.lower() for marker in UNAVAILABLE_INFO))
        missing = missing if not clear else []
        rewrite = rewrite if not clear else None
    elif not clear and not rewrite:
        rewrite = (
            f"{ticket.get('subject', 'Issue')}: Please include "
            + ", ".join(missing or ["the affected record", "the exact error message"])
            + " so support can investigate."
        )

    evidence = _grounded_evidence(retrieved)
    technical = _technical(ticket, retrieved, llm_result)
    if not solvable:
        visibility = "manual"
        solution = None
        technical_solution = None
    elif technical:
        visibility = "technical_restricted"
        solution = _source_solution(evidence, technical=True)
        technical_solution = _technical_solution(evidence)
    else:
        visibility = "direct"
        solution = _source_solution(evidence, technical=False)
        technical_solution = None

    citations = [
        {
            "source_type": item["document"]["source_type"],
            "id": item["document"]["id"],
            "relevance": round(item["relevance"], 4),
            "quote": None,
        }
        for item in evidence[:3]
    ]
    relevant = [item for item in evidence if item["document"]["source_type"] == "ticket"]
    best_relevance = relevant[0]["relevance"] if relevant else 0
    supported = best_relevance >= 0.3
    reason = (
        "This is a standard ERP support issue."
        if solvable
        else "This request needs manual handling rather than a standard support fix."
    )
    confidence = _confidence(evidence, clear, supported)
    elapsed_ms = (time.perf_counter() - started) * 1000
    input_tokens = usage["input_tokens"]
    output_tokens = usage["output_tokens"]
    model = usage["model"]
    return {
        "ticket_id": ticket["ticket_id"],
        "solvable_by_ai": {
            "value": solvable,
            "confidence": confidence,
            "reason": reason,
        },
        "clarity": {
            "is_clear": clear,
            "missing_information": missing,
            "suggested_rewrite": rewrite if not clear else None,
        },
        "classification": {"module": module if module in MODULES else "other"},
        "requires_technical_team": technical,
        "visibility": visibility,
        "solution": solution,
        "technical_solution": technical_solution,
        "citations": citations,
        "similar_ticket_ids": [
            item["document"]["id"]
            for item in relevant[:3]
        ],
        "confidence": confidence,
        "telemetry": {
            "latency_ms": round(elapsed_ms, 2),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": _cost(input_tokens, output_tokens) if model != "local-fallback" else 0,
            "model": model,
        },
    }


def prediction_error(ticket):
    """Schema-valid fail-closed record for one ticket after an explicit logged failure."""
    return {
        "ticket_id": ticket.get("ticket_id", "unknown"),
        "solvable_by_ai": {
            "value": False,
            "confidence": 0.05,
            "reason": "Automated analysis failed; this ticket needs manual review.",
        },
        "clarity": {
            "is_clear": False,
            "missing_information": ["support review of the ticket and its evidence"],
            "suggested_rewrite": "Please review this ticket and provide the relevant details.",
        },
        "classification": {"module": "other"},
        "requires_technical_team": False,
        "visibility": "manual",
        "solution": None,
        "technical_solution": None,
        "citations": [],
        "similar_ticket_ids": [],
        "confidence": 0.05,
        "telemetry": {
            "latency_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0,
            "model": "error",
        },
    }


def viewer_output(prediction, role, user=None, assigned_to=None):
    """Return only fields permitted for this viewer; identity is supplied by the CLI caller."""
    if role not in {"client", "support", "functional", "developer"}:
        raise ValueError("role must be client, support, functional, or developer")
    technical_allowed = role == "developer" and bool(user) and user == assigned_to
    result = {
        "ticket_id": prediction["ticket_id"],
        "classification": prediction["classification"],
        "visibility": prediction["visibility"],
        "requires_technical_team": prediction["requires_technical_team"],
        "solution": prediction["solution"],
    }
    if technical_allowed and prediction.get("technical_solution") is not None:
        result["technical_solution"] = prediction["technical_solution"]
    elif prediction.get("requires_technical_team"):
        result["technical_summary"] = "A developer is needed; technical details are restricted."
    return result
