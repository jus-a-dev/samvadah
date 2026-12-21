# Samvadah

Practise job interviews by voice. The interviewer speaks, listens to your answer, decides what to ask next from what you said, and ends with a report that quotes your own words as evidence.

It uses hosted APIs on free plans. No models run on your machine.

| Job | Service | Free allowance |
|---|---|---|
| Planning, evaluation, report | Groq `openai/gpt-oss-120b` | 100 requests and 200,000 tokens a day |
| Wording the questions, and backup | Groq `openai/gpt-oss-20b` | The same, counted separately |
| Transcribing the candidate | Deepgram Flux | $200 credit, no card |
| The interviewer's voice | Deepgram Aura-2 | The same credit |
| Backup for both speech jobs | Groq Whisper and Orpheus | Separate daily limits |

**Expect about two full 30-minute interviews a day.** Groq's daily limit is shared by everyone using the installation. See [Limits](#limits-and-cost).

## Get started

You need Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 22 or newer, and PostgreSQL 15 or newer running locally. To use Docker instead, skip to [Docker](#docker).

1. **Install.** This also creates `.env` with random secrets and two databases, `samvadah` and `samvadah_test`.

   ```sh
   make setup
   ```

2. **Add two free API keys to `.env`.** Neither needs a card.
   - `GROQ_API_KEY` from [console.groq.com/keys](https://console.groq.com/keys)
   - `DEEPGRAM_API_KEY` from [console.deepgram.com](https://console.deepgram.com)

3. **Run it,** then open <http://localhost:3000>.

   ```sh
   make dev
   ```

To look around without keys, set `INFERENCE_MODE=mock`. Demo mode uses scripted questions, transcripts and scores, and says so on every screen.

### Docker

Runs the database, API, site and a Caddy proxy at <http://localhost:8080>.

```sh
make .env      # then add the two keys
make docker
```

To serve a real domain, set the values described at the end of `.env.example`. Caddy then gets an HTTPS certificate by itself. HTTPS is required: browsers block the microphone on plain HTTP everywhere except localhost.

## Check that it works

```sh
make check   # lint and types
make test    # API and site tests, no keys or quota
make e2e     # a full spoken interview in a real browser, with a fake microphone
make live    # the real services: limits, grading, adaptation and speech
```

`make e2e` needs a browser: run `npx playwright install chromium` in `apps/web`, or set `PLAYWRIGHT_CHANNEL=chrome` to use installed Chrome.

`make live` spends about a quarter of a day's Groq quota. It prints every grade and question, so read the output as well as the result.

Automated tests can't judge your voice, microphone or accent. Before relying on it, try one interview and check that:

- technical terms are transcribed correctly
- a thinking pause of two or three seconds doesn't end your answer
- the interviewer's voice isn't picked up by your microphone (headphones prevent this)
- you can switch to typing halfway through an answer

## How it works

```
browser ── WebSocket ── FastAPI ── LangGraph ── Groq
  │  16 kHz audio          │           └── PostgreSQL (state after every step)
  └────────────────────────┴── Deepgram
```

```
apps/web/        Next.js site
  src/features/    setup, interview (live screen), report
services/api/    FastAPI backend
  app/graph/       interview workflow and decision rules
  app/prompts/v1/  every prompt, versioned
  app/providers/   language model, transcription and voice adapters
  app/services/    voice turns, reports, retention
deploy/          Caddy configuration
```

**Each answer goes through three separate prompts.** The evaluator scores it, the planner proposes what to do next, and the interviewer words the question. Plain code in `app/graph/policy.py` then checks the planner's proposal: difficulty moves one level at a time and only with evidence, questions don't repeat, topics have a follow-up limit, and time always wins.

**Scores are calculated in code** from the evaluator's 1 to 5 ratings. A quote is kept as evidence only if it really appears in the answer. The introduction, closing remarks and skipped questions aren't scored. Answers with an unreliable transcript are shown but not counted.

**Interruptions are safe.** State is saved after every step, so an interview continues after a reload or a server restart. The clock stops while the browser is disconnected.

**When a service fails,** the interview carries on: the other Groq model, then questions from the plan; Groq speech instead of Deepgram; then text on screen and typed answers.

## Privacy

- Voice, answers and resume text are sent to Groq and Deepgram. Candidates are told and must agree before starting.
- Recordings are never written to disk unless you set `AUDIO_RETENTION_HOURS`. Only a resume's text is stored, not the file.
- Deleting an interview from History removes its answers, scores, report, recordings, saved state and resume.
- Deepgram's model improvement program is switched off by default (`DEEPGRAM_OPT_OUT=true`).
- Groq says it doesn't retain API data by default, except where needed for reliability or abuse checks. You can turn on zero data retention in [its data controls](https://console.groq.com/settings/data-controls).
- There are no accounts. A signed cookie ties interviews to one browser, so clearing cookies loses access to them.
- API keys stay on the server.

## Limits and cost

Groq's free plan limits each model to 10 requests and 8,000 tokens a minute, and 100 requests and 200,000 tokens a day. Limits differ between accounts, so compare yours at [console.groq.com/settings/limits](https://console.groq.com/settings/limits) and update the `LLM_*_PER_*` values in `.env`. `make live` checks them for you.

The app counts its own use and warns before an interview that may not fit. If quota runs out midway, the interview continues with planned questions, but some answers may not be scored.

Deepgram costs roughly $0.25 for each 30-minute interview, taken from the credit.

To raise the limits, use a paid Groq plan or another provider, then update the limits in `.env`.

**Run one API process only.** Live interviews and rate limits are held in memory, so a second process would break both.

## Change or add providers

**Language model.** Any OpenAI-compatible service that supports strict JSON schemas works without code changes. Set `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_PRIMARY`, `LLM_MODEL_FAST` and the limits. For anything else, implement `LLMProvider` from `app/providers/llm/base.py` and return it from `build_llm` in `app/providers/factory.py`.

**Transcription.** Implement `SttProvider` from `app/providers/stt/base.py`, then:

1. Add its name to `SttProvider` in `app/config.py`, with its settings.
2. Return it from `build_stt` in `app/providers/factory.py`.

Audio arrives as 16 kHz mono 16-bit PCM. If the service has no live streaming, return `BufferedStream(self, keyterms)` from `open_stream`; pauses are then detected from volume. `stt/groq.py` is a short example.

**Voice.** Implement `TtsProvider` from `app/providers/tts/base.py` and register it the same way in `build_tts`. Use `split_text` if the service limits text length.

**Prompts.** Copy `app/prompts/v1` to `v2`, edit it, and set `PROMPT_VERSION=v2`. The version used is stored with each evaluation.

## Troubleshooting

| Problem | What to do |
|---|---|
| "The interview server can't be reached" | Check that `make api` is running on port 8000. |
| "The server is missing GROQ_API_KEY" | Add it to `.env` in the top folder and restart the API. |
| Every request fails with 403, or the interview never connects | Add the exact address you open, including the port, to `ALLOWED_ORIGINS`. In Docker, set `PUBLIC_URL`. |
| Microphone access is blocked | Allow it in the browser's site settings. The page must be on localhost or HTTPS. |
| The question is silent | Press Play. Some browsers block sound after a page reload until you click. |
| Answers end too early | Raise `ANSWER_SILENCE_SECONDS`, or turn off Hands-free on the interview screen. |
| "Today's free AI quota is used up" | It resets over the next 24 hours. Use a shorter interview or another provider. |
| Transcripts are often flagged | Use a headset, or lower `STT_LOW_CONFIDENCE_THRESHOLD`. |
| "Too little text was found" in a resume | The PDF is probably a scan. Export it again from the original document. |
| `role "..." does not exist` from Postgres | Set `DATABASE_URL` to a user that exists, for example `postgresql://postgres@localhost:5432/samvadah`. |
| Docker can't pull or build | Check that Docker is running, and that ports 8080 and 8443 are free or changed in `.env`. |

Interactive API documentation is at <http://localhost:8000/docs> while the API runs in development.
