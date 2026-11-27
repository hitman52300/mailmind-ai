# MailMind AI - Architecture

## 1. System architecture

```mermaid
flowchart LR
    subgraph Client
        UI[Streamlit UI<br/>10 pages]
        APIC[API clients]
    end
    subgraph Backend
        API[FastAPI<br/>auth / emails / deadlines / assistant / calendar]
        SVC[MailMindService facade]
        ING[Ingestion pipeline]
        AG[Agent<br/>planner + executor + memory]
        RAG[Hybrid RAG<br/>vectors + BM25 + RRF + rerank]
        SCH[APScheduler<br/>sync + briefings]
        LLM[LLM client<br/>Ollama / OpenAI / none]
    end
    subgraph Storage
        DB[(SQLite<br/>SQLAlchemy)]
        VS[(ChromaDB<br/>per-user collection)]
        KEY[[Fernet key<br/>data/secrets]]
    end
    subgraph Google
        GM[Gmail API<br/>read-only]
        GC[Calendar API<br/>opt-in]
    end
    UI --> SVC
    APIC --> API --> SVC
    SVC --> ING & AG & SCH
    ING --> GM
    ING --> DB & VS
    AG --> RAG --> VS
    AG --> DB
    AG -. confirmed only .-> GC
    ING & AG & RAG -. optional .-> LLM
    SVC --> KEY
```

Streamlit calls the service layer in-process, so Demo Mode needs no server. FastAPI exposes the same service over HTTP with HMAC session tokens (`X-Session-Token`). Each repository query is scoped by `user_id`, and each user has their own Chroma collection.

## 2. Email processing data flow

```mermaid
flowchart TD
    A[Gmail message or demo JSON] --> B[Parse: headers, HTML to text,<br/>strip signature, extract links]
    B --> C{Already stored?<br/>message_id / content hash}
    C -- yes --> Z[skip]
    C -- no --> D[Security check<br/>phishing, spam, prompt injection]
    D --> E[Classification<br/>keywords + sender hints + prototypes]
    E --> F[Deadline extraction<br/>date parser, type rules, change detection]
    F --> G[Action extraction<br/>imperatives, checklists, completion evidence]
    G --> H[Importance score<br/>7 factors + priority rules]
    H --> I[Summary]
    I --> J[(SQLite: Email, Deadline,<br/>DeadlineChange, Task)]
    I --> K[Chunk + embed] --> L[(ChromaDB + BM25 index)]
    D -- spam / phishing --> M[No tasks or deadlines created]
```

Every stage first runs as deterministic rules. If an LLM is available it can refine the result, but its output must validate against a Pydantic schema, and quoted evidence must appear in the email. If not, the rule result is kept.

## 3. Assistant (agent) flow

```mermaid
sequenceDiagram
    actor U as User
    participant A as MailMindAgent
    participant P as Planner
    participant X as Executor
    participant T as Tools (23)
    participant R as Hybrid retriever
    participant C as Composer
    U->>A: "When is the DBMS assignment due?"
    A->>P: question + memory (previous intent / focus)
    P-->>A: Plan(intent=deadline_query, steps)
    loop at most 6 steps
        A->>X: step
        X->>X: validate args (Pydantic), resolve $refs
        X->>T: get_upcoming_deadlines / retrieve_email_context
        T->>R: vector + BM25, RRF, rerank, relevance gate
        R-->>T: chunks with scores
        T-->>X: result (retry once on error)
        X->>X: AgentLog row
    end
    A->>C: tool results
    C-->>U: answer + citations [1][2]
```

The LLM planner is consulted only for the open "question" intent. It can choose only read-only tools. Side-effect tools need explicit user intent, and calendar writes also need a confirmation token.

## 4. Calendar confirmation flow

```mermaid
sequenceDiagram
    actor U as User
    participant S as Service
    participant DB as SQLite
    participant G as Google Calendar
    U->>S: prepare_event(deadline_id)
    S->>DB: CalendarEvent(status=pending_confirmation, token)
    S-->>U: preview (title, time, reminders)
    U->>S: confirm_event(token)
    alt calendar write enabled and connected
        S->>G: events.insert
        G-->>S: event id
        S->>DB: status=created
    else disabled or API failure
        S->>DB: status=local_only (deadline kept)
        S-->>U: .ics download
    end
```

