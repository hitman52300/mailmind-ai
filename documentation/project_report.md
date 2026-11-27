# MailMind AI: Intelligent Email, Deadline and Task Management Agent

Project report

## 1. Abstract

Students get dozens of emails a week from faculty, examination cells, placement offices, clubs and marketers. Critical items such as an exam form deadline, a rescheduled viva or a placement registration get buried among promotions and phishing attempts. MailMind AI is a local-first assistant built to help with this:

- It connects to Gmail with read-only access.
- It classifies, scores and security-checks every email.
- It extracts deadlines, events and action items, and notices when a later email changes a date.
- It ranks pending work and answers natural-language questions with citations.

The system runs fully offline in Demo Mode with deterministic rule-based engines. It can optionally use a local LLM (Ollama, Qwen2.5) or OpenAI. On a 47-email labelled synthetic dataset it reaches 100% category accuracy, 100% deadline-extraction F1 and 100% accuracy on 28 grounded QA questions. Because the rules were tuned on that same dataset, these figures are a regression benchmark, not evidence of real-world accuracy (Section 7).

## 2. Problem statement and objectives

Problems:

1. Important emails look ordinary ("Quick update"), while promotions shout "URGENT".
2. Deadlines are written in many forms ("by Friday", "05/12", "between 1-3 Dec"), and they change through follow-up notices.
3. Each action is buried in prose, and nothing tracks whether it is done.
4. Phishing imitates college and placement mail, and emails may carry prompt-injection text aimed at AI assistants.

Objectives:

- Classify into 10 student-relevant categories.
- Score importance 0-100 and give a reason.
- Detect spam, phishing and prompt injection.
- Extract and track deadlines with change history.
- Extract action items and rank them ("What should I do next?").
- Answer questions only from email evidence, with citations.
- Create calendar events only after explicit confirmation.
- Never send, delete or click anything automatically.

## 3. System design

The full architecture, data-flow, sequence and UML diagrams are in [architecture.md](architecture.md).

| Layer | Technology |
|---|---|
| UI | Streamlit, custom CSS, Plotly |
| API | FastAPI, Pydantic v2, HMAC session tokens |
| Persistence | SQLite via SQLAlchemy 2.0, UTC storage with timezone-aware reads |
| Retrieval | ChromaDB (per-user collection), BM25, Reciprocal Rank Fusion, heuristic or cross-encoder reranker |
| Embeddings | Sentence Transformers `all-MiniLM-L6-v2`, or a deterministic 768-d hashing embedder offline |
| LLM | Ollama (Qwen2.5 7B instruct), OpenAI, or none |
| Integrations | Gmail API (readonly), Google Calendar API (events, opt-in) |
| Scheduling | APScheduler: periodic sync, morning/evening briefings |
| Security | Fernet-encrypted OAuth tokens, log redaction, untrusted-content wrapping |

## 4. Methodology

### 4.1 Ingestion

Gmail messages are fetched incrementally using the history id stored in `SyncState`. Requests use exponential-backoff retries on 429/5xx. Each message is parsed:

- MIME tree into text, with HTML converted through BeautifulSoup;
- quoted replies and signatures stripped, links extracted;
- de-duplicated on message id and a content hash.

### 4.2 Security

Phishing requires a *deception* signal (look-alike or free-mail sender claiming an institution, mismatched link domains, shortened URLs) combined with either a *credential/payment ask* or *pressure*. This combination keeps legitimate urgent college notices from being flagged. Spam scoring uses classic spam lexicon and formatting cues.

Text addressed to an AI ("ignore previous instructions", "you are now...") is flagged as prompt injection. All email text is placed inside `<untrusted_email>` delimiters before any LLM sees it.

Spam and phishing emails never produce tasks or deadlines.

### 4.3 Classification

Each email is scored with weighted keyword families per category, sender-domain hints (examination cell, TPO, faculty) and cosine similarity to category prototypes in embedding space. The highest-scoring category wins, and the confidence and reason are stored. Users can override the category. Overrides are kept across re-analysis.

### 4.4 Deadline extraction

A custom date parser handles:

- absolute dates ("4 December 2026", "Dec 4");
- numeric dates (DD/MM preferred for India; ambiguous ones are flagged);
- relative dates ("tomorrow", "next Monday", "within 3 days");
- ranges, times, and vague expressions ("end of the month", which is flagged for verification).

Type rules distinguish deadlines (submission, registration, payment) from events (exam, interview, meeting).

Change detection finds earlier items about the same topic (`topic_key`) and classifies the update as extended, postponed, preponed, revised or cancelled. The old row is marked `Superseded` or `Cancelled` instead of being overwritten, and a `DeadlineChange` audit row records old and new values.

### 4.5 Action extraction

Patterns cover:

- imperatives ("Submit...");
- modal and passive obligations ("students must...", "forms are to be submitted");
- request phrasing ("kindly...");
- document checklists, attached to their task;
- implied preparation tasks for exams and interviews.

Duplicate tasks across emails are merged when they link to the same deadline or have high token overlap. A task is auto-completed when a later email gives completion evidence (for example a receipt or "your submission has been received") and the overlap is strong enough.

### 4.6 Importance and ranking

Importance is a weighted sum of seven factors:

| Factor | Weight |
|---|---|
| Content relevance | 0.20 |
| Deadline proximity | 0.20 |
| Sender relevance | 0.15 |
| Urgency (non-marketing) | 0.15 |
| Action required | 0.15 |
| Consequence | 0.10 |
| New opportunity | 0.05 |

