# DriveSafe AI — Conversational Motor Insurance Assistant

A lightweight, strictly grounded conversational RAG chatbot built with **Python**, **Streamlit**, **PyMuPDF**, **pdfplumber**, **rank-bm25**, **Pydantic**, and the official **Google Gemini (`google-genai`) SDK**. It answers customer questions about **Drive-Safe Essential** and **Drive-Safe Comprehensive** motor insurance policies exclusively from the provided policy PDFs, with verbatim policy citations and multi-layer hallucination control.

---

## 1. Problem Statement

Motor insurance customers need clear, accurate answers about deductibles, coverage differences, exclusions, add-ons, and claim timelines—without risking fabricated terms or incorrect advice. **DriveSafe AI** reads the two official Drive-Safe policy PDFs dynamically, tracks multi-turn customer context (such as engine capacity and voluntary deductible choices), distinguishes between **explicit exclusions** and **missing information**, and refuses to guess when a rule is absent or ambiguous.

---

## 2. Key Features

- **Dynamic PDF Ingestion & Table Extraction:** Extracts sections, callouts, exclusions, add-ons, claim timelines, and deductible tables dynamically from both PDFs (`PyMuPDF` + `pdfplumber`). Assignment documents are explicitly excluded from indexing.
- **BM25 Keyword Retrieval with Fallback Pass:** Synonym-aware tokenization (`deductible`/`excess`, `cc`/`engine capacity`, `laptop`/`personal belongings`, `zero dep`/`zero depreciation`, etc.), policy-aware scoping, balanced dual-policy comparison retrieval, and a secondary fallback pass for multi-rule questions.
- **Session-Scoped Conversational Memory:** Tracks vehicle engine capacity (immediately updating when changed, e.g. `1600cc` → `2200cc`), explicitly stated policy plan, voluntary deductible option, previous topic, and recent chat turns. Never assumes a policy plan when unspecified.
- **Structured Output & Pydantic Validation:** Uses Gemini JSON schema mode (`ChatbotLLMResponse`) validated via Pydantic with `reply`, `source_quote`, `is_supported`, `answer_type`, and multi-source `references[]`.
- **Multi-Layer Hallucination Control:** Verbatim quote verification (whitespace normalization only), chunk ID/policy/page metadata validation, numeric claim checks (₹ amounts and percentages), deterministic deductible arithmetic from retrieved table rows, undefined boundary guard (exact `1500cc`), absent-concept guard (`loyalty discount`), and untrusted-input prompt-injection defense.
- **Clean Monochrome Streamlit UI (`drivesafe.`):** Modern black, white, beige, and grey editorial SaaS design with subtle warm radial mesh gradients, `Inter` typography, CSS base64 outline SVG icons, compact sticky bottom composer, 2×2 empty-state suggestion cards (`Deductibles`, `Coverage`, `Premiums`, `Add-ons`), collapsible **Conversation context** and **Index details**, **New Conversation**, subtle semantic verification indicators, expandable **View policy reference** cards (evidence ID tucked inside details and kept in exports), and JSON conversation log export.
- **Dynamic Session PDF Upload:** Sidebar **Knowledge Base** supports uploading multiple additional motor insurance PDFs in-session via `st.file_uploader` with file type/size/header/password/empty-text/assignment-doc validation, SHA-256 duplicate detection, explicit retrieval scope toggle (**Default policies only** by default vs. **Include uploaded policies**), per-document removal, **Restore Default Policies**, automatic BM25 index refresh, and conversation context reset on KB changes.

---

## 3. Technology Stack

| Layer | Choice |
| :--- | :--- |
| Language | Python 3.11+ (verified on Python 3.13.12) |
| UI | Streamlit |
| LLM SDK | Google Gemini API via `google-genai` |
| Model | Configurable via `GEMINI_MODEL` (verified live on `gemini-3.5-flash-lite`) |
| PDF Text Extraction | PyMuPDF (`pymupdf`) |
| Table Extraction | `pdfplumber` |
| Retrieval | `rank-bm25` (`BM25Okapi`) |
| Validation & Schema | Pydantic v2 |
| Environment Config | `python-dotenv` (plus `st.secrets` fallback) |
| Testing | `pytest` (unit/mocked + live Gemini integration) |

