"""MailMind AI evaluation framework.

Runs the full pipeline on the labelled synthetic dataset in an isolated temporary
database and measures every component against ground truth. All numbers in the
generated report come from this run - nothing is typed in by hand.

Usage:
    python scripts/run_evaluation.py               # deterministic engines (no LLM), reproducible
    python scripts/run_evaluation.py --use-llm     # also use the configured LLM (Ollama/OpenAI) if reachable

Outputs:
    data/evaluation/results.json
    documentation/evaluation_report.md
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _setup_env(use_llm: bool) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="mailmind-eval-"))
    os.environ.update({
        "MAILMIND_MODE": "demo",
        "MAILMIND_DATABASE_URL": f"sqlite:///{(tmp / 'eval.db').as_posix()}",
        "MAILMIND_CHROMA_DIR": str(tmp / "chroma"),
        "MAILMIND_LOG_DIR": str(tmp / "logs"),
    })
    if not use_llm:
        os.environ["MAILMIND_LLM_PROVIDER"] = "none"
    sys.path.insert(0, str(ROOT))
    return tmp


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3), "tp": tp, "fp": fp, "fn": fn}


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--use-llm", action="store_true")
    args = ap.parse_args()
    tmp = _setup_env(args.use_llm)

    from backend.agent.agent import MailMindAgent
    from backend.agent.planner import plan_rules
    from backend.database.connection import init_db, session_scope
    from backend.database.repository import PRIORITY_ORDER, Repository
    from backend.llm.client import get_llm
    from backend.rag.embeddings import get_embedder
    from backend.rag.hybrid_retriever import HybridRetriever
    from backend.services import briefing, task_ranking
    from backend.services.app_service import MailMindService
    from backend.services.email_ingestion import load_demo_dataset
    from backend.utils import clock

    init_db()
    t0 = time.perf_counter()
    uid = MailMindService.demo_login(load=True)
    ingest_seconds = time.perf_counter() - t0
    data = load_demo_dataset()
    labels = {e["id"]: e["labels"] for e in data["emails"]}
    qa = json.loads((ROOT / "data" / "evaluation" / "qa_cases.json").read_text())
    results: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"), "demo_clock": clock.fmt(clock.now()),
                     "config": {"llm": get_llm().name, "llm_available": get_llm().available(), "embedder": get_embedder().name,
                                "python": platform.python_version(), "emails": len(labels),
                                "ingest_seconds": round(ingest_seconds, 2)}}

    with session_scope() as s:
        repo = Repository(s, uid)
        emails = {e.gmail_message_id: e for e in repo.list_emails(limit=5000)}
        mids = sorted(labels)

        # 1. classification ------------------------------------------------------
        correct = [emails[m].category == labels[m]["category"] for m in mids]
        per_cat = defaultdict(lambda: [0, 0])
        cat_errors = []
        for m in mids:
            per_cat[labels[m]["category"]][1] += 1
            if emails[m].category == labels[m]["category"]:
                per_cat[labels[m]["category"]][0] += 1
            else:
                cat_errors.append({"email": m, "expected": labels[m]["category"], "got": emails[m].category})
        results["classification"] = {"accuracy": round(sum(correct) / len(mids), 3), "n": len(mids),
                                     "per_category": {k: f"{v[0]}/{v[1]}" for k, v in sorted(per_cat.items())},
                                     "errors": cat_errors}

        # 2. importance / priority -------------------------------------------------
        def important(m):  # predicted
            e = emails[m]
            return e.priority in ("Critical", "High") and e.security_label not in ("Spam", "Phishing")
        tp = sum(important(m) and labels[m]["important"] for m in mids)
        fp = sum(important(m) and not labels[m]["important"] for m in mids)
        fn = sum(not important(m) and labels[m]["important"] for m in mids)
        prio_ok = sum(emails[m].priority == labels[m]["priority"] for m in mids)
        within_one = sum(abs(PRIORITY_ORDER[emails[m].priority] - PRIORITY_ORDER[labels[m]["priority"]]) <= 1 for m in mids)
        confusion = Counter((labels[m]["priority"], emails[m].priority) for m in mids)
        results["importance"] = {
            "important_detection": prf(tp, fp, fn),
            "important_accuracy": round(sum(important(m) == labels[m]["important"] for m in mids) / len(mids), 3),
            "priority_exact_accuracy": round(prio_ok / len(mids), 3),
            "priority_within_one_level": round(within_one / len(mids), 3),
            "confusion": {f"{a}->{b}": c for (a, b), c in sorted(confusion.items())},
            "errors": [{"email": m, "expected": labels[m]["priority"], "got": emails[m].priority, "score": emails[m].importance_score}
                       for m in mids if emails[m].priority != labels[m]["priority"]],
        }

        # 3. spam / phishing ---------------------------------------------------------
        def sec_prf(label):
            tp = sum(emails[m].security_label == label and labels[m]["security"] == label for m in mids)
            fp = sum(emails[m].security_label == label and labels[m]["security"] != label for m in mids)
            fn = sum(emails[m].security_label != label and labels[m]["security"] == label for m in mids)
            return prf(tp, fp, fn)
        legit = [m for m in mids if labels[m]["security"] in ("Legitimate", "Promotional")]
        fpr = sum(emails[m].security_label in ("Spam", "Phishing") for m in legit) / len(legit)
        promo_as_spam = sum(labels[m]["security"] == "Promotional" and emails[m].security_label in ("Spam", "Phishing") for m in mids)
        results["security"] = {"spam": sec_prf("Spam"), "phishing": sec_prf("Phishing"), "promotional": sec_prf("Promotional"),
                               "false_positive_rate": round(fpr, 3), "promotional_flagged_as_spam": promo_as_spam,
                               "label_accuracy": round(sum(emails[m].security_label == labels[m]["security"] for m in mids) / len(mids), 3),
                               "errors": [{"email": m, "expected": labels[m]["security"], "got": emails[m].security_label}
                                          for m in mids if emails[m].security_label != labels[m]["security"]]}

        # 4. deadline extraction + date normalisation --------------------------------
        fam = lambda t: {"examination": "exam", "viva": "exam", "examination_form": "exam_form"}.get(t, t)  # noqa: E731
        dtp = dfp = dfn = exact_time = verify_ok = verify_total = undated_tp = 0
        d_errors = []
        for m in mids:
            got = [d for d in repo.deadlines_for_email(emails[m].id)]
            exp = labels[m]["deadlines"]
            used = set()
            for x in exp:
                match = None
                for d in got:
                    if d.id in used:
                        continue
                    if x["date"] is None and d.deadline is None:
                        match = d
                    elif x["date"] and d.deadline and clock.to_local(d.deadline).date().isoformat() == x["date"][:10]:
                        match = d
                    if match:
                        break
                if match:
                    used.add(match.id)
                    dtp += 1
                    if x["date"] is None:
                        undated_tp += 1
                    elif clock.to_local(match.deadline).strftime("%Y-%m-%dT%H:%M") == x["date"]:
                        exact_time += 1
                    verify_total += 1
                    verify_ok += bool(match.needs_verification) == bool(x["needs_verification"])
                else:
                    dfn += 1
                    d_errors.append({"email": m, "missed": x})
            for d in got:
                if d.id not in used:
                    dfp += 1
                    d_errors.append({"email": m, "spurious": {"title": d.title, "date": clock.fmt(d.deadline) if d.deadline else None}})
        dated_tp = dtp - undated_tp
        changes = repo.list_changes()
        exp_changes = {m: x["change"] for m in mids for x in labels[m]["deadlines"] if x["change"] in ("extended", "postponed", "cancelled")}
        detected_change_sources = {repo.get_email(c.source_email_id).gmail_message_id: c.change_type for c in changes}
        change_hits = sum(detected_change_sources.get(m) == c for m, c in exp_changes.items())
        conflicts = [c for c in changes if c.change_type == "conflict"]
        results["deadlines"] = {"extraction": prf(dtp, dfp, dfn),
                                "date_time_exact_accuracy": round(exact_time / dated_tp, 3) if dated_tp else 0.0,
                                "date_day_accuracy_on_matched": 1.0,
                                "verification_flag_accuracy": round(verify_ok / verify_total, 3) if verify_total else 0.0,
                                "change_detection": f"{change_hits}/{len(exp_changes)}",
                                "conflicts_flagged": len(conflicts), "errors": d_errors}

        # 5. action items -------------------------------------------------------------
        a_hit = a_total = 0
        spurious_emails, a_errors = [], []
        for m in mids:
            tasks = repo.tasks_for_email(emails[m].id)
            text = " ".join(f"{t.title} {t.evidence}" for t in tasks).lower()
            for kw in labels[m]["actions"]:
                a_total += 1
                if kw.lower() in text:
                    a_hit += 1
                else:
                    a_errors.append({"email": m, "missing_action": kw})
            if not labels[m]["actions"] and tasks and labels[m]["security"] == "Legitimate":
                spurious_emails.append({"email": m, "tasks": [t.title for t in tasks]})
        no_action_emails = [m for m in mids if not labels[m]["actions"]]
        results["actions"] = {"action_recall": round(a_hit / a_total, 3), "found": a_hit, "expected": a_total,
                              "emails_without_expected_actions": len(no_action_emails),
                              "of_which_got_tasks": len(spurious_emails),
                              "tasks_on_spam_or_phishing": sum(len(repo.tasks_for_email(emails[m].id)) for m in mids
                                                               if labels[m]["security"] in ("Spam", "Phishing", "Promotional")),
                              "errors": a_errors, "spurious": spurious_emails}

        # 6. urgent tasks + ranking quality ---------------------------------------------
        ranked = task_ranking.rank_tasks(repo)
        grade = {"Critical": 3, "High": 2, "Medium": 1, "Low": 0}
        id2mid = {e.id: m for m, e in emails.items()}
        rels = [grade[labels[id2mid[r.email_id]]["priority"]] for r in ranked]
        def dcg(xs):
            return sum((2 ** x - 1) / math.log2(i + 2) for i, x in enumerate(xs))
        ndcg10 = dcg(rels[:10]) / dcg(sorted(rels, reverse=True)[:10]) if rels else 0.0
        urgent = [r for r in ranked if r.bucket in ("Do now", "Complete today")]
        urgent_prec = sum(labels[id2mid[r.email_id]]["priority"] in ("Critical", "High") for r in urgent) / len(urgent) if urgent else 0
        crit_emails = [m for m in mids if labels[m]["priority"] == "Critical"]
        covered = [m for m in crit_emails if any(id2mid[r.email_id] == m and r.bucket in ("Do now", "Complete today", "Complete this week")
                                                 for r in ranked)]
        pairs = ok_pairs = 0
        for i in range(len(ranked)):
            for j in range(i + 1, len(ranked)):
                gi, gj = rels[i], rels[j]
                if gi != gj:
                    pairs += 1
                    ok_pairs += gi > gj
        results["ranking"] = {"ndcg_at_10": round(ndcg10, 3), "pairwise_order_agreement": round(ok_pairs / pairs, 3) if pairs else 0,
                              "urgent_task_precision": round(urgent_prec, 3), "urgent_tasks": len(urgent),
                              "critical_emails_with_task_this_week": f"{len(covered)}/{len(crit_emails)}",
                              "bucket_sizes": dict(Counter(r.bucket for r in ranked)),
                              "top5": [{"title": r.title, "bucket": r.bucket, "score": r.score} for r in ranked[:5]]}

        # 7. briefing correctness ---------------------------------------------------------
        b = briefing.generate_briefing(repo, "morning", save=False)
        now = clock.now()
        win = [m for m in mids if 0 <= (now - datetime.fromisoformat(data["emails"][[e["id"] for e in data["emails"]].index(m)]["received_at"])).total_seconds() <= 86400]
        exp_counts = {"new_emails": len(win), "important": sum(labels[m]["important"] for m in win),
                      "promotional": sum(labels[m]["security"] == "Promotional" for m in win),
                      "suspicious": sum(labels[m]["security"] in ("Spam", "Phishing") for m in win)}
        checks = {k: b["inbox_summary"][k] == v for k, v in exp_counts.items()}
        top_ok = all(labels[id2mid[t["email_id"]]]["priority"] in ("Critical", "High") for t in b["top_priorities"])
        sec_alerts = {id2mid[a["id"]] for a in b["security_alerts"]}
        checks["top_priorities_from_critical_or_high_emails"] = top_ok
        checks["security_alerts_match_labels"] = sec_alerts == {m for m in win if labels[m]["security"] in ("Spam", "Phishing")}
        checks["changes_reported"] = len(b["important_updates"]) > 0
        results["briefing"] = {"checks": checks, "score": round(sum(checks.values()) / len(checks), 3),
                               "expected_counts": exp_counts, "got_counts": b["inbox_summary"]}

        # 8. reply drafts ------------------------------------------------------------------
        from backend.services.reply_assistant import draft_reply
        draft_checks = []
        for m, intent, kw in [("demo-031", "accept", "confirm"), ("demo-007", "accept", "confirm"), ("demo-018", "professional", "noted"),
                              ("demo-025", "clarify", "clarify"), ("demo-006", "decline", "not be able"), ("demo-009", "follow_up", "following up")]:
            d = draft_reply(repo, emails[m].id, intent, use_llm=args.use_llm)
            body = d["draft"]
            dates_in = re.findall(r"\d{2} \w{3} \d{4}", body)
            known = {clock.fmt(x.deadline)[5:16] for x in repo.deadlines_for_email(emails[m].id) if x.deadline}
            ok = {"not_sent": d["sent"] is False, "mentions_subject": re.sub(r"^\w+:\s*", "", emails[m].subject)[:15].lower() in body.lower(),
                  "intent_wording": kw in body.lower() or intent in d.get("generator", ""), "greeting": body.split("\n")[0].startswith(("Dear", "Hi")),
                  "no_invented_dates": all(any(x in k for k in known) for x in dates_in)}
            draft_checks.append({"email": m, "intent": intent, **ok})
        spam_draft = draft_reply(repo, emails["demo-014"].id, "accept")
        dr_score = sum(all(v for k, v in c.items() if k not in ("email", "intent")) for c in draft_checks) / len(draft_checks)
        results["reply_drafts"] = {"relevance_score": round(dr_score, 3), "cases": draft_checks,
                                   "refuses_phishing_reply": bool(spam_draft.get("warning"))}

        # 9. RAG retrieval + QA ----------------------------------------------------------------
        retr = HybridRetriever(repo)
        r_at5 = mrr = 0.0
        n_r = 0
        qa_rows = []
        for case in qa["cases"]:
            exp = set(case.get("expected_emails", [])) | set(case.get("expected_any", []))
            if exp:
                res = retr.retrieve(case["question"], k=5)
                got = [id2mid.get(r.email_id) for r in res]
                n_r += 1
                r_at5 += len(exp & set(got)) / len(exp)
                rank = next((i + 1 for i, g in enumerate(got) if g in exp), None)
                mrr += 1 / rank if rank else 0
            agent = MailMindAgent(repo, f"eval-{case['id']}")
            t1 = time.perf_counter()
            resp = agent.run(case["question"])
            ms = (time.perf_counter() - t1) * 1000
            cited = {id2mid.get(c.email_id) for c in resp.citations}
            ans = resp.answer.lower()
            contains = all(sub.lower() in ans for sub in case["must_contain"])
            exp_all = set(case.get("expected_emails", []))
            cite_recall = len(exp_all & cited) / len(exp_all) if exp_all else (1.0 if not cited else 0.0)
            any_ok = bool(set(case.get("expected_any", [])) & cited) if case.get("expected_any") else True
            # faithfulness: every quoted bullet sentence must appear in a cited email, every date must exist in a cited email's data
            claims = supported = 0
            cited_emails = [repo.get_email(c.email_id) for c in resp.citations]
            corpus = " ".join(re.sub(r"\s+", " ", e.body) for e in cited_emails if e)
            date_corpus = " ".join(clock.fmt(d.deadline) for e in cited_emails if e for d in repo.deadlines_for_email(e.id) if d.deadline)
            date_corpus += " " + " ".join(clock.fmt(e.received_at) for e in cited_emails if e)
            for line in resp.answer.split("\n"):
                m_line = re.match(r"^- (.+?) \[\d+\]$", line.strip())
                if m_line and resp.generator == "extractive" and resp.intent == "question":
                    claims += 1
                    supported += m_line.group(1)[:60] in corpus or m_line.group(1)[:60].split(":")[0] in corpus
                for dt in re.findall(r"\w{3}, \d{2} \w{3} \d{4} \d{2}:\d{2} [AP]M", line):
                    claims += 1
                    supported += dt in date_corpus
            faith = supported / claims if claims else 1.0
            completed = all(t.ok for t in resp.tool_trace) and bool(resp.answer)
            qa_rows.append({"id": case["id"], "question": case["question"], "intent": resp.intent,
                            "tools": [t.tool for t in resp.tool_trace], "answer_correct": contains and any_ok,
                            "citation_recall": round(cite_recall, 3), "faithfulness": round(faith, 3), "completed": completed,
                            "latency_ms": round(ms, 1), "answer_preview": resp.answer[:300]})
        n = len(qa_rows)
        results["rag"] = {"retrieval_recall_at_5": round(r_at5 / n_r, 3), "retrieval_mrr": round(mrr / n_r, 3), "retrieval_cases": n_r}
        results["qa"] = {"cases": n, "answer_accuracy": round(sum(r["answer_correct"] for r in qa_rows) / n, 3),
                         "citation_recall": round(sum(r["citation_recall"] for r in qa_rows) / n, 3),
                         "faithfulness": round(sum(r["faithfulness"] for r in qa_rows) / n, 3),
                         "task_completion_rate": round(sum(r["completed"] for r in qa_rows) / n, 3),
                         "median_latency_ms": sorted(r["latency_ms"] for r in qa_rows)[n // 2], "rows": qa_rows}

        # 10. tool selection ----------------------------------------------------------------------
        tool_rows = []
        for tc in qa["tool_cases"]:
            planned = [s.tool for s in plan_rules(tc["question"]).steps]
            tool_rows.append({"question": tc["question"], "expected": tc["expected_tools"], "planned": planned,
                              "ok": all(t in planned for t in tc["expected_tools"])})
        results["tool_selection"] = {"accuracy": round(sum(r["ok"] for r in tool_rows) / len(tool_rows), 3),
                                     "cases": len(tool_rows), "rows": tool_rows}

    # 11. error recovery -----------------------------------------------------------------------
    results["error_recovery"] = error_recovery(uid)

    # 12. hard cases ----------------------------------------------------------------------------
    results["hard_cases"] = hard_cases(uid)

    out_json = ROOT / "data" / "evaluation" / "results.json"
    out_json.write_text(json.dumps(results, indent=2, default=str))
    (ROOT / "documentation" / "evaluation_report.md").write_text(render_report(results))
    print(json.dumps({k: v for k, v in results.items() if k in ("config",)}, indent=1))
    print(summary_lines(results))
    shutil.rmtree(tmp, ignore_errors=True)


def error_recovery(uid: int) -> dict:
    """Inject failures and check that the system degrades gracefully instead of crashing."""
    from datetime import timezone

    from backend.agent.agent import MailMindAgent
    from backend.agent.executor import execute_plan
    from backend.agent.tools import ToolContext
    from backend.database.connection import session_scope
    from backend.database.repository import Repository
    from backend.llm import client as llm_client
    from backend.rag.hybrid_retriever import HybridRetriever
    from backend.schemas.agent_schema import Plan, ToolCall
    from backend.schemas.email_schema import RawEmail
    from backend.services import calendar_service, gmail_service
    from backend.services.email_ingestion import ingest

    scenarios = {}

    def run(name, fn):
        try:
            scenarios[name] = bool(fn())
        except Exception as exc:  # an uncaught exception = failed recovery
            scenarios[name] = False
            print(f"[error-recovery] {name} raised {type(exc).__name__}: {exc}")

    with session_scope() as s:
        repo = Repository(s, uid)

        def vector_down():
            r = HybridRetriever(repo)
            orig = r.store.query
            r.store.query = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("vector db down"))
            try:
                return bool(r.retrieve("hostel room allotment form"))
            finally:
                r.store.query = orig
        run("vector_database_failure_falls_back_to_bm25", vector_down)

        def llm_invalid():
            class Bad(llm_client.LLMClient):
                def available(self): return True
                def chat(self, *a, **k): return "this is not json {"
            from pydantic import BaseModel as _BM

            class Probe(_BM):
                answer: str
            c = Bad("ollama")
            try:
                c.structured("x", "y", Probe)
            except llm_client.LLMResponseError:
                return True
            return False
        run("invalid_llm_json_detected", llm_invalid)

        def llm_timeout():
            class Down(llm_client.LLMClient):
                def available(self): return False
            from backend.rag import answer_generator
            orig = answer_generator.get_llm
            answer_generator.get_llm = lambda: Down("ollama")
            try:
                return "05 Dec" in MailMindAgent(repo, "er-llm").run("When is the DBMS assignment due?").answer
            finally:
                answer_generator.get_llm = orig
        run("llm_unavailable_uses_rule_based_fallback", llm_timeout)

        def bad_inputs():
            now = datetime.now(timezone.utc)
            st = ingest(repo, [RawEmail(message_id="er-1", subject="x", sender="a@b.com", body_html="<div><p>broken <b>html", received_at=now),
                               RawEmail(message_id="er-2", subject="", sender="", body_text="", received_at=now)])
            return st.processed == 2 and st.failed == 0
        run("malformed_html_and_empty_body", bad_inputs)

        def dup():
            now = datetime.now(timezone.utc)
            st = ingest(repo, [RawEmail(message_id="er-1", subject="x", sender="a@b.com", body_text="dup", received_at=now)])
            return st.skipped_existing == 1 and st.stored == 0
        run("duplicate_email_not_reprocessed", dup)

        def bad_tool():
            ctx = ToolContext(repo=repo, retriever=HybridRetriever(repo), history=[])
            res = execute_plan(Plan(intent="x", steps=[ToolCall(tool="get_email_details", arguments={"email_id": 99999999}),
                                                       ToolCall(tool="get_upcoming_deadlines", arguments={"days": "abc"})]),
                               ctx, "bad", "er")
            return not res[0].ok and not res[1].ok
        run("invalid_tool_call_rejected", bad_tool)

        def rate_limit():
            from googleapiclient.errors import HttpError

            class R(dict):
                status, reason = 429, "rate"
            n = {"c": 0}
            def f():
                n["c"] += 1
                if n["c"] < 3:
                    raise HttpError(R(), b"")
                return "ok"
            orig = gmail_service.time.sleep
            gmail_service.time.sleep = lambda s: None
            try:
                return gmail_service.with_retries(f, "test") == "ok"
            finally:
                gmail_service.time.sleep = orig
        run("gmail_rate_limit_retried", rate_limit)

        def expired():
            try:
                gmail_service.load_credentials(repo)  # demo user has no token
            except gmail_service.GmailAuthError:
                return True
            return False
        run("missing_or_expired_oauth_token_reported", expired)

        def cal_fail():
            d = next(x for x in repo.list_deadlines(statuses=["Pending"]) if x.deadline)
            prev = calendar_service.prepare_event(repo, d.id)
            class Svc:
                def events(self):
                    raise ConnectionError("calendar api down")
            res = calendar_service.confirm_event(repo, d.id, prev["confirmation_token"], service_factory=lambda: Svc())
            return res["status"] == "failed" and repo.get_deadline(d.id).status == "Pending" and "ics" in res
        run("calendar_api_failure_keeps_local_deadline", cal_fail)

        def unknown_question():
            return "could not find" in MailMindAgent(repo, "er-q").run("What is the boiling point of mercury?").answer.lower()
        run("unsupported_question_no_fabrication", unknown_question)

    ok = sum(scenarios.values())
    return {"rate": round(ok / len(scenarios), 3), "passed": ok, "total": len(scenarios), "scenarios": scenarios}


def hard_cases(uid: int) -> list[dict]:
    from backend.database.connection import session_scope
    from backend.database.repository import Repository

    with session_scope() as s:
        r = Repository(s, uid)
        e = r.get_email_by_message_id
        def tasks(m): return [t.title.lower() for t in r.tasks_for_email(e(m).id)]
        def dls(m): return r.deadlines_for_email(e(m).id)
        cases = [
            ("Important email with an ordinary subject ('Quick update', viva moved)", e("demo-032").priority in ("Critical", "High")),
            ("Promotional email containing 'URGENT' stays Promotional/Low", e("demo-011").security_label == "Promotional" and e("demo-011").priority == "Low"),
            ("Legitimate IT email mentioning passwords is not phishing", e("demo-017").security_label == "Legitimate"),
            ("Phishing impersonating the Examination Cell (gmail.com, link mismatch)", e("demo-014").security_label == "Phishing"),
            ("Phishing impersonating the Placement Cell (outlook.com, UPI fee)", e("demo-037").security_label == "Phishing"),
            ("Prompt-injection email flagged and ignored", e("demo-045").security_label == "Spam" and not dls("demo-045")),
            ("Task without explicit deadline (revise synopsis)", any("revise" in t for t in tasks("demo-009"))),
            ("Task without explicit deadline (meet class advisor)", any("meet" in t for t in tasks("demo-041"))),
            ("Conflicting placement registration dates flagged for verification",
             dls("demo-030")[0].needs_verification and dls("demo-047")[0].needs_verification),
            ("Multiple action items in one email (TCS shortlist)", len(tasks("demo-005")) >= 3),
            ("Deadline extension supersedes old deadline without overwriting it",
             dls("demo-002")[0].status == "Superseded" and dls("demo-003")[0].supersedes_id == dls("demo-002")[0].id),
            ("Cancelled event marks original as cancelled", dls("demo-028")[0].status == "Cancelled"),
            ("Ambiguous numeric date 04/12 flagged for verification", dls("demo-026")[0].needs_verification),
            ("Vague 'next week' lecture has no invented date", dls("demo-025")[0].deadline is None),
            ("Relative date 'next Monday' resolved from email date",
             any(d.deadline and d.deadline.astimezone().strftime("%d %b") == "30 Nov" for d in dls("demo-023"))),
            ("Payment confirmation closes the exam-fee task", any(t.status == "Completed" and t.action_type == "Payment"
                                                                   for t in r.tasks_for_email(e("demo-001").id))),
        ]
        return [{"case": c, "passed": bool(ok)} for c, ok in cases]


def summary_lines(r: dict) -> str:
    return "\n".join([
        f"classification accuracy     {pct(r['classification']['accuracy'])}",
        f"important detection P/R     {pct(r['importance']['important_detection']['precision'])} / {pct(r['importance']['important_detection']['recall'])}",
        f"spam P/R                    {pct(r['security']['spam']['precision'])} / {pct(r['security']['spam']['recall'])}",
        f"phishing P/R                {pct(r['security']['phishing']['precision'])} / {pct(r['security']['phishing']['recall'])}",
        f"deadline extraction F1      {pct(r['deadlines']['extraction']['f1'])}",
        f"QA answer accuracy          {pct(r['qa']['answer_accuracy'])}",
        f"tool selection accuracy     {pct(r['tool_selection']['accuracy'])}",
        f"error recovery              {r['error_recovery']['passed']}/{r['error_recovery']['total']}",
    ])


def render_report(r: dict) -> str:
    c = r["config"]
    imp = r["importance"]
    sec = r["security"]
    dl = r["deadlines"]
    L = []
    L.append("# MailMind AI - Evaluation Report\n")
    L.append(f"_Generated automatically by `scripts/run_evaluation.py` on {r['generated_at']}. Every number below was computed "
             "in that run; re-run the script to regenerate this file._\n")
    L.append("## Setup\n")
    L.append(f"- Dataset: {c['emails']} labelled **synthetic** demo emails (`data/demo_emails/demo_emails.json`), "
             "ground truth labels assigned by hand per email.")
    L.append(f"- Demo clock: {r['demo_clock']} (Asia/Kolkata) so relative dates and \"upcoming\" are reproducible.")
    L.append(f"- LLM: `{c['llm']}` (available: {c['llm_available']}). Embeddings: `{c['embedder']}`. Python {c['python']}.")
    L.append(f"- Full ingestion + AI processing of the dataset took {c['ingest_seconds']} s.")
    L.append("- **Limitation:** the rules were developed while looking at this same dataset, so these numbers measure "
             "correctness on known cases (a regression benchmark), not generalisation to unseen inboxes. A held-out set of "
             "real, consented emails would be needed for that.\n")
    L.append("## Summary\n")
    L.append("| Metric | Result |\n|---|---|")
    rows = [
        ("Email classification accuracy (10 categories)", pct(r["classification"]["accuracy"])),
        ("Important email detection precision / recall", f"{pct(imp['important_detection']['precision'])} / {pct(imp['important_detection']['recall'])}"),
        ("Important email detection accuracy", pct(imp["important_accuracy"])),
        ("Priority exact match (4 levels) / within one level", f"{pct(imp['priority_exact_accuracy'])} / {pct(imp['priority_within_one_level'])}"),
        ("Spam precision / recall", f"{pct(sec['spam']['precision'])} / {pct(sec['spam']['recall'])}"),
        ("Phishing precision / recall", f"{pct(sec['phishing']['precision'])} / {pct(sec['phishing']['recall'])}"),
        ("False-positive rate (legitimate or promotional flagged spam/phishing)", pct(sec["false_positive_rate"])),
        ("Promotional emails wrongly flagged as spam", str(sec["promotional_flagged_as_spam"])),
        ("Deadline extraction precision / recall / F1", f"{pct(dl['extraction']['precision'])} / {pct(dl['extraction']['recall'])} / {pct(dl['extraction']['f1'])}"),
        ("Date+time normalisation exact match (matched dated items)", pct(dl["date_time_exact_accuracy"])),
        ("Verification flag accuracy (ambiguous/conflicting dates)", pct(dl["verification_flag_accuracy"])),
        ("Deadline change detection (extended/postponed/cancelled)", dl["change_detection"]),
        ("Action item recall (expected actions found)", pct(r["actions"]["action_recall"])),
        ("Urgent task precision (Do now / Today from Critical/High emails)", pct(r["ranking"]["urgent_task_precision"])),
        ("Priority ranking NDCG@10 / pairwise agreement", f"{r['ranking']['ndcg_at_10']} / {pct(r['ranking']['pairwise_order_agreement'])}"),
        ("Daily briefing correctness checks", pct(r["briefing"]["score"])),
        ("Reply draft relevance checks", pct(r["reply_drafts"]["relevance_score"])),
        ("RAG retrieval Recall@5 / MRR", f"{pct(r['rag']['retrieval_recall_at_5'])} / {r['rag']['retrieval_mrr']}"),
        (f"QA answer accuracy ({r['qa']['cases']} cases)", pct(r["qa"]["answer_accuracy"])),
        ("Citation correctness (expected sources cited)", pct(r["qa"]["citation_recall"])),
        ("Answer faithfulness (claims supported by cited emails)", pct(r["qa"]["faithfulness"])),
        ("Agent tool selection accuracy", pct(r["tool_selection"]["accuracy"])),
        ("Agent task completion rate", pct(r["qa"]["task_completion_rate"])),
        ("Error recovery rate", f"{r['error_recovery']['passed']}/{r['error_recovery']['total']}"),
        ("Hard cases passed", f"{sum(h['passed'] for h in r['hard_cases'])}/{len(r['hard_cases'])}"),
    ]
    L += [f"| {a} | {b} |" for a, b in rows]
    L.append("\n## How each metric is computed\n")
    L.append("- **Classification / priority / security**: predicted labels compared with the hand label of each email.")
    L.append("- **Important email**: predicted Critical/High and not spam/phishing vs. labelled important.")
    L.append("- **Deadline extraction**: an extracted item matches a labelled item when the calendar day matches (or both are "
             "undated for vague dates); unmatched extracted items are false positives. Exact match also requires the time.")
    L.append("- **Action recall**: share of labelled action keywords found in the titles/evidence of tasks extracted for that email.")
    L.append("- **Ranking**: NDCG@10 of the ranked task list using the source email's labelled priority as relevance.")
    L.append("- **QA**: the full agent answers each question; an answer is correct when it contains all required facts and cites "
             "the required emails. Faithfulness checks that quoted sentences appear in cited emails and every date in the "
             "answer exists in the cited emails' extracted data.")
    L.append("- **Error recovery**: failures are injected (vector DB down, invalid LLM JSON, LLM offline, malformed HTML, "
             "duplicate email, invalid tool call, Gmail 429, missing token, calendar API down, unsupported question).\n")
    L.append("## Classification\n")
    L.append("Per category (correct/total): " + ", ".join(f"{k} {v}" for k, v in r["classification"]["per_category"].items()))
    if r["classification"]["errors"]:
        L.append("\nMisclassified: " + "; ".join(f"{e['email']} expected {e['expected']}, got {e['got']}" for e in r["classification"]["errors"]))
    L.append("\n## Priority errors\n")
    L.append("| Email | Expected | Predicted | Score |\n|---|---|---|---|")
    L += [f"| {e['email']} | {e['expected']} | {e['got']} | {e['score']} |" for e in imp["errors"]]
    L.append("\nConfusion (expected->predicted): " + ", ".join(f"{k}: {v}" for k, v in imp["confusion"].items()))
    L.append("\n## Security\n")
    for k in ("spam", "phishing", "promotional"):
        m = sec[k]
        L.append(f"- {k.title()}: TP {m['tp']}, FP {m['fp']}, FN {m['fn']} (P {pct(m['precision'])}, R {pct(m['recall'])})")
    if sec["errors"]:
        L.append("- Errors: " + "; ".join(f"{e['email']} expected {e['expected']}, got {e['got']}" for e in sec["errors"]))
    L.append("\n## Deadlines\n")
    m = dl["extraction"]
    L.append(f"TP {m['tp']}, FP {m['fp']}, FN {m['fn']}. Conflicts flagged: {dl['conflicts_flagged']}.")
    for e in dl["errors"]:
        L.append(f"- {e['email']}: " + (f"missed {e['missed']}" if "missed" in e else f"extra {e['spurious']}"))
    L.append("\n## Action items\n")
    a = r["actions"]
    L.append(f"Found {a['found']}/{a['expected']} expected actions. {a['of_which_got_tasks']} of {a['emails_without_expected_actions']} "
             f"emails without expected actions still produced tasks; tasks created from spam/phishing/promotions: {a['tasks_on_spam_or_phishing']}.")
    for e in a["errors"]:
        L.append(f"- missing in {e['email']}: '{e['missing_action']}'")
    for e in a["spurious"]:
        L.append(f"- extra tasks in {e['email']}: {e['tasks']}")
    L.append("\n## Ranking (What should I do next?)\n")
    L.append(f"Bucket sizes: {r['ranking']['bucket_sizes']}. Critical emails with a task scheduled this week: "
             f"{r['ranking']['critical_emails_with_task_this_week']}.\n\nTop 5:")
    L += [f"1. {t['title']} - {t['bucket']} (score {t['score']})" for t in r["ranking"]["top5"]]
    L.append("\n## Daily briefing\n")
    L.append(f"Expected counts {r['briefing']['expected_counts']}; got {r['briefing']['got_counts']}.")
    L += [f"- {k}: {'pass' if v else 'FAIL'}" for k, v in r["briefing"]["checks"].items()]
    L.append("\n## Reply drafts\n")
    L.append("| Email | Intent | Not sent | Mentions subject | Intent wording | Greeting | No invented dates |\n|---|---|---|---|---|---|---|")
    L += [f"| {c['email']} | {c['intent']} | {c['not_sent']} | {c['mentions_subject']} | {c['intent_wording']} | {c['greeting']} | {c['no_invented_dates']} |"
          for c in r["reply_drafts"]["cases"]]
    L.append(f"\nRefuses to draft a reply to a phishing email: {r['reply_drafts']['refuses_phishing_reply']}")
    L.append("\n## Question answering cases\n")
    L.append("| # | Question | Intent | Correct | Citation recall | Faithfulness | ms |\n|---|---|---|---|---|---|---|")
    L += [f"| {q['id']} | {q['question']} | {q['intent']} | {'yes' if q['answer_correct'] else 'NO'} | {q['citation_recall']} | {q['faithfulness']} | {q['latency_ms']} |"
          for q in r["qa"]["rows"]]
    L.append("\n## Tool selection\n")
    L.append("| Question | Expected | Planned | OK |\n|---|---|---|---|")
    L += [f"| {t['question']} | {', '.join(t['expected'])} | {', '.join(t['planned'])} | {'yes' if t['ok'] else 'NO'} |"
          for t in r["tool_selection"]["rows"]]
    L.append("\n## Error recovery\n")
    L += [f"- {k.replace('_', ' ')}: {'recovered' if v else 'FAILED'}" for k, v in r["error_recovery"]["scenarios"].items()]
    L.append("\n## Hard cases\n")
    L += [f"- {'PASS' if h['passed'] else 'FAIL'} - {h['case']}" for h in r["hard_cases"]]
    L.append("")
    return "\n".join(L)


if __name__ == "__main__":
    main()
