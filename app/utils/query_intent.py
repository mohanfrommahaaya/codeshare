"""Lightweight intent checks for analytics queries vs greetings / chit-chat."""
import re
from typing import Optional, Tuple

# Exact / near-exact non-data messages
_GREETING_EXACT = {
    "hi",
    "hello",
    "hey",
    "hiya",
    "yo",
    "sup",
    "thanks",
    "thank you",
    "thankyou",
    "thx",
    "ok",
    "okay",
    "bye",
    "goodbye",
    "good morning",
    "good afternoon",
    "good evening",
    "good night",
    "how are you",
    "how's it going",
    "whats up",
    "what's up",
    "help",
    "test",
}

_GREETING_PREFIXES = (
    "hi ",
    "hello ",
    "hey ",
    "thanks ",
    "thank you",
)

# Signals that the user is asking an analytics / data question
_DATA_HINTS = re.compile(
    r"\b("
    r"how many|how much|show|list|count|sum|average|avg|total|"
    r"group by|by state|by status|by company|compare|trend|"
    r"hire|hires|callback|callbacks|case|cases|task|tasks|"
    r"e-?verify|hierarchy|employee|company|verification|"
    r"what is|what are|which|where|when|top \d+"
    r")\b",
    re.IGNORECASE,
)

EXAMPLE_QUESTIONS = (
    "How many E-Verify cases are there for each verification status?",
    "How many new hires are there in each employee work state?",
    "How many callbacks are there by call status?",
    "Show the number of tasks in each task status",
)


def normalize_query(query: str) -> str:
    return re.sub(r"\s+", " ", (query or "").strip().lower())


def is_non_data_query(query: str) -> bool:
    """Return True when the message should not run Search/SQL."""
    q = normalize_query(query)
    if not q or len(q) < 2:
        return True

    q_clean = q.rstrip("!?.")
    if q_clean in _GREETING_EXACT:
        return True

    if any(q_clean.startswith(p) for p in _GREETING_PREFIXES) and not _DATA_HINTS.search(q):
        return True

    # Very short with no data keywords
    if len(q_clean.split()) <= 2 and not _DATA_HINTS.search(q):
        return True

    return False


def non_data_reply(query: Optional[str] = None) -> str:
    examples = "\n".join(f"• {ex}" for ex in EXAMPLE_QUESTIONS)
    return (
        "Hello! Please ask a data question about your Fabric tables.\n\n"
        "Examples:\n"
        f"{examples}"
    )


def check_query_intent(query: str) -> Tuple[bool, Optional[str]]:
    """
    Returns (is_data_question, message_if_blocked).
    """
    if is_non_data_query(query):
        return False, non_data_reply(query)
    return True, None