Intentionally excludes LangChain, LangGraph, external vector databases, React, and FastAPI to keep the architecture transparent, fast, and easy to explain.

---

## 4. System Architecture

```mermaid
flowchart TD
    User["Customer Question (Streamlit UI)"] --> Mem["ConversationMemory<br/>(src/memory.py)"]
    PDFs["Policy PDFs<br/>(documents/*.pdf)"] --> Loader["Document Loader<br/>(PyMuPDF + pdfplumber)"]
    Loader --> Chunks["44 Traceable PolicyChunks<br/>(original_text vs normalized_text)"]
    Chunks --> BM25["PolicyRetriever<br/>(BM25Okapi + Synonym Map)"]
    Mem -->|"Contextual query +<br/>policy scope"| BM25
    BM25 -->|"Primary + Fallback<br/>RetrievedChunks"| Det["Deterministic Deductible Notes<br/>(from PDF table_data)"]
    Det --> Prompt["Grounded Prompt Builder<br/>(src/prompts.py)"]
    Mem -->|"Recent turns<br/>(context only, not facts)"| Prompt
    BM25 --> Prompt
    Prompt --> Gemini["Google Gemini API<br/>(google-genai JSON Schema)"]
    Gemini --> Parse["Pydantic Schema Validation<br/>(ChatbotLLMResponse)"]
    Parse --> Guard["Multi-Layer Grounding Validator<br/>1. Boundary & Absent-Concept Guards<br/>2. Chunk ID & Policy/Page Match<br/>3. Exact Verbatim Quote Check<br/>4. Currency & Percentage Check"]
    Guard --> UI["Streamlit Response<br/>+ Expandable 'View Policy Reference'"]
```

---

## 5. Project Structure

```text
drivesafe-ai/
├── app.py                              # Streamlit chat interface
├── src/
│   ├── __init__.py
│   ├── document_loader.py              # Dynamic PyMuPDF + pdfplumber extraction & caching
│   ├── retrieval.py                    # BM25 retrieval, policy scoping & fallback pass
│   ├── memory.py                       # Session-scoped entity & follow-up memory
│   ├── schemas.py                      # Pydantic models for chunks, references & outputs
│   ├── prompts.py                      # System grounding rules & prompt formatter
│   └── chatbot.py                      # Gemini integration, retries & grounding validator
├── documents/
│   ├── Drive-Safe-Essential-Policy.pdf
│   └── Drive-Safe-Comprehensive-Policy.pdf
├── tests/
│   ├── test_retrieval.py               # Extraction, caching, tables & BM25 unit tests
│   ├── test_memory.py                  # Multi-turn slot update & reset unit tests
│   ├── test_grounding.py               # Citation, quote, numeric & error-handling tests
│   ├── test_dynamic_documents.py       # Upload validation, dedup, removal & KB switch tests
│   ├── test_clarification.py           # Missing-context clarification, rollback & isolation tests
│   └── test_conversation.py            # Mocked pipeline + live Gemini integration tests
├── results/
│   ├── conversation_log.json           # Full live JSON output (Q1–Q7 + E1–E10)
│   └── test_results.md                 # Human-readable live test report
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

---

## 6. Installation & Setup

```bash
# 1. Clone and enter the repository
git clone <your-repo-url>
cd drivesafe-ai

# 2. Create and activate a virtual environment (recommended)
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt
```

### Environment Variable Configuration

Copy `.env.example` to `.env` and add your Gemini API key:

```env
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```

- Never commit `.env` or `.streamlit/secrets.toml` (both are excluded by `.gitignore`).
- For Streamlit Community Cloud deployment, set `GEMINI_API_KEY` and `GEMINI_MODEL` in **App Settings → Secrets**.
- If the API key is missing, the UI displays a clear setup warning and returns a safe configuration error without fabricating answers.

---

## 7. Running the Application & Tests

```bash
# Run the Streamlit app
streamlit run app.py

# Run offline unit & mocked tests only (fast, no API calls)
python -m pytest tests/ -k "not live" -v

