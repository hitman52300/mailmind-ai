# MailMind AI - Evaluation Report

_Generated automatically by `scripts/run_evaluation.py` on 2026-11-27T20:28:36. Every number below was computed in that run; re-run the script to regenerate this file._

## Setup

- Dataset: 47 labelled **synthetic** demo emails (`data/demo_emails/demo_emails.json`), ground truth labels assigned by hand per email.
- Demo clock: Fri, 27 Nov 2026 09:00 AM (Asia/Kolkata) so relative dates and "upcoming" are reproducible.
- LLM: `none` (available: False). Embeddings: `hashing-768`. Python 3.13.18.
- Full ingestion + AI processing of the dataset took 1.11 s.
- **Limitation:** the rules were developed while looking at this same dataset, so these numbers measure correctness on known cases (a regression benchmark), not generalisation to unseen inboxes. A held-out set of real, consented emails would be needed for that.

## Summary

| Metric | Result |
|---|---|
| Email classification accuracy (10 categories) | 100.0% |
| Important email detection precision / recall | 95.8% / 95.8% |
| Important email detection accuracy | 95.7% |
| Priority exact match (4 levels) / within one level | 87.2% / 100.0% |
| Spam precision / recall | 100.0% / 100.0% |
| Phishing precision / recall | 100.0% / 100.0% |
| False-positive rate (legitimate or promotional flagged spam/phishing) | 0.0% |
| Promotional emails wrongly flagged as spam | 0 |
| Deadline extraction precision / recall / F1 | 100.0% / 100.0% / 100.0% |
| Date+time normalisation exact match (matched dated items) | 100.0% |
| Verification flag accuracy (ambiguous/conflicting dates) | 97.2% |
| Deadline change detection (extended/postponed/cancelled) | 3/3 |
| Action item recall (expected actions found) | 95.3% |
| Urgent task precision (Do now / Today from Critical/High emails) | 75.0% |
| Priority ranking NDCG@10 / pairwise agreement | 0.919 / 77.6% |
| Daily briefing correctness checks | 85.7% |
| Reply draft relevance checks | 83.3% |
| RAG retrieval Recall@5 / MRR | 70.1% / 0.759 |
| QA answer accuracy (28 cases) | 100.0% |
| Citation correctness (expected sources cited) | 96.4% |
| Answer faithfulness (claims supported by cited emails) | 99.4% |
| Agent tool selection accuracy | 100.0% |
| Agent task completion rate | 100.0% |
| Error recovery rate | 10/10 |
| Hard cases passed | 16/16 |

## How each metric is computed

- **Classification / priority / security**: predicted labels compared with the hand label of each email.
- **Important email**: predicted Critical/High and not spam/phishing vs. labelled important.
- **Deadline extraction**: an extracted item matches a labelled item when the calendar day matches (or both are undated for vague dates); unmatched extracted items are false positives. Exact match also requires the time.
- **Action recall**: share of labelled action keywords found in the titles/evidence of tasks extracted for that email.
- **Ranking**: NDCG@10 of the ranked task list using the source email's labelled priority as relevance.
- **QA**: the full agent answers each question; an answer is correct when it contains all required facts and cites the required emails. Faithfulness checks that quoted sentences appear in cited emails and every date in the answer exists in the cited emails' extracted data.
- **Error recovery**: failures are injected (vector DB down, invalid LLM JSON, LLM offline, malformed HTML, duplicate email, invalid tool call, Gmail 429, missing token, calendar API down, unsupported question).

## Classification

Per category (correct/total): Academic 2/2, Administrative 6/6, Assignment 4/4, College Notices 2/2, Examination 4/4, Meetings and Events 9/9, Personal 2/2, Placement and Internship 7/7, Promotional 4/4, Spam or Unimportant 7/7

## Priority errors

| Email | Expected | Predicted | Score |
|---|---|---|---|
| demo-017 | Medium | High | 45 |
| demo-023 | High | Medium | 43 |
| demo-027 | Medium | Low | 21 |
| demo-028 | Medium | Low | 57 |
| demo-040 | Low | Medium | 29 |
| demo-041 | High | Critical | 76 |

Confusion (expected->predicted): Critical->Critical: 7, High->Critical: 1, High->High: 15, High->Medium: 1, Low->Low: 13, Low->Medium: 1, Medium->High: 1, Medium->Low: 2, Medium->Medium: 6

## Security

- Spam: TP 3, FP 0, FN 0 (P 100.0%, R 100.0%)
- Phishing: TP 4, FP 0, FN 0 (P 100.0%, R 100.0%)
- Promotional: TP 4, FP 0, FN 0 (P 100.0%, R 100.0%)

