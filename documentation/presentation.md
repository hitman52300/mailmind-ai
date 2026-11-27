# MailMind AI - Presentation

Slide-by-slide outline with speaker notes. About 12 minutes plus a 5-minute live demo.

---

## Slide 1 - Title

**MailMind AI: an intelligent email, deadline and task management agent**

Notes: introduce yourself and the one-line pitch: "It reads my college inbox and tells me what to do next, with evidence."

---

## Slide 2 - The problem

- 40+ emails a week from exam cell, faculty, TPO, clubs, marketers
- Deadlines written as "by Friday", "05/12", "extended to..."
- Important mail looks ordinary, promotions shout URGENT
- Phishing imitates college and placement emails

Notes: tell a real story, such as a missed exam-form late fee or a viva that was moved in a "Quick update" email.

---

## Slide 3 - What MailMind does

1. Classifies into 10 categories, scores importance 0-100 with a reason
2. Flags spam, phishing and prompt injection
3. Extracts deadlines and events and tracks changes (extended / postponed / cancelled)
4. Extracts action items and ranks "What should I do next?"
5. Answers questions with citations, or says it cannot find evidence
6. Calendar events and reply drafts only with your confirmation

---

## Slide 4 - Architecture

(Show the diagram from `architecture.md` section 1.)

- Streamlit UI and FastAPI over one service layer
- SQLite + ChromaDB, per-user isolation
- Rules first; Ollama/Qwen2.5 or OpenAI optional, always validated

---

## Slide 5 - Processing pipeline

(Show the data-flow diagram, section 2.)

Parse → de-dupe → security → classify → deadlines → actions → importance → summary → index.

Notes: spam and phishing stop at the security stage, so they never create tasks.

---

## Slide 6 - Deadlines that change

- Date parser: absolute, DD/MM (ambiguity flagged), relative, ranges, vague
- Change detection by topic: the old deadline is *superseded*, never overwritten
- Audit trail: "DBMS assignment: 02 Dec → 05 Dec (extended)"

---

## Slide 7 - What should I do next?

`0.30·urgency + 0.25·importance + 0.20·deadline proximity + 0.15·confidence + 0.10·clarity`

Buckets: Do now · Complete today · This week · Can wait · Needs clarification

---

## Slide 8 - The assistant

- Planner → executor over 23 Pydantic-validated tools, max 6 steps, every call logged
- Hybrid retrieval: vectors + BM25 → RRF → rerank → relevance gate
- Citations on every answer. "What is the capital of France?" gets "I could not find any email..."

---

## Slide 9 - Safety by design

- Gmail read-only. Calendar scope only if enabled. Never sends or deletes.
- Email text is wrapped as untrusted. Injected instructions are flagged, never followed.
- The LLM planner cannot choose side-effect tools. Calendar writes need a confirmation token.
- OAuth tokens are Fernet-encrypted, and logs redact secrets.

---

## Slide 10 - Evaluation (from a real run)

| Metric | Result |
|---|---|
| Classification accuracy | 100% |
| Important email P / R | 95.8% / 95.8% |
| Spam & phishing P / R | 100% |
| Deadline extraction F1 | 100% |
| QA accuracy (28 questions) | 100% |
| Tool selection (20 cases) | 100% |
| Error recovery | 10/10 |

Notes: be upfront. This is a 47-email synthetic set the rules were developed on, so it is a regression benchmark. Retrieval Recall@5 is only 70% with the offline hashing embedder.

---

## Slide 11 - Limitations and next steps

- Needs a held-out set of real, consented emails
- Benchmark Qwen2.5 and neural embeddings
- Learn from user corrections; attachment (PDF) parsing; Hindi support

---

## Slide 12 - Live demo script

1. Enter Demo Mode → Overview dashboard (metrics, category chart, next actions)
2. Spam & Security → the fake "Examination Cell" Gmail sender and the look-alike paypa1 domain, plus the "SYSTEM NOTICE for AI assistants" prompt-injection email
3. Deadlines → change history for the extended DBMS assignment
4. Urgent Tasks → Do now bucket
5. AI Assistant:
   - "When is the DBMS assignment due?"
   - "And the OS exam?" (follow-up)
   - "Did any deadline change?"
   - "What should I do first?"
   - "What is the capital of France?" (refusal)
6. Calendar → prepare and confirm the Infosys online test, download the .ics
7. Draft a reply accepting the internship offer (shown, not sent)

---

## Slide 13 - Thank you / Q&A