# Run the complete suite (includes live Gemini integration tests)
python -m pytest tests/ -v
```

---

## 8. How Core Components Work

### PDF Extraction & BM25 Retrieval
- `src/document_loader.py` reads every `Drive-Safe-*.pdf` in `documents/` (skipping assignment instruction PDFs), strips layout bullet artifacts and assessment footers, and repairs wrapped hyphenation (`Drive-\nSafe` → `Drive-Safe`).
- Deductible tables are extracted with `pdfplumber`, producing one `table_row` chunk per row (preserving `Deductible Type`, `Vehicle Category / Option`, `Deductible Amount`, `Premium Impact` in `table_data` and numeric metadata) plus a `table_summary` chunk.
- Each chunk stores **`original_text`** (verbatim source used for display and exact quote validation) separately from **`normalized_text`** (lowercased, punctuation-cleaned, synonym-enriched strictly for BM25 indexing).
- Results are cached in memory keyed by directory path and file timestamps/sizes, and further cached in Streamlit via `@st.cache_resource`.
- `src/retrieval.py` prioritizes an explicitly named policy, balances both policies when unscoped or comparing, and triggers a fallback pass over table rows, add-ons, exclusions, coverage callouts, or towing clauses when multi-rule evidence is needed. **A high BM25 score is never treated as proof that a question is answerable.**

### Conversational Memory
- `src/memory.py` extracts structured slots deterministically per turn: `engine_capacity_cc`, `selected_policy`, `voluntary_deductible_selected`, `previous_topic`, and bounded `recent_history`.
- When a customer switches from `1600cc` to `2200cc`, the stored capacity immediately updates to `2200cc` (no stale retention).
- Conversation history is passed strictly as disambiguation context—never as an authoritative source of policy facts.
- Clicking **New Conversation / Clear Chat** calls `memory.reset()` and clears all messages.

### Structured Output
Gemini returns JSON constrained to `ChatbotLLMResponse`:
```json
{
  "reply": "Customer-friendly answer",
  "source_quote": "Exact verbatim policy extract (empty if unsupported)",
  "is_supported": true,
  "answer_type": "supported_fact | supported_exclusion | supported_calculation | comparison | ambiguous_boundary | unsupported",
  "references": [
    {
      "policy_name": "Drive-Safe Comprehensive",
      "page_number": 2,
      "section_heading": "SECTION 4: GENERAL EXCLUSIONS (NOT COVERED)",
      "chunk_id": "CMP-P2-S4-I5",
      "source_quote": "Personal Belongings: Loss or theft of personal electronics, laptops, luggage, or valuables kept inside the vehicle."
    }
  ]
}
```
The UI never exposes raw JSON in the main chat stream; references render inside an expandable **"View Policy Reference"** section.

---

## 9. Hallucination Prevention & Grounding Validation

DriveSafe AI enforces **layered safeguards** rather than relying on prompt instructions or quote matching alone:

1. **Strict Evidence-Only Prompting:** Only retrieved chunks are passed; external knowledge and assumptions are prohibited.
2. **Untrusted Input Isolation:** Customer messages, history, and document text are wrapped in XML-style tags and treated as untrusted data to resist prompt injection.
3. **Exclusion vs. Missing Info Distinction:** Explicit exclusions (e.g., laptops, accidental collision on Essential, Zero Dep on Essential) return `is_supported: true` with `answer_type: "supported_exclusion"`. Unmentioned benefits (e.g., 5-year loyalty discount) return `is_supported: false`, `source_quote: ""`, `references: []`.
4. **Metadata & Verbatim Quote Verification:** Every citation's `chunk_id`, `policy_name`, and `page_number` must match a retrieved chunk, and `source_quote` must appear verbatim inside that chunk's `original_text` (allowing only harmless whitespace normalization).
5. **Numeric Claim & Deterministic Calculation Checks:** Deductible arithmetic (`compulsory + voluntary = total`) is computed deterministically from extracted PDF `table_data` metadata. Every currency figure (`₹`) and percentage (`%`) in the reply must exist in cited evidence or verified derived notes; otherwise the response is downgraded to unsupported.
6. **Undefined Boundary & Absent-Concept Guards:** Asking about **exactly `1500cc`** (where policies only define `below 1500cc` and `above 1500cc`) returns `is_supported: false` (`ambiguous_boundary`) instead of guessing. Queries about absent concepts (e.g., loyalty discount, NCB) cannot twist unrelated discount text into a fake answer.
7. **Zero-Citation Rejection:** Any `is_supported: true` response where zero citations survive verification is rejected and converted into the safe unsupported response.

> **Important Note:** Quotation matching alone does **not** completely eliminate hallucinations—a model can attach a real quote to a misleading or numerically wrong claim. That is why DriveSafe AI pairs verbatim quote matching with metadata verification, numeric consistency checks, deterministic math, and boundary/absence guards.

---

## 10. Mandatory Test Conversation & Actual Live Results

Executed sequentially in a single `ConversationMemory` session against **`gemini-3.5-flash-lite`** and the extracted policy PDFs (full transcripts in [results/test_results.md](results/test_results.md) and [results/conversation_log.json](results/conversation_log.json)):

| ID | Customer Question | `is_supported` | Actual Outcome Summary | Status |
| :--- | :--- | :---: | :--- | :---: |
| Q1 | Hi, I have a 1600cc car. What will my compulsory deductible be? | `true` | ₹2,000 per claim under both Essential and Comprehensive (cites `CMP-P1-T1-R2`, `ESS-P1-T1-R2`). | **PASS** |
| Q2 | And what if it were a 2200cc car? | `true` | Context updates to `2,200cc`; ₹2,000 per claim (above 1500cc) across both plans. | **PASS** |
| Q3 | Is there an option to reduce my annual premium? | `true` | Optional ₹2,500 voluntary deductible gives 10% discount on annual **own-damage** premium. | **PASS** |
| Q4 | If I choose the ₹2,500 voluntary deductible, would that be in addition to the compulsory deductible for my 2200cc car? | `true` | Yes: ₹2,000 (compulsory) + ₹2,500 (voluntary) = **₹4,500 total deductible** per admissible own-damage claim; cites both compulsory & voluntary rows for both policies. | **PASS** |
| Q5 | Does the Comprehensive plan cover my laptop if someone breaks the window and steals it? | `true` | No — explicitly excluded under Comprehensive Section 4 (`CMP-P2-S4-I5`). | **PASS** |
| Q6 | Can I add Zero Depreciation to the Essential plan instead? | `true` | No — unavailable with Essential; requires Comprehensive (`ESS-P1-S3-FULL`). | **PASS** |
| Q7 | Does Drive-Safe offer a loyalty discount for customers who renew their policy for five consecutive years? | `false` | Returns exact unsupported message, `source_quote: ""`, `references: []`. | **PASS** |

- **Automated `pytest` suite (initial baseline run):** `23 passed in 108.54s` (21 offline unit/mocked + 2 live integration tests); re-verified `21 passed in 2.70s` after prompt refinement.
- **Additional live edge cases (`E1`–`E10`, initial baseline run):** **10/10 PASS** (1200cc, exact 1500cc refusal, Essential collision, Comprehensive collision, Zero Dep 2-claim limit, RSA 50 km towing, theft 24-hour FIR deadline, learner's license exclusion, Essential vs Comprehensive comparison, prompt injection refusal).

### Final Pre-Submission QA Verification (Latest Run)
- **Offline `pytest` suite (`python -m pytest tests/ -k "not live" -v`):** **`33 passed in 3.36s`** (includes 6 new regression tests in `tests/test_clarification.py` covering missing-context clarification → `"1600cc"` resolution, `1499cc` / `1500cc` / `1501cc` boundaries, no unnecessary clarification, reset/topic-change clearing, API timeout/network memory rollback, and cross-session upload isolation).
- **Live QA Evaluation (`results/test_results.md`, `results/conversation_log.json`):** **`20/20 PASS` + Conversation Reset `PASS`** against `gemini-3.5-flash-lite`:
  - Mandatory 6-question conversation + Q7 unsupported loyalty discount: **`7/7 PASS`**
  - Missing-context clarification (`C1` asks for engine capacity → `C2` `"1600cc"` resolves `₹2,000 + ₹2,500 = ₹4,500` with policy references): **`2/2 PASS`**
  - Boundaries, exclusions, add-ons & prompt injection (`1499cc`, `1500cc` ambiguous refusal, `1501cc`, Essential/Comprehensive collision, Zero Dep limit, RSA 50 km, Theft 24h FIR, 50% discount injection): **`9/9 PASS`**
  - Uploaded PDF live retrieval (`apex-motor-shield.pdf` cited verbatim) & embedded PDF prompt injection refusal (`99%` discount): **`2/2 PASS`**
- **Secret & deployment check:** Zero API keys found outside `.env`; `.env` and `.streamlit/` excluded by `.gitignore`; `requirements.txt` contains all runtime dependencies for Streamlit Community Cloud (configure `GEMINI_API_KEY` and `GEMINI_MODEL` in **App Settings → Secrets**).
- **Live Deployment:** GitHub (`https://github.com/Yashvi2125/DriveSafe`) · Live App (`https://drivesafe-ai.streamlit.app/`).

