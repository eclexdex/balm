# prompts/ — versioned prompt set for spine-interview

Active version is selected by env `INTERVIEW_PROMPT_VERSION` (default `v1`). Each version dir is
immutable once shipped; changes go in a new dir (`v2/`) plus a line here. The server records the
prompt version + sha256 of each prompt file in every `session_open` transcript event and in the
lane chain, so any QuestionnaireResponse can be traced to the exact prompt text that produced it.

| version | date | files | notes |
|---|---|---|---|
| v1 (1.0.0) | 2026-11-03 | interviewer-system.md, turn-user.md, canned-messages.md | First release. Warm plain-spoken interviewer, ~6th-grade reading level (checked by Flesch-Kincaid in tests/test_units.py), "why we ask" line on every question, dont_know / decline / unclear / why / advice_request intents, max 2 re-asks per question, deterministic crisis notice (no model call), refuse-and-redirect for advice. |