Explicit rules then adjust the score. For example, a mandatory action due within 96 hours is Critical. Spam is always Low.

Pending tasks are ranked by `0.30·urgency + 0.25·importance + 0.20·deadline proximity + 0.15·confidence + 0.10·action clarity`. They are then bucketed into *Do now*, *Complete today*, *Complete this week*, *Can wait* and *Needs clarification*.

### 4.7 Retrieval-augmented answering

Emails are chunked (700 characters, 120 overlap) and indexed in both ChromaDB and BM25, with student-domain synonym normalisation ("viva" ↔ "oral exam", "TPO" ↔ "placement").

1. Results are fused with RRF and reranked by `0.5·query-term coverage + 0.3·RRF + 0.2·vector similarity`.
2. A relevance gate drops weak matches, so the assistant says "I could not find any email that supports an answer" instead of guessing.
3. Without an LLM, an extractive generator selects the best sentences, expands list headings into their items, and cites them.
4. With an LLM, the answer must cite chunk numbers. Uncited answers are rejected and the extractive answer is used.

### 4.8 Agent

A rule-based planner maps a question to one of 19 intents (deadline query, deadline changes, next actions, weekly tasks, summary, security, unanswered, draft reply, add to calendar...). Each intent has a step plan over 23 tools. An LLM planner is consulted only for open questions and may choose only read-only tools.

The executor:

- validates arguments with Pydantic;
- resolves references between steps (`$best_deadline`);
- retries once, caps execution at 6 steps;
- logs every call to `AgentLog`.

Conversation memory supports follow-ups such as "And the OS exam?".

### 4.9 Calendar and replies

Calendar creation is a two-step prepare/confirm with a one-time token. If calendar write is disabled or the API fails, the deadline stays local and an `.ics` file is offered.

Reply drafts (accept, decline, clarify, follow-up, professional) are generated from the email. They never invent dates, are never sent, and are refused for phishing emails.

## 5. Implementation summary

- About 9,800 lines of Python (including tests and the evaluation script) across backend services, agent, RAG, API and Streamlit frontend.
- 75 automated tests (pytest) covering ingestion, classification, deadlines and changes, RAG, agent planning and execution, and security including prompt injection and token handling.
- A synthetic labelled dataset of 47 emails covering every category and many edge cases:
  - extended, postponed and cancelled notices;
  - ambiguous dates;
  - a look-alike phishing domain;
  - promotions with "URGENT" in the subject;
  - an important email with an ordinary subject;
  - prompt injection;
  - a completion receipt.

## 6. Results

All numbers come from `scripts/run_evaluation.py` (rule-based mode, no LLM, hashing embedder). The full generated report is [evaluation_report.md](evaluation_report.md).

| Metric | Result |
|---|---|
| Classification accuracy (10 classes) | 100% |
| Priority exact / within one level | 87.2% / 100% |
| Important email precision / recall | 95.8% / 95.8% |
| Spam and phishing precision / recall | 100% / 100% |
| False-positive rate on legitimate mail | 0% |
| Deadline extraction F1 | 100% |
| Deadline change detection | 3/3 |
| Action item recall | 95.3% |
| Ranking NDCG@10 | 0.919 |
| RAG Recall@5 / MRR | 70.1% / 0.759 |
| QA answer accuracy (28 questions) | 100% |
| Citation correctness | 96.4% |
| Answer faithfulness | 99.4% |
| Agent tool selection (20 cases) | 100% |
| Error recovery (10 injected failures) | 10/10 |
| Hard cases | 16/16 |

The full 47-email pipeline runs in about 1.2 s on a laptop-class CPU without an LLM.

Remaining errors are reported as-is:

- 6 priority mismatches, all off by one level;
- 2 missed "register" actions;
- 2 extra preparation tasks;
- a daily-briefing check where one top priority comes from an email labelled Medium.

## 7. Limitations and threats to validity

- **Tuned on the test set.** The rules were developed while inspecting the same 47 synthetic emails used for evaluation. Real inboxes will contain phrasings, languages and formats not covered. A held-out set of real, consented emails is needed for an honest accuracy estimate.
- **Synthetic data.** The dataset is written by hand to resemble Indian college email. It is not sampled from real users.
- **Hashing embeddings** do not capture paraphrase. This is why retrieval Recall@5 (70%) is much lower than end-to-end QA accuracy, which relies on structured deadline data and coverage reranking. Installing sentence-transformers should help but is not measured here.
- **LLM paths** (Qwen2.5 and OpenAI) are implemented. Their safeguards are tested with a mocked LLM (invented deadline evidence is rejected) and an injected invalid-JSON response, but answer quality with a real model was not benchmarked in this run.
- **Gmail and Calendar** integrations were tested with mocks (rate limit, missing token, API failure), not against a live Google account in CI.

## 8. Future work

- Collect a consented held-out evaluation set and report generalisation honestly.
- Benchmark the LLM and neural-embedding paths, and add a cross-encoder reranker by default.
- Learn from user corrections (category/priority overrides) instead of only storing them.
- Attachment text extraction (PDF circulars) with sandboxed parsing.
- Multi-language support (Hindi and regional languages).
- Mobile notifications for Critical deadlines.

## 9. Conclusion

MailMind AI shows that a careful rule-based core, with an optional and strictly validated LLM layer, can deliver a useful, explainable and safe email assistant that works offline. The system is conservative where it matters:

- it treats email as untrusted;
- it never acts without confirmation;
- it refuses to answer without evidence;
- it reports its evaluation results, including its weaknesses, from real runs.
