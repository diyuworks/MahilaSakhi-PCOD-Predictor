# 🌸 MahilaSakhi v3 – Context-Aware PCOS Care-Navigation Platform

[![MahilaSakhi v3 CI Pipeline](https://github.com/diyuworks/MahilaSakhi-PCOD-Predictor/actions/workflows/ci.yml/badge.svg)](https://github.com/diyuworks/MahilaSakhi-PCOD-Predictor/actions/workflows/ci.yml)
[![Tests: Pytest & Jest](https://img.shields.io/badge/Tests-100%25%20Passing-brightgreen)](https://github.com/diyuworks/MahilaSakhi-PCOD-Predictor)
[![Privacy: Zero Data Stored](https://img.shields.io/badge/Privacy-Your%20answers%20are%20not%20stored-green)](docs/privacy.md)
[![Languages](https://img.shields.io/badge/Languages-English%20%7C%20%E0%A4%B9%E0%A4%BF%E0%A4%A8%E0%A5%8D%E0%A4%A6%E0%A5%80%20%7C%20%E0%AA%97%E0%AB%81%E0%AA%9C%E0%AA%B0%E0%AA%BE%E0%AA%A4%E0%AB%80-pink)](https://github.com/diyuworks/MahilaSakhi-PCOD-Predictor)

MahilaSakhi is an evidence-informed, context-aware women's health platform that answers:
> **"Given MY symptoms, reproductive context, health info, goals, and concerns, what should I focus on next?"**

The platform replaces legacy single-form prediction with a validated **care-navigation pipeline**:
**Consent & Privacy Gate → Context Branching (Uterus/Ovaries/Menopause) → Multidimensional Profiling (Severity + Daily Impact) → Domain Prioritisation Engine → Tailored Care Pathway → Verified Guideline Grounding → Single-Page Clinical Visit-Prep Export.**

---

## 📸 Visual Overview

| Landing Screen (Desktop 1280x800) | Hysterectomy Context Branching |
| :---: | :---: |
| ![Landing Screen](docs/screenshots/landing_desktop_1280x800.png) | ![Hysterectomy Path](docs/screenshots/hysterectomy_path_desktop_1280x800.png) |

| Care Map Dashboard with Red-Flag Urgent Banner | High-Res Visit-Prep PDF Export |
| :---: | :---: |
| ![Care Map with Red Flag](docs/screenshots/care_map_red_flag_desktop_1280x800.png) | ![Visit-Prep PDF](docs/screenshots/visit_prep_pdf_page.png) |

---

## 🚀 Key Capabilities (v3)

* 🛡️ **Privacy Architecture:** Your answers are not stored on our servers. Zero persistent health logging, client-side session state, and one-click data deletion endpoint (`/v3/delete`). See [docs/privacy.md](docs/privacy.md) (`TODO(legal review)`).
* 🧭 **Context Gate Branching:** Dynamically handles hysterectomy, bilateral/unilateral oophorectomy, surgical vs. natural menopause, and hormonal contraception. Cycle tracking questions are suppressed when biologically not applicable.
* 🎯 **Domain Prioritisation & Care Pathways:** Ranks 7 core domains (*Androgen, Menstrual, Metabolic, Fertility, Mental Wellbeing, Sleep, Menopause/Cardiovascular*) into actionable tiers: **Focus now**, **Keep an eye on**, and **Maintain**.
* 🚨 **Red-Flag Escalation Engine:** Identifies acute symptoms and distinguishes rapid androgen changes or postmenopausal bleeding from standard PCOS with tiered clinical urgency (*Today*, *This week*, *In 4–6 weeks*).
* 📋 **Validated Psychological Instruments:** Optional **PHQ-9** and **GAD-7** screening (with zero preselected answers and `null` skip serialization) plus immediate and persistent safety alerts for Tele-MANAS (14416) if thoughts of self-harm are indicated.
* 📄 **Single-Page Visit-Prep PDF:** High-resolution server-side consultation summary export (ReportLab) for structured discussions with healthcare providers.
* 💬 **Context-Grounded Care Map Chat:** Llama 3.1-powered conversational explanations strictly grounded in retrieved evidence chunks, with config-selectable retrieval (`tfidf` default; optional `bm25`, `vector` via FAISS, and `hybrid` BM25+FAISS RRF via `RETRIEVER_MODE`), temperature 0.1–0.2, strict citation allowlist validation, and refusal guards against diagnosis and drug prescribing.
* 🌐 **Trilingual Interface:** Complete internationalization in **English**, **Hindi (हिन्दी)**, and **Gujarati (ગુજરાતી)** across all 203 keys:
  * English (`en.json`): Base reference
  * Hindi (`hi.json`): `{"_needs_native_review": true}` (native clinician audit pending)
  * Gujarati (`gu.json`): `{"_needs_native_review": true}` (native clinician audit pending)

---

## 🛠 Tech Stack & Architecture

### Frontend
* **React.js 18** (Modular step components: `ContextStep`, `SymptomsStep`, `ImpactStep`, `MetabolicStep`, `WellbeingStep`, `ConcernStep`)
* **Chart.js & CSS Design Tokens** (WCAG AA compliant, 44px minimum touch targets)
* **Custom i18n Engine** with instant runtime language switching

### Backend & Clinical Engine
* **Flask (Python 3.10+)** with modular v3 blueprints (`backend/v3/`)
* **Scikit-learn Pipeline** with Stratified K-Fold CV & Platt/Sigmoid probability calibration
* **ReportLab** for pixel-precise, one-page vector medical PDF generation
* **Playwright & PyMuPDF** for automated end-to-end multi-viewport screenshot verification

---

## 🧩 Care-Navigation System Architecture

```mermaid
flowchart TD
    A[Patient Enters Onboarding] --> B[Privacy & Consent Screen]
    B --> C[Step 1: Biological Context Gate]
    C -->|Uterus = No| D[Ovaries & Surgical Menopause Check]
    C -->|Uterus = Yes| E[Menopause & Hormone Context]
    D --> F[Suppresses Cycle Tracking & Period Questions]
    E --> G[Step 2-3: Multidimensional Symptoms & Impact]
    F --> G
    G --> H[Step 4: Metabolic & Optional Lab Inputs]
    H --> I[Step 5: Wellbeing PHQ-9 & GAD-7]
    I -->|PHQ-9 Item 9 > 0| J[Immediate Persistent Tele-MANAS 14416 Alert]
    I --> K[Step 6: Chief Concern Selection & Red Flags]
    K --> L[Synthesis Engine /v3/assess]
    L --> M[Scoring: Severity + Impact + Asian Cutoffs]
    L --> N[Red-Flag Detector: Today / This Week / 4-6 Weeks]
    L --> O[Priority Engine: Focus Now / Monitor / Maintain]
    L --> P[Pathway Routing: Specialists, Tests, Doctor Questions]
    L --> Q[Evidence Retrieval from chunks.json]
    Q --> R{Human-Verified Chunks?}
    R -->|Yes| S[Grounded Explainer Llama-3.1 temperature 0.2]
    R -->|No or Failed Validation| T[Deterministic Safe Educational Template]
    M & N & O & P & S & T --> U[Interactive 'My PCOS Care Map' Dashboard]
    U --> V[Server-Side 1-Page Visit-Prep PDF Export]
    U --> W[Context-Aware Chat with Diagnosis/Dosage Refusal Guards]
```

---

## 🛡️ Clinical Safety & Regulatory Design

1. **Non-Diagnostic Imperative:** The app never diagnoses, prescribes, or calculates an arbitrary "PCOS probability" without pelvic ultrasound confirmation.
2. **Context Gate First:** Biological context strictly dictates clinical routing. Hysterectomy or natural/surgical menopause suppresses period tracking advice.
3. **Escalation & Cancer Rule-Out:** Rapidly worsening virilizing symptoms or postmenopausal vaginal bleeding immediately trigger clinical evaluation alerts to exclude androgen-secreting tumors or endometrial hyperplasia.
4. **Crisis Helplines:** If self-harm is indicated on PHQ-9 item 9, an un-dismissible emergency banner connects the patient to India's national crisis helpline (**Tele-MANAS: 14416**).
5. **Zero-Persistence Privacy Architecture:** Your answers are not stored on our servers. Zero third-party analytics; all inputs live in client React state; one-click `/v3/delete` endpoint. See [docs/privacy.md](docs/privacy.md) (`TODO(legal review)` for DPDP Act 2023 formal certification).
6. **Knowledge Base Verification Protocol:** Evidence chunks in `backend/knowledge/chunks.json` must be human-verified by a clinician before the LLM explainer is permitted to cite them:
   ```bash
   python scripts/verify_chunks.py
   ```
   Only an authorized clinician may flip `"verified": true` in `chunks.json`. If unverified, the system strictly falls back to safe deterministic educational templates.

---

## 🔬 Model Limitations & Honest Ablation Study

Early iterations of symptom prediction tools on the Kerala clinical dataset frequently claimed an inflated **~98% diagnostic accuracy** (not reproduced under stratified CV: ~89% accuracy, cause not established). Rigorous clinical audit reveals that high predictive performance is driven almost entirely by **data leakage from transvaginal/pelvic ultrasound variables** (`Follicle No. (L)` and `Follicle No. (R)`).

When pelvic ultrasound findings are omitted, sensitivity/recall drops precipitously:

| Feature Subset | Number of Features | ROC-AUC | Accuracy | Precision | Recall (Sensitivity) |
|---|---|---|---|---|---|
| **Full Clinical Set (Ultrasound + Labs + Symptoms)** | 41 | **0.962** | 89.1% | 0.910 | **0.740** |
| **No Ultrasound (Labs + Symptoms only)** | 36 | 0.886 | 81.9% | 0.800 | 0.593 |
| **No Ultrasound & No Labs (Questionnaire only)** | 25 | 0.885 | 81.7% | 0.791 | 0.605 |
| **Symptoms Only (11 Basic History questions)** | 11 | 0.891 | 83.4% | 0.781 | 0.689 |

### Clinical Implications:
1. **No Ultrasound = No Risk Probability:** PCOS cannot be diagnosed from a questionnaire alone under the 2023 International Evidence-Based Guideline. MahilaSakhi v3 **refuses** to output an arbitrary probability without confirmed ultrasound follicle inputs, routing users to holistic care pathways instead.
2. **Dataset-Specific Caveat:** The observation that `symptoms-only AUC ≈ no-ultrasound AUC` reflects the hospital referral pattern in this dataset (ten hospitals across Kerala) and is **not** evidence that symptoms alone are sufficient in general outpatient or screening settings.
3. **Probability Calibration:** The clinical Random Forest model (`model/pcod_clinical_v3.pkl`) uses Platt/Sigmoid probability calibration inside a 5-fold stratified cross-validation pipeline, achieving **ROC-AUC of 0.959**, **Recall of 81.9%**, and a low **Brier score of 0.0735**.
4. **Model Card:** Detailed dataset provenance, performance curves, and ethical bounds are documented in [`docs/model_card.md`](docs/model_card.md).

---

## 🎙️ Voice: How It Works and Privacy

MahilaSakhi integrates bilingual speech capabilities (Speech-to-Text via Web Speech API `SpeechRecognition` and Text-to-Speech via `speechSynthesis`) directly into the clinical care map and assistant:

### 1. Architectural Guardrails
* **Existing Clinical Pipeline Unchanged**: Voice operates strictly as an accessible input/output layer on top of `/chat`. Spoken queries undergo identical safety checking (`backend/v3/safety.py`), intent routing, and clinical bounds. No unverified voice-to-profile extraction or separate LLM bypassing occurs.
* **Never Auto-Sent**: Speech transcripts populate the input box for patient inspection and editing. The message is only transmitted when the user explicitly clicks the Send button.
* **Read-Aloud TTS**: Each assistant message provides a "Listen / Stop" button. Tapping reads guideline answers aloud at a natural pace (0.95x rate). Wizard questions and Care Map cards also include a small speaker button for audio accessibility without auto-playing. Respects `prefers-reduced-motion`.
* **Crisis Safety**: In life-safety situations (self-harm or acute crisis), spoken guidance is accompanied by an unmissable, high-contrast tappable `tel:14416` button connecting directly to India's national Tele-MANAS helpline.

### 2. Privacy & Zero-Persistence Guarantee
* **No Server Audio Storage**: MahilaSakhi never records, streams, logs, or stores audio data or voice transcripts on any server.
* **Client-Side Speech Processing**: Audio is processed directly by the client browser's speech recognition engine (e.g. Google's on-device/browser speech service in Chrome).
* **Explicit User Consent**: A dedicated bilingual Voice Privacy dialog appears before the microphone is enabled for the first time, noting browser speech processing and advising headphones in shared/public places. Consent is held in client React state only (never persisted to localStorage or cookies).
* **Graceful Fallback**: If speech recognition is unsupported or permission is denied, a friendly localized banner appears and standard text interaction continues without disruption.

### 3. Manual Testing Checklist
* **Chrome Desktop (Windows/macOS)**: Click mic, accept privacy dialog, speak English query -> text populates input field -> edit and submit. Click Listen on assistant answer -> audio speaks and Stop toggles.
* **Chrome Android**: Toggle Hindi -> click mic -> speak "pcod me kya diet leni chahiye" -> Hindi transcript appears in input field -> send -> verify Hindi TTS voice.
* **Offline Behavior**: When disconnected, browser speech recognition triggers a friendly network error notice while typing remains accessible.
* **Firefox & Safari Behavior**: Safari and desktop Firefox have partial or vendor-prefixed SpeechRecognition support; if unsupported, the app displays a clear, localized message advising the user to continue typing.

---

## ⚙️ How to Run & Test the Project

### 1️⃣ Clone & Setup
```bash
git clone https://github.com/diyuworks/MahilaSakhi-PCOD-Predictor.git
cd MahilaSakhi-PCOD-Predictor
```

### 2️⃣ Run Tests
```bash
# Backend pytest suite (259 tests; optional RAG/FastAPI/Qdrant tests use importorskip when extras are absent)
python -m pytest tests -v

# Chat v2 golden eval suite (86 cases)
python scripts/run_chat_eval.py

# Frontend Jest suite (9 tests)
cd frontend
npm test -- --watchAll=false --runInBand
cd ..
```

---

## ⚡ FastAPI RAG Service & Structured LLM Client

Alongside the Flask app (kept unchanged for existing routes and safety gates), MahilaSakhi provides:

### 1. FastAPI RAG Microservice (`backend/rag_service.py`)
Exposes strict Pydantic-validated endpoints with automatic OpenAPI docs at `/docs`:
* `GET /health` — active default retriever and supported modes
* `POST /retrieve` — runs `tfidf`, `bm25`, `vector`, or `hybrid` with `only_verified=True` default, returning ranked chunks, raw scores, and `latency_ms`
* `POST /ingest` — Markdown chunking preview with `heading` breadcrumbs and `"verified": false`
* `POST /verify-faithfulness` — sentence-level claim verification against cited chunks

```bash
uvicorn backend.rag_service:app --reload --port 8000
# OpenAPI docs: http://127.0.0.1:8000/docs
```

### 2. Structured LLM Client (`backend/v3/llm_client.py`)
* **Strict JSON Schema Validation:** Validates parsed LLM output using `jsonschema==4.26.0` against explicit schemas (`EXPLAIN_RESPONSE_SCHEMA`, `GROUNDED_CHAT_RESPONSE_SCHEMA`, `FAITHFULNESS_JUDGE_SCHEMA`) with `additionalProperties: false`.
* **Exponential-Backoff Retry & Telemetry:** Retries transient provider errors, malformed JSON, and schema violations (`max_retries=3`), logging latency and token counts (`prompt_tokens`, `completion_tokens`, `total_tokens`) without logging patient text.
* **Multi-Provider SDK Adapters:** Supports `openai` (compatible with NVIDIA NIM / OpenAI), `anthropic`, and `gemini` through a unified interface (`anthropic` and `gemini` adapters are unit-tested with mocks).

---

## 🔍 4-Way Evidence Retrieval, Ingestion & Answer Faithfulness

MahilaSakhi supports four config-selectable retrievers over `backend/knowledge/chunks.json` (11 guideline chunks; all currently `"verified": false`, so production `load_chunks(only_verified=True)` returns `0` chunks until clinician verification):

* **`tfidf` (default):** `scikit-learn==1.8.0` (`TfidfVectorizer(stop_words="english")` + cosine similarity)
* **`bm25`:** `rank-bm25==0.2.2` (untuned `BM25Okapi` defaults: `k1=1.5`, `b=0.75`, `epsilon=0.25`, lowercase `\w+` tokenization)
* **`vector`:** `sentence-transformers==6.3.0` (`paraphrase-multilingual-MiniLM-L12-v2`, 384-dim, English + Hinglish/Hindi) + `faiss-cpu==1.16.1` (`IndexFlatIP` on L2-normalized vectors)
* **`qdrant` adapter (`backend/v3/qdrant_store.py`):** `qdrant-client==1.21.0` vector store supporting in-memory (`:memory:`), persistent local path, and remote URL with cosine distance, payload filters (`tags`, `verified`), and `score_threshold` abstention
* **`hybrid`:** BM25 + FAISS vector fused via **Reciprocal Rank Fusion (RRF, `k=60`)**
* **Selection:** Set `RETRIEVER_MODE=tfidf|bm25|vector|hybrid` in the environment (or `backend/v3/config.py`). Optional vector/PDF deps live in `requirements-rag.txt` so default cloud deploys stay lightweight.
* **Citation Safety Unchanged:** All four retrievers return the identical `List[Dict[str, Any]]` format; `explain.py` and `chat.py` citation allowlist validation is completely unmodified.

### How to Reproduce
```bash
# Optional dense-retrieval & PDF dependencies
pip install -r requirements-rag.txt

# 1. 4-way full-corpus benchmark (all 11 chunks, no tag pre-filter)
python scripts/run_retrieval_eval.py

# 2. 4-way tag-filtered benchmark (matches production tag pools)
python scripts/run_retrieval_eval.py --tag-filtered

# 3. Subset / JSON export
python scripts/run_retrieval_eval.py --retrievers tfidf,bm25,vector,hybrid --json-out retrieval_results.json

# 4. Run retrieval, ingestion & faithfulness tests
python -m pytest tests/test_retrieval.py tests/test_rag_pipeline.py -v
```

### 4-Way Retrieval Benchmark Results (42 Verified Queries)

Dataset: `tests/eval/retrieval_eval.jsonl` (**42 reviewed & verified query-to-chunk relevance labels** — **32 in-scope**: 12 direct English, 10 paraphrased English, 10 Hinglish; **10 out-of-scope** reported separately; `para_en_02` scoped to `PCOS-GL-2023-ANDROGEN-01`). No hyperparameter, stopword, or RRF weight tuning was performed on the evaluation set.

#### In-Scope Overall Metrics — Full Corpus (11 chunks, unfiltered)
| Retriever | N | Recall@1 | Recall@3 | Recall@5 | MRR | nDCG@5 |
|---|---:|---:|---:|---:|---:|---:|
| **TF-IDF** (default) | 32 | 0.823 | 0.854 | 0.854 | 0.876 | 0.847 |
| **BM25Okapi** (untuned) | 32 | 0.823 | 0.854 | 0.885 | 0.880 | 0.860 |
| **FAISS Vector** (multilingual) | 32 | **0.917** | **1.000** | **1.000** | **0.969** | **0.977** |
| **Hybrid** (BM25 + Vector RRF) | 32 | 0.854 | 0.948 | 0.990 | 0.923 | 0.932 |

Per-category `Recall@1` / `MRR` / `nDCG@5` (`full_corpus`):
* `direct_en` (N=12): all 4 retrievers scored **`1.000 / 1.000 / 1.000`**
* `hinglish` (N=10): TF-IDF, BM25, Hybrid **`1.000 / 1.000 / 1.000`** | Vector `0.900 / 0.950 / 0.963`
* `paraphrased_en` (N=10): TF-IDF `0.433 / 0.602 / 0.510` | BM25 `0.433 / 0.615 / 0.553` | Hybrid `0.533 / 0.753 / 0.782` | Vector **`0.833 / 0.950 / 0.963`**

#### In-Scope Overall Metrics — Tag-Filtered (production tag pools, 1–3 chunks)
| Retriever | N | Recall@1 | Recall@3 | Recall@5 | MRR | nDCG@5 |
|---|---:|---:|---:|---:|---:|---:|
| **TF-IDF** (default) | 32 | 0.885 | 1.000 | 1.000 | 0.953 | 0.965 |
| **BM25Okapi** (untuned) | 32 | 0.854 | 1.000 | 1.000 | 0.938 | 0.954 |
| **FAISS Vector** (multilingual) | 32 | **0.917** | 1.000 | 1.000 | **0.969** | **0.977** |
| **Hybrid** (BM25 + Vector RRF) | 32 | **0.917** | 1.000 | 1.000 | **0.969** | **0.977** |

> **Small-corpus note:** The curated clinical guideline file contains **11 chunks** (all `"verified": false` pending clinician audit), so `Recall@5 = 1.000` on 11 chunks reflects a small evaluation corpus. In production-style `tag_filtered` pools (1–3 chunks), **FAISS Vector and Hybrid tied** (`R@1 0.917`, `R@3/5 1.000`, `MRR 0.969`, `nDCG@5 0.977`). To stress-test ranking with realistic distractors without inventing medical guidelines, we also evaluated an **expanded 66-chunk corpus** (11 clinical chunks + 55 real Markdown chunks ingested from `docs/` via `scripts/ingest_docs.py`).

#### Expanded Corpus (66 chunks: 11 clinical + 55 ingested repo doc distractors, unfiltered)
| Retriever | N | Recall@1 | Recall@3 | Recall@5 | MRR | nDCG@5 |
|---|---:|---:|---:|---:|---:|---:|
| **TF-IDF** | 32 | 0.760 | 0.854 | 0.854 | 0.834 | 0.820 |
| **BM25Okapi** | 32 | 0.792 | 0.854 | 0.885 | 0.853 | 0.847 |
| **FAISS Vector** | 32 | 0.844 | **0.958** | **0.958** | **0.911** | **0.919** |
| **Hybrid** (BM25 + Vector RRF) | 32 | **0.854** | 0.885 | 0.885 | 0.901 | 0.878 |

```bash
# Reproduce expanded 66-chunk evaluation
python scripts/run_retrieval_eval.py --extra-chunks backend/knowledge/eval_distractor_chunks.json
```

#### Out-of-Scope Abstention Thresholds (Calibrated on Disjoint DEV Set → Held-Out TEST)
To avoid data leakage, per-retriever abstention thresholds (`min_score` in `rank_chunks()`) were tuned **strictly on a separate 24-query dev set** (`tests/eval/abstention_dev.jsonl`: 12 in-scope + 12 OOS, zero overlap with `retrieval_eval.jsonl`), then frozen and evaluated **once** on the held-out 42-query test set (`32` in-scope + `10` OOS):

| Corpus | Retriever | DEV Threshold | DEV Bal. Acc | TEST In-Scope Kept | TEST OOS Rejected |
|---|---|---:|---:|---:|---:|
| 11 chunks | TF-IDF | `0.0908` | 1.000 | 24/32 (75%) | **10/10 (100%)** |
| 11 chunks | BM25Okapi | `4.2995` | 1.000 | 24/32 (75%) | **10/10 (100%)** |
| 11 chunks | **FAISS Vector** | `0.3716` | 1.000 | **31/32 (97%)** | **10/10 (100%)** |
| 11 chunks | Hybrid (RRF) | `0.0324` | 0.917 | 27/32 (84%) | 6/10 (60%) |
| 66 chunks | TF-IDF | `0.1308` | 1.000 | 21/32 (66%) | 9/10 (90%) |
| 66 chunks | **BM25Okapi** | `10.0485` | 1.000 | **27/32 (84%)** | **10/10 (100%)** |
| 66 chunks | **FAISS Vector** | `0.4794` | 1.000 | **27/32 (84%)** | **10/10 (100%)** |
| 66 chunks | Hybrid (RRF) | `0.0324` | 0.958 | 26/32 (81%) | 7/10 (70%) |

```bash
# Reproduce dev -> held-out abstention calibration
python scripts/calibrate_abstention.py
python scripts/calibrate_abstention.py --extra-chunks backend/knowledge/eval_distractor_chunks.json
```

#### Out-of-Scope Behavior Before Thresholding (N=10, Raw Scores)
| Mode | Retriever | Empty Result | Non-Zero Top-1 Score |
|---|---|---:|---:|
| `full_corpus` | TF-IDF | 0 / 10 | 3 / 10 |
| `full_corpus` | BM25Okapi | 0 / 10 | 8 / 10 |
| `full_corpus` | FAISS Vector | 0 / 10 | 10 / 10 |
| `full_corpus` | Hybrid (RRF) | 0 / 10 | 10 / 10 |
| `tag_filtered` | TF-IDF | 4 / 10 | 1 / 10 |
| `tag_filtered` | BM25Okapi | 4 / 10 | 2 / 10 |
| `tag_filtered` | FAISS Vector | 4 / 10 | 6 / 10 |
| `tag_filtered` | Hybrid (RRF) | 4 / 10 | 6 / 10 |

**Key Takeaways:**
1. **Dense embeddings dramatically improve paraphrased retrieval:** On `full_corpus`, multilingual FAISS vector search nearly doubled `paraphrased_en` Recall@1 (`0.833` vs `0.433` for TF-IDF/BM25) and reached `1.000` Recall@5 overall.
2. **Why unweighted RRF lagged pure Vector on `full_corpus`:** Untuned BM25 lacked stopword filtering and ranked irrelevant chunks at #1 on several paraphrased and OOS queries (`oos_09` scored `2.6919`); giving it equal RRF weight pulled Hybrid down on `paraphrased_en` (`0.533` vs `0.833`), while restoring `hinglish` Recall@1 back to `1.000`.
3. **Abstention thresholding is still needed:** Without a similarity threshold, both dense cosine and lexical rankers return chunks for every non-empty pool. On `full_corpus`, OOS vector cosine scores stayed low (`0.1056`–`0.3555`). Any threshold, stopword list, or RRF weight tuning should be done on a **separate held-out split** after verifying ground-truth labels.

### PDF & Markdown Ingestion (`scripts/ingest_docs.py`)
Splits `.pdf` (via `pymupdf`) and `.md` documents into overlapping word-window chunks with `source`, `source_type`, `page` (PDF) or `heading` breadcrumb (Markdown), `chunk_index`, and `"verified": false` (never overwrites `backend/knowledge/chunks.json` by default):
```bash
python scripts/ingest_docs.py --input docs/model_card.md --tags metabolic
python scripts/ingest_docs.py --input path/to/guideline.pdf --tags menstrual,androgen --chunk-size 180 --chunk-overlap 40
```

### Answer Faithfulness Check (`backend/v3/faithfulness.py`)
Citation-ID allowlists (`explain.py`, `chat.py`) only confirm an LLM cited a retrieved chunk ID — not that its claims are truthful to that chunk. `check_faithfulness()` performs sentence-level offline verification (content-term coverage, unsupported numbers/units, negation mismatch, invalid cite detection), with an optional `check_faithfulness_llm()` judge hook:
```bash
python scripts/run_faithfulness_sample.py
```
Measured sample outcomes:
* `sample_01_supported`: **SUPPORTED** (`1.000`)
* `sample_02_partially_supported` (adds ungrounded home remedy): **PARTIALLY_SUPPORTED** (`0.500`)
* `sample_03_valid_cite_hallucinated_claim` (valid cite ID + `metformin 1000 mg` / `6 months` MRI): **PARTIALLY_SUPPORTED** (`0.500`, flags `unsupported_numbers:1000 mg,6 months`)
* `sample_04_wrong_number` (`10 years` instead of `1 to 3 years`): **UNSUPPORTED** (`0.000`, flags `unsupported_numbers:10 years`)
* `sample_05_negation_flip` (`should not screen`): **UNSUPPORTED** (`0.000`, flags `possible_negation_mismatch`)

### 3️⃣ Start Backend (Flask)
```bash
cd backend
python app.py
# Backend runs on: http://127.0.0.1:5000
```

### 4️⃣ Start Frontend (React)
```bash
cd frontend
npm install
npm start
# Frontend runs on: http://localhost:3000
```

### 5️⃣ Automated Screenshot Capture
```bash
python scripts/capture_screenshots.py
```

---

## 🤖 LangGraph Screening Agent (`/agent/screen`)

On branch `feat/langgraph-screening-agent`, MahilaSakhi adds a stateful **LangGraph** screening workflow (`backend/v3/screening_agent.py` + `backend/v3/agent_api.py`) without altering any existing endpoint (`/v3/assess`, `/chat`, `/predict`, `/screen`, `/v3/delete`, `/v3/visit-prep-pdf`).

```mermaid
flowchart TD
    S(["START"]) --> V["1. validate_input"]
    V --> RF["2. red_flag_check"]
    RF -->|Urgent red flag or invalid input| RP["8. report"]
    RF -->|Safe| US["3. check_ultrasound"]
    US -->|Missing Follicle L/R| RP
    US -->|Present| RM["4. risk_model (Random Forest tool)"]
    RM --> RE["5. retrieve_evidence (verified chunks only)"]
    RE --> EX["6. explain (LLM JSON Schema + retry)"]
    EX --> SC["7. safety_check (banned / cites / faithfulness)"]
    SC -->|Failed & retries < 1| EX
    SC -->|Blocked after 1 retry -> fixed safe msg| HR_CHK{"probability >= 0.65?"}
    SC -->|Passed| HR_CHK
    HR_CHK -->|Yes| HR["human_review (LangGraph interrupt)"]
    HR_CHK -->|No| RP
    HR -->|Reviewer resumes w/ token| RP
    RP --> E(["END"])
```

### Key Safeguards & Configuration
* **Urgent red flags always win:** `validate_input` never short-circuits before `red_flag_check`, so acute symptoms / PHQ-9 item 9 / postmenopausal bleeding still return urgent advice even if other fields are missing or invalid. Non-urgent red flags (`4_6_weeks`) are included in the final report.
* **No ultrasound = no risk score:** Reuses `REQUIRED = ["Follicle No. (L)", "Follicle No. (R)"]` from `clinical_mode.py`. The LLM never calculates or alters the RF probability.
* **High-risk threshold (`0.65`):** Reused from `backend/app.py:208` (**NOT clinically validated**). Verified against `pcod_clinical_v3.pkl` on synthetic profiles (`low=0.029`, `mid=0.622`, `high=0.967`).
* **Checkpointer (Option B):** `MemorySaver` by default. Persistent SQLite (`data/agent_checkpoints.sqlite`, gitignored, outside `backend/`, **synthetic data only**) activates only when `AGENT_CHECKPOINTER=sqlite`.
* **Reviewer auth:** `thread_id` is always generated server-side (`uuid4`). `GET /agent/screen/<id>` and `POST /agent/screen/<id>/resume` require `REVIEWER_TOKEN` (`Authorization: Bearer` or `X-Reviewer-Token`); if unset, both return `503`. Unauthenticated callers receive `401` with zero health data.
* **Tracing:** Per-node metadata-only logging (`node`, `latency_ms`, `error`) with optional Langfuse enabled only when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set. Zero patient/health text is logged or traced.

### Reproduce Tests & Routing Eval
```bash
pip install -r requirements-agent.txt
python -m pytest tests -v
python scripts/eval_agent_routing.py
```

---

## 🎯 Roadmap & Future Improvements

* 🏥 **Native Clinician Translation Reviews**: Specialized gynecological dialect audits for regional Gujarati and Hindi terminology.
* 📶 **Offline / Low-Connectivity PWA Support**: Progressive Web App service workers for unstable tier-2/tier-3 network resilience.
* 🔍 **Local Vector Similarity Search**: Embeddings-based retrieval (FAISS / ChromaDB) for expanded guideline literature.

---

## 👩‍💻 Author

**Diya Malviya**  
Passionate about **AI, HealthTech, and Full Stack Development**