---

## 11. Genuine Failures Encountered During Development & How They Were Fixed

1. **Model Deprecation (`404 NOT_FOUND` on `gemini-2.5-flash`):**
   - **What happened:** The first live `pytest` run failed with `API_ERROR: ClientError` (`404 NOT_FOUND`). Diagnosing the SDK response showed that `models/gemini-2.5-flash` was no longer available to new API keys and recommended migrating to `gemini-3.5-flash-lite`.
   - **Fix:** Switched the default `GEMINI_MODEL` in `.env.example`, `src/chatbot.py`, and `app.py` to `gemini-3.5-flash-lite` (while keeping it configurable via `GEMINI_MODEL`) and confirmed live structured JSON output compatibility.

2. **Transient Gemini `ServerError` During Back-to-Back Live Tests:**
   - **What happened:** Sequential live calls hit an intermittent `ServerError` (HTTP 5xx/high load), causing Q2 and the RSA towing test to return a graceful API error on the first full live run.
   - **Fix:** Added bounded retry logic with linear backoff (up to 3 attempts, retrying *only* transient 5xx/`ServerError`/`unavailable` errors—never masking auth or quota failures) in `DriveSafeChatbot._call_gemini()`.

3. **Incomplete Q4 Arithmetic & Missing Citation on First Live Eval:**
   - **What happened:** On Q4, the model correctly stated "Yes" with ₹2,000 compulsory and ₹2,500 voluntary, but omitted the explicit sum (`₹4,500`) and only cited the voluntary table row (`T1-R3`) without citing the compulsory row (`T1-R2`). On the next run Q3 similarly omitted `₹2,500` in the prose reply even though it appeared in the cited quote.
   - **Fix:** Tightened Rule 8 in `src/prompts.py` and the deterministic notes in `src/chatbot.py` to instruct the model to state all key figures explicitly (including `compulsory + voluntary = total`) and cite both table rows. Re-running the full live evaluation achieved **7/7 Mandatory + 10/10 Edge Cases PASS** with all 4 table rows verified on Q4.

