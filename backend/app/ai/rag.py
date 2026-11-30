"""Hybrid retrieval + fuzzy entity resolution for noisy customer messages.

Local-first: RapidFuzz lexical matching plus simple token overlap scoring.
No external vector DB required; deterministic offline behavior.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz, process

from backend.app.ai.cag import ShopSnapshot

_TOKEN_FIXES = {
    "vinila": "vanilla",
    "vanila": "vanilla",
    "vaneila": "vanilla",
    "vanela": "vanilla",
    "vanlla": "vanilla",
    "vanillla": "vanilla",
    "choclate": "chocolate",
    "chocolatee": "chocolate",
    "choclat": "chocolate",
    "chocolet": "chocolate",
    "choc": "chocolate",
    "choco": "chocolate",
    "strawbery": "strawberry",
    "strawberryy": "strawberry",
    "strabery": "strawberry",
    "strawburry": "strawberry",
    "mangoose": "mango",
    "mangoo": "mango",
    "butterscoch": "butterscotch",
    "butterscotchh": "butterscotch",
    "cookis": "cookies",
    "cookies n cream": "cookies and cream",
    "icream": "ice cream",
    "icecream": "ice cream",
    "icecreem": "ice cream",
    "icecreme": "ice cream",
    "creem": "cream",
    "falvor": "flavour",
    "flavor": "flavour",
    "flavours": "flavours",
    "flavors": "flavours",
    "pls": "please",
    "plz": "please",
    "u": "you",
    "ur": "your",
    "r": "are",
    "ya": "yes",
    "yeah": "yes",
    "yep": "yes",
    "hav": "have",
    "kitna": "how much",
    "kitne": "how much",
    "kya": "what",
    "chahiye": "want",
    "mujhe": "i want",
    "dedo": "give",
    "bhejo": "send",
    "hai": "is",
    "hain": "are",
    "nahi": "no",
    "haan": "yes",
    "do": "do",
}

_STOPWORDS = {
    "i",
    "want",
    "to",
    "a",
    "an",
    "the",
    "me",
    "please",
    "can",
    "you",
    "book",
    "order",
    "get",
    "add",
    "for",
    "of",
    "some",
    "is",
    "are",
    "how",
    "much",
    "do",
    "it",
    "this",
    "that",
    "kya",
    "hai",
    "hain",
    "mujhe",
    "chahiye",
    "ka",
    "ki",
    "ke",
    "mein",
    "bhai",
    "sir",
    "madam",
    "thoda",
    "koi",
    "kuch",
    "aur",
    "bhi",
}


def _phonetic_key(token: str) -> str:
    try:
        from metaphone import doublemetaphone

        p1, p2 = doublemetaphone(token)
        return p1 or p2 or ""
    except Exception:
        return ""


def normalize_text(text: str) -> str:
    raw = (text or "").lower().strip()
    raw = re.sub(r"[^a-z0-9\s₹]", " ", raw)
    raw = re.sub(r"\bn\b", "and", raw)
    tokens = []
    for tok in raw.split():
        tok = re.sub(r"(.)\1{2,}", r"\1\1", tok)  # yummyyy -> yummy
        tok = _TOKEN_FIXES.get(tok, tok)
        tokens.append(tok)
    norm = " ".join(tokens)
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm


def _meaningful_tokens(text: str) -> list[str]:
    return [t for t in normalize_text(text).split() if t not in _STOPWORDS and len(t) > 1]


@dataclass
class RetrievedChunk:
    kind: str  # product | faq | policy
    score: float
    text: str
    data: dict[str, Any]


class HybridRetriever:
    def __init__(self, snapshot: ShopSnapshot) -> None:
        self.snapshot = snapshot
        self._products = snapshot.product_index
        self._faqs = [f for f in snapshot.faq_index if f.get("active", True)]
        self._knowledge = [k for k in getattr(snapshot, "knowledge_index", []) if k.get("active", True)]
        self._buzzwords = [b for b in getattr(snapshot, "buzzword_index", []) if b.get("active", True)]

    def search_products(self, query: str, *, limit: int = 5, active_only: bool = True) -> list[RetrievedChunk]:
        norm = normalize_text(query)
        if not norm:
            return []
        candidates = [p for p in self._products if (p.get("active") or not active_only)]
        if not candidates:
            return []

        # score each candidate
        scored: list[tuple[float, dict[str, Any]]] = []
        q_tokens = set(_meaningful_tokens(norm))
        for p in candidates:
            name = normalize_text(p["product_name"])
            variant = normalize_text(f"{p['variant_name']} {p['size_label']}")
            hay = normalize_text(p.get("search_text", ""))
            name_score = max(
                fuzz.WRatio(norm, name),
                fuzz.token_set_ratio(norm, name),
            ) / 100.0
            variant_score = fuzz.WRatio(norm, f"{name} {variant}") / 100.0
            partial = fuzz.token_set_ratio(norm, hay) / 100.0
            overlap = 0.0
            if q_tokens:
                h_tokens = set(_meaningful_tokens(hay))
                overlap = len(q_tokens & h_tokens) / max(1, len(q_tokens))
            score = max(name_score, variant_score, partial) * 0.75 + overlap * 0.25
            # A named product should win over a weaker variant-text match.
            if name and (name in norm or norm in name):
                score = max(score, 0.98)
            # If the customer mentions a size, prefer the matching variant.
            for token in q_tokens:
                if token in variant and len(token) > 1:
                    score = min(1.0, score + 0.04)
                    break
            scored.append((score, p))
        scored.sort(key=lambda x: x[0], reverse=True)

        # dedupe by variant, keep top
        chunks: list[RetrievedChunk] = []
        seen = set()
        for score, p in scored:
            if score < 0.45:
                continue
            vid = p["variant_id"]
            if vid in seen:
                continue
            seen.add(vid)
            chunks.append(
                RetrievedChunk(
                    kind="product",
                    score=float(score),
                    text=f"{p['product_name']} - {p['variant_name']} ({p['size_label']}): ₹{p['price_minor']/100:g}",
                    data=p,
                )
            )
            if len(chunks) >= limit:
                break
        return chunks

    def best_product_matches(self, query: str, *, limit: int = 4) -> list[dict[str, Any]]:
        chunks = self.search_products(query, limit=20)
        # group by product name keeping highest score
        by_product: dict[str, dict[str, Any]] = {}
        for c in chunks:
            p = c.data
            name = p["product_name"]
            entry = by_product.get(name)
            if entry is None or c.score > entry["score"]:
                by_product[name] = {"score": c.score, "product_name": name, "product_id": p["product_id"]}
        ranked = sorted(by_product.values(), key=lambda x: x["score"], reverse=True)
        return ranked[:limit]

    def resolve_product(self, query: str, *, min_score: float = 0.55) -> dict[str, Any] | None:
        matches = self.best_product_matches(query, limit=1)
        if matches and matches[0]["score"] >= min_score:
            return matches[0]
        return None

    def variants_for_product(self, product_name: str, *, active_only: bool = True) -> list[dict[str, Any]]:
        norm = normalize_text(product_name)
        out = []
        for p in self._products:
            if active_only and not p.get("active"):
                continue
            if normalize_text(p["product_name"]) == norm or norm in normalize_text(p["product_name"]):
                out.append(p)
        out.sort(key=lambda x: x["price_minor"])
        return out

    def search_faqs(self, query: str, *, limit: int = 3) -> list[RetrievedChunk]:
        norm = normalize_text(query)
        if not norm or not self._faqs:
            return []
        choices = {f["id"]: f"{f['question']} {f['keywords']}" for f in self._faqs}
        results = process.extract(norm, choices, scorer=fuzz.token_set_ratio, limit=limit)
        chunks: list[RetrievedChunk] = []
        for _choice, score, fid in results:
            f = next((x for x in self._faqs if x["id"] == fid), None)
            if not f:
                continue
            s = score / 100.0
            if s < 0.35:
                continue
            chunks.append(RetrievedChunk(kind="faq", score=s, text=f"Q: {f['question']}\nA: {f['answer']}", data=f))
        return chunks

    def search_knowledge(self, query: str, *, limit: int = 3) -> list[RetrievedChunk]:
        norm = normalize_text(query)
        if not norm or not self._knowledge:
            return []
        chunks: list[RetrievedChunk] = []
        for k in self._knowledge:
            hay = normalize_text(k.get("search_text", ""))
            score = (
                max(fuzz.token_set_ratio(norm, hay), fuzz.partial_ratio(norm, normalize_text(k["title"])))
                / 100.0
            )
            if score < 0.35:
                continue
            chunks.append(
                RetrievedChunk(kind="knowledge", score=score, text=f"{k['title']}: {k['content']}", data=k)
            )
        chunks.sort(key=lambda c: c.score, reverse=True)
        return chunks[:limit]

    def apply_buzzwords(self, query: str) -> str:
        norm = normalize_text(query)
        out = norm
        # Longest phrases first so "belgian choc" wins over "choc".
        ordered = sorted(
            self._buzzwords,
            key=lambda b: len(str(b.get("trigger_phrase", ""))),
            reverse=True,
        )
        for b in ordered:
            trig = normalize_text(b.get("trigger_phrase", ""))
            canon = normalize_text(b.get("canonical_term") or "")
            if not trig or not canon:
                continue
            out = re.sub(rf"\b{re.escape(trig)}\b", canon, out)
        return out

    def search_policies(self, query: str, *, limit: int = 3) -> list[RetrievedChunk]:
        norm = normalize_text(query)
        if not norm:
            return []
        blocks = [
            ("delivery", self.snapshot.policies_text),
            ("hours", self.snapshot.settings_text),
            ("policy", self.snapshot.policies_text),
            (
                "ordering",
                "How to order: browse flavours, tell me item and size, share name, choose delivery/pickup, "
                "provide address if delivery, checkout, then explicitly confirm with CONFIRM <token>. "
                + self.snapshot.policies_text,
            ),
        ]
        chunks = []
        for label, text in blocks:
            score = fuzz.token_set_ratio(norm, normalize_text(text)) / 100.0
            if label in norm:
                score = min(1.0, score + 0.15)
            if score >= 0.3:
                chunks.append(RetrievedChunk(kind="policy", score=score, text=text, data={"label": label}))
        for c in self.search_knowledge(query, limit=2):
            c.kind = "policy"
            chunks.append(c)
        chunks.sort(key=lambda c: c.score, reverse=True)
        # dedupe by text
        out = []
        seen = set()
        for c in chunks:
            if c.text in seen:
                continue
            seen.add(c.text)
            out.append(c)
            if len(out) >= limit:
                break
        return out

    def retrieve(self, query: str, *, limit: int = 6) -> list[RetrievedChunk]:
        chunks = []
        chunks.extend(self.search_products(query, limit=4))
        chunks.extend(self.search_faqs(query, limit=2))
        chunks.extend(self.search_policies(query, limit=1))
        chunks.sort(key=lambda c: c.score, reverse=True)
        return chunks[:limit]
