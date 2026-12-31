"""All clinical thresholds live here so a clinician can review them in one place.
Every value is a SCREENING/ROUTING heuristic, never a diagnosis. Verify against the
cited source before shipping (see knowledge/chunks.json)."""

SEVERITY_SCALES = {
    "facial_hair": ["none", "mild", "moderate", "severe", "rapidly_worsening"],
    "acne": ["none", "occasional", "persistent", "severe", "scarring"],
    "hair_loss": ["none", "mild", "moderate", "severe", "progressive"],
    "menstrual": ["regular", "occasionally_irregular", "frequently_irregular",
                  "very_infrequent", "no_periods"],
}

IMPACT_SCALE = ["none", "a_little", "quite_a_bit", "a_lot"]  # 0..3

# Asian-Pacific cut-offs (WHO Asia-Pacific / IDF South-Asian). TODO(clinician): confirm.
BMI_OVERWEIGHT_ASIAN = 23.0
BMI_OBESE_ASIAN = 25.0
WAIST_CM_HIGH_ASIAN_WOMEN = 80.0

# PHQ-9 / GAD-7 standard severity bands (Kroenke 2001; Spitzer 2006).
PHQ9_BANDS = [(0, 4, 0), (5, 9, 1), (10, 14, 2), (15, 19, 3), (20, 27, 4)]
GAD7_BANDS = [(0, 4, 0), (5, 9, 1), (10, 14, 3), (15, 21, 4)]

CONCERN_TO_DOMAIN = {
    "facial_hair": "androgen", "acne": "androgen", "hair_loss": "androgen",
    "irregular_periods": "menstrual", "weight_metabolic": "metabolic",
    "fertility": "fertility", "mood_stress": "mental", "energy_fatigue": "metabolic",
    "menopause_symptoms": "menopause_bone_cv", "sleep": "sleep",
}

TIER_FOCUS_NOW = 4.0
TIER_MONITOR = 2.0

# Default NVIDIA NIM reasoning model (overridable via LLM_MODEL env var).
DEFAULT_LLM_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
# Token budgets sized for reasoning + final JSON output.
CHAT_MAX_TOKENS = 1024
EXPLAIN_MAX_TOKENS = 1500
JUDGE_MAX_TOKENS = 1024
AGENT_EXPLAIN_MAX_TOKENS = 1024

# Evidence retriever selection: "vector" (default: FAISS + abstention, with
# automatic fallback to "tfidf"), "tfidf", "bm25", or "hybrid".
# Override at runtime via the RETRIEVER_MODE environment variable.
RETRIEVER_MODE = "vector"
FALLBACK_RETRIEVER = "tfidf"
VALID_RETRIEVERS = ("tfidf", "bm25", "vector", "hybrid")

# Apply dev-calibrated abstention threshold by default in retrieve().
# Override via ABSTENTION_ENABLED=0/false or RETRIEVER_MIN_SCORE=<float>.
ABSTENTION_ENABLED = True

# Multilingual dense embedding model for FAISS vector & hybrid search
# (English + Hinglish/Hindi, 384-dim). Override via EMBEDDING_MODEL env var.
EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

# Standard untuned Reciprocal Rank Fusion constant (Cormack et al., 2009).
RRF_K = 60

# Abstention thresholds calibrated ONLY on the disjoint 24-query dev set
# (`tests/eval/abstention_dev.jsonl`), never on `tests/eval/retrieval_eval.jsonl`.
# Default retrieval keeps min_score=None unless caller opts into abstention.
ABSTENTION_THRESHOLDS_11 = {
    "tfidf": 0.0908,
    "bm25": 4.2995,
    "vector": 0.3716,
    "hybrid": 0.0324,
}
ABSTENTION_THRESHOLDS_66 = {
    "tfidf": 0.1308,
    "bm25": 10.0485,
    "vector": 0.4794,
    "hybrid": 0.0324,
}
