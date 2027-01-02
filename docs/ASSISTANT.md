# Ask Sarthi, the assistant

Answers questions and prepares tasks for the person who is signed in, with exactly the access they have on the pages.

## The rule

`ai.use` opens the assistant and gives **no access of its own**. Every person has it by default; new custom roles need it ticked.

| Kind | What the AI provider gets | What the person sees |
| --- | --- | --- |
| Read | The fields a tool puts in `data` | An answer and links |
| Show | "Shown on a card" | Pay, contact details, call notes and leave reasons, straight from our database |
| Do | Which task it is, and names and days already filled in | A card that asks for the rest. Nothing happens before they confirm it |

Every tool and task goes through `apps/assistant/tools/registry.py` or `tasks/engine.py`. These read the permissions again, check the
tool, and call the same service as the page inside `rls_context`. "Not allowed" and "does not exist" get the same answer.
There is no tool to confirm a task. Roles, permissions, accounts, leave balances and rules, deleting, and submitting feedback are not in it at all.

Résumés and feedback can contain hidden orders. Summaries are therefore written by a separate AI call without tools.

## Summaries

Feedback of one or all rounds comes as two short lists, positives and negatives. A resume and an interview brief keep their points.

A summary is saved (`ai_summaries`, encrypted) and shown again without asking the AI. It is found by a fingerprint of exactly what
would be sent, so changed feedback, another resume, another model or other rules give a new one, and somebody who may read less
feedback never gets the summary of somebody who may read more. Saved summaries are removed after 90 days, and when the candidate is anonymised.

## Settings

| Variable | Meaning |
| --- | --- |
| `AI_API_KEY` | Blank turns the assistant off. `fake` with `DEBUG` gives a test version without AI |
| `AI_BASE_URL`, `AI_MODEL` | Any provider with an OpenAI-compatible address. Default: Gemini |
| `AI_FREE_TIER` | `true` by default. Production refuses to start with it, because a provider may read what a free key sends |
| `AI_QUESTIONS_PER_DAY` | For each person. Buttons and cards do not count |
| `AI_SEND_RESUMES`, `AI_SEND_FEEDBACK` | Allow summaries. Off by default |
| `AI_SEND_CONFIDENTIAL_FEEDBACK` | Off by default. Never with a free key |

**A free key is for invented data only.** Questions, names of colleagues and candidates, and leave days do go to the provider.
Before real data is used, choose a paid provider that does not train on it, and let management and HR approve that.

To change provider, set the first three variables and restart. For Groq: `https://api.groq.com/openai/v1` and `openai/gpt-oss-120b`.

## When the network or the provider fails

One connection stays open between questions and is opened again when it stalls (`providers/connection.py`), before anything is sent.
When a model is full, slow or calls a tool wrongly, the next one in `AI_MODEL` answers, so name at least two. What was already
found stays on the screen when a later step fails.

## What people say in their own words

`understand` of a task and `said_day` and `said_time` in `tools/words.py` put right what the AI passes on, such as "half-day" or
"22nd of February". What does not fit is asked on the card and never replaced by a usual value. The AI is told what the open card
holds, without texts, so "make it the second half" works.

## Add a tool or a task

1. Write a function with `@tool(...)` in `tools/`, or a `Task` in `tasks/`. Call the existing service; do not write a second access rule.
2. Put private values in `cards` with `'private': True`, never in `data`.
3. Add it to `tests/test_access.py`. The test fails while a tool is missing there.

## Limits

2 questions at a time for each worker, 8 a minute for each person, 5 rounds and 45 seconds for each question. The daily `prune_assistant` job cleans up.
Usage without any text is at `GET /api/v1/ai/usage/` for `ai.manage`.