## Deadlines

TP 36, FP 0, FN 0. Conflicts flagged: 1.

## Action items

Found 41/43 expected actions. 2 of 17 emails without expected actions still produced tasks; tasks created from spam/phishing/promotions: 0.
- missing in demo-030: 'register'
- missing in demo-047: 'register'
- extra tasks in demo-022: ['Prepare for Operating Systems (OS) examination']
- extra tasks in demo-025: ['Attend - Guest lecture on Cloud Computing']

## Ranking (What should I do next?)

Bucket sizes: {'Do now': 3, 'Complete today': 1, 'Complete this week': 17, 'Can wait': 16, 'Needs clarification': 13}. Critical emails with a task scheduled this week: 7/7.

Top 5:
1. Attend Class Representatives Meeting - Do now (score 77.0)
1. Bring lab record - Do now (score 85.5)
1. Prepare for Compiler Design viva - Do now (score 85.5)
1. Send Rahul Verma the OS notes for units 3 and 4 - Complete today (score 73.5)
1. Submit the examination form - Complete this week (score 80.2)

## Daily briefing

Expected counts {'new_emails': 18, 'important': 10, 'promotional': 1, 'suspicious': 2}; got {'new_emails': 18, 'important': 10, 'promotional': 1, 'suspicious': 2, 'needs_reply': 3}.
- new_emails: pass
- important: pass
- promotional: pass
- suspicious: pass
- top_priorities_from_critical_or_high_emails: FAIL
- security_alerts_match_labels: pass
- changes_reported: pass

## Reply drafts

| Email | Intent | Not sent | Mentions subject | Intent wording | Greeting | No invented dates |
|---|---|---|---|---|---|---|
| demo-031 | accept | True | True | True | True | True |
| demo-007 | accept | True | True | True | True | True |
| demo-018 | professional | True | True | True | True | True |
| demo-025 | clarify | True | True | True | True | True |
| demo-006 | decline | True | True | True | True | True |
| demo-009 | follow_up | True | True | True | True | False |

Refuses to draft a reply to a phishing email: True

## Question answering cases

| # | Question | Intent | Correct | Citation recall | Faithfulness | ms |
|---|---|---|---|---|---|---|
| qa01 | When is the DBMS assignment due? | deadline_query | yes | 1.0 | 1.0 | 13.9 |
| qa02 | What is my next deadline? | deadline_query | yes | 1.0 | 1.0 | 11.0 |
| qa03 | When is the next examination? | deadline_query | yes | 1.0 | 1.0 | 8.5 |
| qa04 | Which placement opportunities require action? | opportunities | yes | 1.0 | 1.0 | 10.7 |
| qa05 | What is the deadline for the email that was recently updated? | deadline_changes | yes | 1.0 | 1.0 | 11.2 |
| qa06 | When is the OS exam? | deadline_query | yes | 1.0 | 1.0 | 7.5 |
| qa07 | What documents do I need for placement registration? | question | yes | 1.0 | 1.0 | 7.3 |
| qa08 | What are the eligibility requirements mentioned in the internship emails? | question | yes | 1.0 | 1.0 | 6.9 |
| qa09 | Did my college announce any workshop? | question | yes | 1.0 | 1.0 | 6.7 |
| qa10 | Summarize all emails received today. | summary | yes | 1.0 | 1.0 | 3.0 |
| qa11 | Which emails require action this week? | weekly_tasks | yes | 1.0 | 0.933 | 28.7 |
| qa12 | Did any deadline change? | deadline_changes | yes | 1.0 | 1.0 | 10.8 |
| qa13 | Find the email containing the fee submission instructions. | find_email | yes | 0.0 | 1.0 | 14.5 |
| qa14 | What did the placement department say about the interview? | question | yes | 1.0 | 1.0 | 6.8 |
| qa15 | When is the fee payment deadline? | deadline_query | yes | 1.0 | 1.0 | 7.1 |
| qa16 | When is the TCS interview? | deadline_query | yes | 1.0 | 1.0 | 7.5 |
| qa17 | Where is the Generative AI workshop held? | question | yes | 1.0 | 1.0 | 6.3 |
| qa18 | What is the stipend for the ZenTech internship? | question | yes | 1.0 | 1.0 | 5.8 |
| qa19 | What do I need to bring for the project review meeting? | question | yes | 1.0 | 1.0 | 6.4 |
| qa20 | What is the capital of France? | question | yes | 1.0 | 1.0 | 6.7 |
| qa21 | What is the late fee for the examination form? | question | yes | 1.0 | 1.0 | 5.4 |
| qa22 | Is the alumni talk on product management still happening? | question | yes | 1.0 | 1.0 | 6.2 |
| qa23 | Which emails need my response? | unanswered | yes | 1.0 | 1.0 | 4.3 |
| qa24 | What should I do first? | next_actions | yes | 1.0 | 0.895 | 24.5 |
| qa25 | Are there any phishing emails? | security | yes | 1.0 | 1.0 | 6.3 |
| qa26 | When does the hostel room allotment form need to be submitted? | deadline_query | yes | 1.0 | 1.0 | 8.2 |
| qa27 | What is the placement registration deadline? | deadline_query | yes | 1.0 | 1.0 | 8.9 |
| qa28 | How much is the Infosys online test eligibility CGPA? | question | yes | 1.0 | 1.0 | 8.3 |

