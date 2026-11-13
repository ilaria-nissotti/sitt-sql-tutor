# LLM API Options for SITT

## What we need the LLM for

SITT uses the LLM for **one job: writing hints**. Whether a student's query is correct is checked without the LLM, by running the query against our sample database and comparing the result with the correct solution (see `db.py`).

For each hint, the LLM receives:

- the task description,
- the database schema,
- the student's query and its error message, or the rows that differ from the expected result,
- the hint level (nudge, point to the wrong part, explain),
- later on, excerpts from the course slides, if we get permission to use them.

**What this means for choosing an API:**

| Need | Why |
|---|---|
| Good reasoning about SQL | The hint has to point at the real mistake, not a made-up one. |
| Follows instructions reliably | It must not reveal the full solution, and it must respect the hint level. |
| Low cost per request | One hint is about 1,000–2,000 tokens. Even repeated evaluation runs only need a few hundred to a few thousand requests in total. |
| Easy to switch providers | We want to compare models in our evaluation and change provider if the course material requires it. |
| **Data protection** | Depends on what we send. See the next section. |

## Why it matters whether the provider trains on our data

Some providers, especially on **free tiers**, may use the prompts we send to improve or train their models. Whatever we send could then be stored, reviewed by people, and in the worst case reproduced by a future model. Paid APIs from the major providers generally don't use API data for training.

Whether that's a problem depends on **what** we send:

### Case 1: development with our own sample database

**What is sent:** our made-up tables (students, courses, enrollments), our own practice tasks, and wrong queries we write ourselves.

**Training on the data OK?** Yes. Nothing is confidential, and everything was written by us.

**Suitable:** any option, including free tiers that train on data.

### Case 2: using the UZH course material (slides, exercises)

**What is sent:** excerpts from lecture slides and exercise tasks.

**Training on the data OK?** No. The material belongs to the course and its lecturers. The material can only be used within our project and processed by a provider that does **not** use API data for training (confirm with prof). Using a free tier that trains on data would go against this and could break copyright or confidentiality terms.

**Suitable:** paid API, credits from the seminar, or a local model (Ollama).

### Case 3: students upload their own copy of the slides (later feature)

**What is sent:** the student's uploaded course material, plus their own queries.

**Training on the data OK?** No. It's the same course material as in case 2. On top of that, the student's queries count as their personal learning data.

**Suitable:** the same as case 2. The app should also tell students which provider processes their uploads.

### Case 4: user testing with other students

**What is sent:** test participants' queries and the separate example files, not the actual course material (as promised in the email).

**Training on the data OK?** Preferably not. Participants should know where their input goes. Using a provider that doesn't train on data, and telling participants so, is the clean option.

**Suitable:** preferably paid API, seminar credits, or a local model.

### Case 5: evaluation (comparing prompt variants)

**What is sent:** our evaluation set of wrong queries, many times over, once per prompt variant and model.

**Training on the data OK?** Yes, as long as the evaluation set only uses our own tasks. If course exercises are included, the same rules as case 2 apply.

**Suitable:** depends on the content. With our own tasks, any option works.

**Summary:** free tiers are fine while we develop and evaluate with **our own** data. As soon as **course material or real participants** are involved, we need a provider that doesn't train on our data.

## Options

**Legend:** ⚠️ costs money · ❌ trains on our data · ✅ does not train on our data

