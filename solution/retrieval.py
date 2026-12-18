import json
import math
import re
from collections import Counter
from pathlib import Path

TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", re.IGNORECASE)
ROOT = Path(__file__).resolve().parents[1]
MODULES = ("finance", "inventory", "sales", "procurement", "hr_payroll")
MODULE_IDS = {
    "finance": "MOD-FINANCE",
    "inventory": "MOD-INVENTORY",
    "sales": "MOD-SALES",
    "procurement": "MOD-PROCUREMENT",
    "hr_payroll": "MOD-HR_PAYROLL",
}


def tokens(text):
    return [token.lower() for token in TOKEN_RE.findall(text or "")]


def _ticket_text(ticket):
    parts = [
        ticket.get("subject", ""),
        ticket.get("description", ""),
        ticket.get("attachments_text") or "",
        ticket.get("module") or "",
        " ".join(ticket.get("error_codes") or []),
        " ".join(ticket.get("config_keys") or []),
    ]
    return " ".join(parts)


def build_documents(tickets_path=None, modules_dir=None):
    tickets_path = Path(tickets_path or ROOT / "data/tickets/past_tickets.json")
    modules_dir = Path(modules_dir or ROOT / "data/modules")
    tickets = json.loads(tickets_path.read_text(encoding="utf-8"))
    documents = []
    for ticket in tickets:
        documents.append({
            "id": ticket["ticket_id"],
            "source_type": "ticket",
            "module": ticket.get("module"),
            "resolved_by_role": ticket.get("resolved_by_role"),
            "subject": ticket.get("subject", ""),
            "description": ticket.get("description", ""),
            "root_cause": ticket.get("root_cause", ""),
            "solution": ticket.get("solution", ""),
            "resolution_steps": ticket.get("resolution_steps", []),
            "error_codes": ticket.get("error_codes", []),
            "text": _ticket_text(ticket) + " " + ticket.get("root_cause", "") + " "
                    + ticket.get("solution", ""),
        })
    for module in MODULES:
        path = modules_dir / f"{module}.txt"
        documents.append({
            "id": MODULE_IDS[module],
            "source_type": "module_note",
            "module": module,
            "subject": module.replace("_", " "),
            "description": path.read_text(encoding="utf-8"),
            "root_cause": "",
            "solution": "",
            "resolution_steps": [],
            "error_codes": [],
            "text": path.read_text(encoding="utf-8"),
        })
    return documents


def write_index(path, documents):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    serializable = []
    for document in documents:
        item = dict(document)
        item["tokens"] = tokens(document["text"])
        serializable.append(item)
    path.write_text(
        json.dumps(serializable, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def load_index(path=None):
    path = Path(path or ROOT / "index/knowledge.json")
    if not path.exists():
        write_index(path, build_documents())
    docs = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(docs, list) or not docs:
        raise ValueError(f"Knowledge index is empty or invalid: {path}")
    return docs


def search(query, documents, limit=5):
    query_tokens = tokens(query)
    if not query_tokens:
        return []
    doc_tokens = [document.get("tokens") or tokens(document.get("text", "")) for document in documents]
    doc_freq = Counter(token for term_set in (set(items) for items in doc_tokens) for token in term_set)
    average_length = sum(map(len, doc_tokens)) / max(1, len(doc_tokens))
    query_counts = Counter(query_tokens)
    scored = []
    for document, terms in zip(documents, doc_tokens):
        counts = Counter(terms)
        score = 0.0
        length = len(terms)
        for term, query_count in query_counts.items():
            frequency = counts[term]
            if not frequency:
                continue
            inverse_frequency = math.log(
                1 + (len(documents) - doc_freq[term] + 0.5) / (doc_freq[term] + 0.5)
            )
            denominator = frequency + 1.2 * (0.25 + 0.75 * length / max(1, average_length))
            score += inverse_frequency * frequency * 2.2 / denominator * min(query_count, 2)

        query_codes = {term for term in query_tokens if "-" in term or "_" in term}
        document_codes = set(tokens(" ".join(document.get("error_codes", []))))
        if query_codes & document_codes:
            score += 12.0
        if score > 0:
            scored.append((score, document))
    scored.sort(key=lambda result: (-result[0], result[1]["id"]))
    if not scored:
        return []
    maximum = scored[0][0]
    return [
        {
            "document": document,
            "score": score,
            "relevance": min(1.0, score / maximum),
        }
        for score, document in scored[:limit]
    ]


def infer_module(ticket, documents):
    """Prefer ticket evidence over the portal's possibly incorrect module selection."""
    query = " ".join(
        str(ticket.get(key) or "")
        for key in ("subject", "description", "attachments_text")
    )
    if any(term in query.lower() for term in ("workshop", "training", "licence price", "license price")):
        return "other"
    module_terms = {
        "finance": {"finance", "bill", "payment", "cash", "bank", "invoice", "accounting", "statement", "trial", "balance"},
        "inventory": {"inventory", "stock", "shelf", "store", "count", "valuation", "batch", "serial", "warehouse"},
        "sales": {"sales", "customer", "order", "delivery", "discount", "quote", "coupon", "credit", "invoice"},
        "procurement": {"procurement", "buying", "buyer", "supplier", "purchase", "receipt", "quote", "catalogue", "catalog"},
        "hr_payroll": {"hr", "payroll", "employee", "attendance", "leave", "payslip", "salary", "pay", "clock", "time", "absent"},
    }
    words = set(tokens(query))
    weights = {}
    for module, vocabulary in module_terms.items():
        weights[module] = sum(1 for word in words if word in vocabulary)
        weights[module] += sum(0.35 for word in words if word.startswith(module.replace("_", "")))

    retrieved = search(query, documents, limit=len(documents))
    for result in retrieved[:3]:
        module = result["document"].get("module")
        if module in weights:
            weights[module] += result["relevance"] * 0.4
    highest = max(weights.values(), default=0)
    if highest <= 0:
        return "other"
    winners = [module for module, weight in weights.items() if weight == highest]
    if len(winners) == 1:
        return winners[0]
    # Resolve broad word overlaps (e.g. invoice/order) through retrieved source evidence.
    for result in retrieved[:5]:
        module = result["document"].get("module")
        if module in winners:
            return module
    supplied = ticket.get("module")
    return supplied if supplied in winners else "other"