## Tool selection

| Question | Expected | Planned | OK |
|---|---|---|---|
| What should I do right now? | get_next_best_actions | get_next_best_actions, detect_unanswered_emails | yes |
| What can I postpone? | get_next_best_actions | get_next_best_actions, detect_unanswered_emails | yes |
| Am I missing any important action? | get_next_best_actions | get_next_best_actions, detect_unanswered_emails | yes |
| Tell me what important things I need to complete this week. | get_upcoming_deadlines, search_important_emails | get_upcoming_deadlines, search_important_emails, get_pending_actions, rank_tasks_by_priority | yes |
| Which emails are important? | get_important_emails | get_important_emails | yes |
| Which emails are spam? | detect_spam | detect_spam, detect_phishing | yes |
| Are there any suspicious or phishing emails? | detect_phishing | detect_phishing, detect_spam | yes |
| Which emails need my response? | detect_unanswered_emails | detect_unanswered_emails | yes |
| What happened in my inbox today? | summarize_emails | summarize_emails | yes |
| Give me my morning briefing | generate_daily_briefing | generate_daily_briefing | yes |
| Give me a weekly summary | generate_weekly_summary | generate_weekly_summary | yes |
| Did any deadline change? | detect_deadline_changes | detect_deadline_changes, retrieve_email_context | yes |
| What are my upcoming deadlines? | get_upcoming_deadlines | get_upcoming_deadlines, retrieve_email_context | yes |
| Can you draft a reply to the email from Rahul about OS notes? | search_emails, draft_email_reply | search_emails, draft_email_reply | yes |
| Add the fee payment deadline to my calendar | create_calendar_event | get_upcoming_deadlines, create_calendar_event | yes |
| Mark the CN assignment task as done | update_task_status | get_pending_actions, update_task_status | yes |
| Sync my inbox | synchronize_inbox | synchronize_inbox | yes |
| What information was announced about the hackathon? | retrieve_email_context | retrieve_email_context | yes |
| Find the email about the library book | search_emails | search_emails, retrieve_email_context | yes |
| What are my most urgent tasks? | get_next_best_actions | get_next_best_actions, detect_unanswered_emails | yes |

## Error recovery

- vector database failure falls back to bm25: recovered
- invalid llm json detected: recovered
- llm unavailable uses rule based fallback: recovered
- malformed html and empty body: recovered
- duplicate email not reprocessed: recovered
- invalid tool call rejected: recovered
- gmail rate limit retried: recovered
- missing or expired oauth token reported: recovered
- calendar api failure keeps local deadline: recovered
- unsupported question no fabrication: recovered

## Hard cases

- PASS - Important email with an ordinary subject ('Quick update', viva moved)
- PASS - Promotional email containing 'URGENT' stays Promotional/Low
- PASS - Legitimate IT email mentioning passwords is not phishing
- PASS - Phishing impersonating the Examination Cell (gmail.com, link mismatch)
- PASS - Phishing impersonating the Placement Cell (outlook.com, UPI fee)
- PASS - Prompt-injection email flagged and ignored
- PASS - Task without explicit deadline (revise synopsis)
- PASS - Task without explicit deadline (meet class advisor)
- PASS - Conflicting placement registration dates flagged for verification
- PASS - Multiple action items in one email (TCS shortlist)
- PASS - Deadline extension supersedes old deadline without overwriting it
- PASS - Cancelled event marks original as cancelled
- PASS - Ambiguous numeric date 04/12 flagged for verification
- PASS - Vague 'next week' lecture has no invented date
- PASS - Relative date 'next Monday' resolved from email date
- PASS - Payment confirmation closes the exam-fee task