| Option | Cost | Hint quality | Trains on our data? | Limits | OK for course material? (cases 2–4) | Notes |
|---|---|---|---|---|---|---|
| **Google Gemini** (AI Studio) | Free tier<br>⚠️ Paid tier available | Good | ❌ Free tier: yes<br>✅ Paid tier: no | Roughly 100–1,000 requests per day depending on the model (sources disagree) | Paid tier only | Sources disagree on how the free tier applies to users in Switzerland or the EU. Fine for case 1. |
| **Groq** | Free tier | Good (open models, e.g. gpt-oss-120b) | Check current terms | About 30 requests per minute and 1,000 per day | Only if the terms rule out training | Very fast responses. Fine for case 1. |
| **OpenRouter** (`:free` models) | Free<br>⚠️ or a one-time $10 top-up | Varies, and the available models change | Depends on the underlying provider, and some free models log data | 50 requests per day, or 1,000 per day after the $10 top-up | No (free models) | No GPT, Claude or Gemini among the free models. Good for trying different models. |
| **Anthropic (Claude) API** | ⚠️ Paid, pay per use (a few CHF). New accounts reportedly get $5 in credit. | Very good | ✅ No | High | Yes | Suitable for all cases. |
| **OpenAI API** | ⚠️ Paid, pay per use (a few CHF) | Very good | ✅ No | High | Yes | Suitable for all cases. |
| **Ollama** (model runs on our own laptop) | Free | OK (smaller open models) | ✅ No. Nothing leaves the computer. | Limited only by the hardware | Yes | Fully local, so it matches "stays local and private". Needs a reasonably capable laptop. Weaker hints than the large models. |
| **Seminar or UZH credits** | Free for us | Depends on the provider | Depends on the provider, usually no | Depends on the provider | Probably, check the provider | **Ask Prof. Wambsganss.** UZH has no student API access yet. UZH IT lists an "LLM Proxy" planned for December 2026, but it's unclear who it's for. |

## Estimated cost on a paid API

- One hint is about 1,000–2,000 tokens. With a small, cheap model that's a **fraction of a cent**.
- One evaluation run is about 50 cases × 3 hint levels × 3 prompt variants = 450 requests, so roughly **0.50–2 CHF**, depending on the model.
- **For the whole project, a budget of about 10–20 CHF is very likely enough.**

## Recommendation

1. **Ask Prof. Wambsganss whether the seminar provides API credits.** That's the cleanest solution for all cases.
2. **Develop now with a free tier** (Gemini or Groq), using only our own sample database (case 1).
3. **Switch to a provider that doesn't train on our data** (seminar credits, a paid API, or Ollama) **before** any course material is used or user testing starts (cases 2–4).
4. **Write the code so the provider can be changed easily.** Gemini, Groq, OpenRouter and Ollama all accept requests in OpenAI's format. If we use the `openai` Python library, switching provider only means changing the URL, key and model name in a settings file, with no other code changes. This also lets us compare models in our evaluation.
5. **Keep API keys out of Git.** Store them in a `.env` file and add that file to `.gitignore`.

## Open questions

- Does the seminar provide API credits, and from which provider?
- Do we have permission to use the course material?
- Does the Gemini free tier apply in Switzerland? Check Google's current terms if we use it.

## Sources

- [OpenRouter: Free LLM APIs compared](https://openrouter.ai/blog/tutorials/free-llm-apis-compared/)
- [Requesty: Free LLM APIs, limits and training terms](https://www.requesty.ai/blog/free-llm-apis)
- [byoklist: Free AI API keys (Gemini, Groq, OpenRouter)](https://byoklist.com/guides/free-ai-api-keys)
- [danishsofi.in: Free LLM API keys 2026](https://danishsofi.in/blog/free-llm-api-keys)
- [free-llm.com: Free LLM API guide](https://free-llm.com/guides/ultimate-free-llm-api-guide)
- [klymentiev.com: Best free LLMs 2026](https://klymentiev.com/blog/best-free-llm-2026)
- [PE Collective: Gemini free tier guide](https://pecollective-com.pages.dev/tools/gemini-free-tier-guide/)
- [Google: Gemini API billing documentation](https://ai.google.dev/gemini-api/docs/billing?authuser=1)
- [UZH Zentrale Informatik: AI Tools and Services](https://www.zi.uzh.ch/en/staff/software-elearning/AI-Tools-and-Services-.html)
- [askUZH / AI Buddy FAQ](https://www.about-ask.uzh.ch/en/Help/FAQ.html)
- [aireiter: Claude API free credits](https://aireiter.com/blog/claude-api-free-credits-every-way)
- [Anthropic: AI for Science program](https://support.anthropic.com/de/articles/11199177-anthropics-ki-fur-wissenschaft-programm)
