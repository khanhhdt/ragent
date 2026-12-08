import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from unicodedata import normalize

CHITCHAT_ANCHORS: dict[str, tuple[str, ...]] = {
    "greeting": (
        "hello",
        "hi there",
        "good morning",
        "good afternoon",
        "hey",
        "how are you",
        "xin chào",
        "chào bạn",
        "chào buổi sáng",
        "alo",
        "bạn khỏe không",
    ),
    "thanks": (
        "thank you",
        "thanks a lot",
        "appreciate your help",
        "cảm ơn bạn",
        "cảm ơn nhiều",
        "cám ơn nhé",
    ),
    "goodbye": (
        "goodbye",
        "bye",
        "see you later",
        "tạm biệt",
        "hẹn gặp lại",
        "chào tạm biệt",
    ),
    "help": (
        "who are you",
        "what can you do",
        "how can you help me",
        "bạn là ai",
        "bạn làm được gì",
        "bạn có thể giúp gì cho tôi",
    ),
}

CHITCHAT_REPLIES: dict[str, dict[str, str]] = {
    "greeting": {
        "vi": (
            "Xin chào! Tôi là trợ lý tra cứu tri thức nội bộ Ragent. "
            "Hãy đặt câu hỏi về các tài liệu bạn được phép đọc — tôi sẽ trả lời kèm trích dẫn nguồn cụ thể."
        ),
        "en": (
            "Hello! I'm Ragent, your internal knowledge assistant. "
            "Ask me anything about the documents you have access to, and I will answer with source citations."
        ),
    },
    "thanks": {
        "vi": "Không có gì! Nếu bạn cần tra cứu thêm thông tin trong tài liệu nội bộ, cứ hỏi tôi nhé.",
        "en": "You're welcome! Let me know if you need to look up anything else in your documents.",
    },
    "goodbye": {
        "vi": "Tạm biệt và hẹn gặp lại! Chúc bạn một ngày làm việc hiệu quả.",
        "en": "Goodbye! Have a productive day, and feel free to come back anytime.",
    },
    "help": {
        "vi": (
            "Tôi hỗ trợ tìm kiếm và trả lời câu hỏi dựa trên các tài liệu nội bộ bạn có quyền truy cập, "
            "kèm trích dẫn trang và đoạn gốc để đối chiếu. Bạn cũng có thể dùng Bộ lọc để thu hẹp theo tài liệu, "
            "phân loại, thẻ, phòng ban hoặc ngày hiệu lực."
        ),
        "en": (
            "I can search and answer questions grounded strictly in the internal documents you have permission to read, "
            "with page-level source citations. You can also use Filters to narrow results by document, category, tags, "
            "department, or effective date."
        ),
    },
}

_VIETNAMESE_DIACRITIC_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)
_VIETNAMESE_ASCII_CUES_RE = re.compile(
    r"\b(xin chao|chao ban|cam on|tam biet|ban la ai|ban lam duoc gi|alo)\b",
    re.IGNORECASE,
)
_ENTITY_OR_DIGIT_RE = re.compile(r"\d|[A-Z]{2,}-[A-Z0-9]+")


def _detect_language(text: str) -> str:
    normalized = normalize("NFC", text)
    if _VIETNAMESE_DIACRITIC_RE.search(normalized) or _VIETNAMESE_ASCII_CUES_RE.search(normalized):
        return "vi"
    return "en"


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


@dataclass(frozen=True)
class ChitchatMatch:
    intent: str
    score: float
    reply: str


class SemanticChitchatRouter:
    """Routes short conversational/meta utterances using embeddings before hitting vector/BM25 retrieval."""

    def __init__(
        self,
        embed_query: Callable[[str], list[float]],
        embed_passages: Callable[[list[str]], list[list[float]]] | None = None,
        *,
        threshold: float = 0.78,
        max_words: int = 12,
        max_chars: int = 100,
    ):
        self._embed_query = embed_query
        self._embed_passages = embed_passages
        self.threshold = threshold
        self.max_words = max_words
        self.max_chars = max_chars
        self._lock = Lock()
        self._anchors: list[tuple[str, list[float]]] | None = None

    def _ensure_anchors(self) -> list[tuple[str, list[float]]]:
        if self._anchors is not None:
            return self._anchors
        with self._lock:
            if self._anchors is not None:
                return self._anchors
            intents: list[str] = []
            texts: list[str] = []
            for intent, utterances in CHITCHAT_ANCHORS.items():
                for utterance in utterances:
                    intents.append(intent)
                    texts.append(utterance)
            if self._embed_passages is not None:
                vectors = self._embed_passages(texts)
            else:
                vectors = [self._embed_query(text) for text in texts]
            self._anchors = list(zip(intents, vectors, strict=True))
            return self._anchors

    def classify(self, text: str) -> ChitchatMatch | None:
        cleaned = " ".join(normalize("NFC", text).split())
        if not cleaned or len(cleaned) > self.max_chars:
            return None
        words = cleaned.split()
        if len(words) > self.max_words:
            return None
        # Queries with digits or structured identifiers (e.g. LAP-100, 2026) should always hit RAG.
        if _ENTITY_OR_DIGIT_RE.search(cleaned):
            return None

        query_vector = self._embed_query(cleaned)
        anchors = self._ensure_anchors()
        best_intent = ""
        best_score = -1.0
        for intent, anchor_vector in anchors:
            score = _cosine(query_vector, anchor_vector)
            if score > best_score:
                best_score = score
                best_intent = intent

        if best_score < self.threshold or not best_intent:
            return None

        lang = _detect_language(cleaned)
        return ChitchatMatch(
            intent=best_intent,
            score=best_score,
            reply=CHITCHAT_REPLIES[best_intent][lang],
        )