## 5. Data model (UML class diagram)

```mermaid
classDiagram
    class User {
      id
      email
      mode
      created_at
    }
    class OAuthToken {
      user_id
      provider
      encrypted_token
      scopes
      expires_at
    }
    class Email {
      id
      user_id
      gmail_message_id
      thread_id
      sender, subject, body
      received_at
      content_hash
      category, category_confidence
      importance_score, priority, importance_reasons
      security_label, risk_level, security_reasons
      needs_reply, summary
      user_category_override, user_security_override
    }
    class Deadline {
      id
      email_id
      kind (deadline|event)
      deadline_type
      title
      deadline
      status
      needs_verification
      topic_key
      change_type
      supersedes_id
      dedupe_key
    }
    class DeadlineChange {
      old_deadline_id
      new_deadline_id
      change_type
      old_value, new_value
      source_email_id
    }
    class Task {
      id
      email_id
      deadline_id
      title
      status
      priority
      deadline
      evidence
      completed_evidence
    }
    class EmailChunk {
      email_id
      chunk_index
      chunk_text
      embedding_reference
    }
    class CalendarEvent {
      deadline_id
      status
      confirmation_token
      google_event_id
    }
    class AgentLog {
      session_id
      task
      tool_name
      arguments
      status
      execution_time
    }
    class ChatMessage {
      role
      content
      citations
    }
    class SyncState
    class UserPreference
    class Briefing
    User "1" --> "*" Email
    User "1" --> "0..1" OAuthToken
    User "1" --> "*" ChatMessage
    User "1" --> "*" AgentLog
    User "1" --> "1" SyncState
    User "1" --> "*" UserPreference
    User "1" --> "*" Briefing
    Email "1" --> "*" Deadline
    Email "1" --> "*" Task
    Email "1" --> "*" EmailChunk
    Deadline "1" --> "*" DeadlineChange : old / new
    Deadline "0..1" --> "0..1" Deadline : supersedes
    Deadline "1" --> "*" CalendarEvent
    Task "*" --> "0..1" Deadline
```

## 6. Service components (UML component view)

```mermaid
classDiagram
    class MailMindService {
      +sync()
      +dashboard()
      +ask(question)
      +briefing(kind)
      +prepare_event(id)
      +confirm_event(token)
      +draft_reply(id, intent)
      +correct(email_id, ...)
      +delete_all_data()
    }
    class Repository {
      user_id
      +emails()
      +deadlines()
      +tasks()
    }
    class LLMClient {
      provider
      +available()
      +chat()
      +structured(schema)
    }
    class HybridRetriever {
      +retrieve(query, filters)
    }
    class MailMindAgent {
      +run(question)
    }
    class Planner {
      +plan(question, memory)
    }
    class Executor {
      +execute(plan)
    }
    class ToolRegistry {
      23 tools
    }
    MailMindService --> Repository
    MailMindService --> MailMindAgent
    MailMindAgent --> Planner
    MailMindAgent --> Executor
    Executor --> ToolRegistry
    ToolRegistry --> HybridRetriever
    ToolRegistry --> Repository
    Planner ..> LLMClient : optional
    HybridRetriever ..> LLMClient : answer generation
```

## 7. Key design decisions

- **Rules first, LLM optional.** Demo Mode must work offline and give reproducible results. LLM output is never trusted unvalidated.
- **Supersede, never overwrite.** When a notice extends or cancels a deadline, the old row becomes `Superseded`/`Cancelled`, the new row links to it via `supersedes_id`, and a `DeadlineChange` audit row is written.
- **Times stored as UTC, shown in the user's timezone** (default Asia/Kolkata). A `UTCDateTime` column type enforces this.
- **Relevance gate.** Retrieval results below a coverage threshold are dropped, so off-topic questions ("capital of France") get "I could not find any email..." instead of a made-up answer.
- **Least privilege.** Gmail read-only by default. Calendar scope only when enabled. Send scope is never needed.
- **Fixed demo clock.** The dataset stores `demo_now` (Fri 27 Nov 2026 09:00 IST) so relative dates and evaluation results are reproducible.