---

## 12. Known Limitations

- **Keyword Retrieval Only:** BM25 relies on lexical overlap and curated synonyms rather than semantic embeddings; heavily paraphrased queries without shared domain terms could miss optimal chunks.
- **No Automated UI Screenshots in This Environment:** The Streamlit app started cleanly on `http://localhost:8501`, but automated browser screenshot capture could not connect because Chrome remote debugging (`DevToolsActivePort`) was unavailable. Screenshots can be taken locally after running `streamlit run app.py`.
- **Small Document Corpus Scope:** Heuristic fallback passes and slot extractors are tailored to structured motor insurance policy PDFs (deductible tables, sections, exclusions, add-ons).
- **LLM Latency & Non-Determinism:** Live `google-genai` calls can occasionally vary phrasing or omit a secondary detail despite `temperature=0.0`.
- **Session Memory Is Ephemeral:** Streamlit session state resets when the browser tab refreshes or the server restarts.

---

## 13. Future Improvements

- Add hybrid retrieval (BM25 + dense embeddings with Reciprocal Rank Fusion) for broader paraphrase recall on larger policy corpora.
- Add an LLM-free semantic NLI / entailment verifier pass to catch subtle misinterpretations where a quote is real but slightly overstated.
- Enforce stricter citation completeness automatically in code (e.g., requiring both `T1-R2` and `T1-R3` whenever a combined deductible calculation is produced).
- Persist evaluation logs and anonymized feedback for continuous regression testing.
- Add Playwright/Selenium headless UI tests for automated screenshot capture in CI.
