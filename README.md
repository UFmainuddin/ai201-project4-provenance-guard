# Provenance Guard

Provenance Guard is a Flask backend for a creative writing platform. It reviews a text submission, estimates if the text looks AI-generated or human-written, gives a confidence score, shows a reader-friendly transparency label, and lets the creator appeal the result.

## Run the Project

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open `http://localhost:5000` to use the simple web interface.

The API also works with curl:

```bash
curl -s -X POST http://localhost:5000/submit ^
  -H "Content-Type: application/json" ^
  -d "{\"creator_id\":\"test-user-1\",\"text\":\"Artificial intelligence represents a transformative paradigm shift in modern society.\"}"
```

## Codebase Map

| File | Role |
| --- | --- |
| `app.py` | Flask app, routes, detection signals, scoring, labels, rate limiting, audit log, and web interface. |
| `planning.md` | Project plan, architecture diagram, signal design, uncertainty thresholds, appeal plan, and AI tool plan. |
| `requirements.txt` | Python dependencies for Flask, Flask-Limiter, Groq, and dotenv. |
| `.gitignore` | Keeps `.env`, `.venv`, Python cache files, and local audit data out of git. |

Data flow for a submission:

1. The client sends `creator_id` and `text` to `POST /submit`.
2. The app runs the LLM signal and the stylometric signal.
3. The app combines both scores into one confidence score.
4. The app maps the score to `likely_ai`, `uncertain`, or `likely_human`.
5. The app returns the transparency label and writes a structured audit log entry.

## Architecture Overview

```text
POST /submit
  -> LLM signal
  -> stylometric signal
  -> weighted confidence score
  -> transparency label
  -> structured audit log
  -> JSON response

POST /appeal
  -> find original content_id
  -> write appeal entry with status under_review
  -> JSON confirmation
```

The audit log is stored as JSON at `data/audit_log.json` while the app is running locally. The `GET /log` endpoint returns recent entries for grading and demo evidence.

## Detection Signals

The system uses two distinct signals.

| Signal | What it measures | Why I chose it | What it misses |
| --- | --- | --- | --- |
| LLM classification | Overall tone, flow, and AI-like writing patterns. | It can judge meaning and style together. | It can be wrong on polished human writing, short samples, or edited AI text. |
| Stylometric heuristics | Sentence length variance, vocabulary diversity, punctuation density, and contractions. | It is transparent and independent from the LLM. | Poems, formal essays, and very short posts can confuse it. |

The Groq signal uses `llama-3.3-70b-versatile` when `GROQ_API_KEY` is present. If Groq is not available during local testing, the app uses a local fallback so the demo still works.

## Confidence Scoring

Each signal returns a score from `0.0` to `1.0`.

- `0.0` means very human-like.
- `1.0` means very AI-like.

The combined score is:

```text
combined_score = (llm_score * 0.65) + (stylometric_score * 0.35)
```

Score ranges:

| Score range | Result |
| --- | --- |
| `0.00` to `0.35` | `likely_human` |
| `0.36` to `0.71` | `uncertain` |
| `0.72` to `1.00` | `likely_ai` |

I used a wide uncertain range because false positives are harmful for creators. A human writer should not get a strong AI label unless both signals are strong enough.

Validation examples from local test runs:

| Example | Result | Confidence |
| --- | --- | --- |
| Formal AI-like paragraph about AI as a transformative paradigm shift | `likely_ai` | `0.796` |
| Casual personal review of a ramen place | `likely_human` | `0.166` |
| Borderline remote work paragraph | `uncertain` | `0.428` |

These scores are meaningfully different. The AI-like text is high, the casual human text is low, and the mixed example stays uncertain.

## Transparency Labels

| Variant | Exact label text |
| --- | --- |
| High-confidence AI | "This post is likely AI-generated. Our review found strong signs of AI writing, so readers should treat the authorship as uncertain unless the creator provides more context." |
| Uncertain | "We are not sure how this post was made. Some signals point in different directions, so readers should avoid assuming it is fully AI-generated or fully human-written." |
| High-confidence human | "This post is likely human-written. Our review found strong signs of personal human writing, but this label is not a guarantee." |

The labels use plain language. They do not use technical words like logits or classifier output.

## Appeals Workflow

Creators can appeal with:

```json
{
  "content_id": "paste-content-id-here",
  "creator_reasoning": "I wrote this myself and can provide drafts and notes."
}
```

The app writes a new audit log entry with:

- `event: "appeal"`
- `status: "under_review"`
- the creator's reasoning
- the original decision and signal scores

Example response:

```json
{
  "appeal_reasoning": "I wrote this myself and can provide drafts and notes.",
  "content_id": "d7bb7453-4fcc-4bab-9f5d-39600f4000e0",
  "message": "Appeal received. The content is now under review.",
  "status": "under_review"
}
```

## Rate Limiting

`POST /submit` is limited to:

```text
10 per minute
100 per day
```

Reasoning: a normal writer may submit a few pieces or drafts in a short time, so 10 per minute is enough for real use. A script trying to flood the endpoint will hit the limit quickly. The daily limit also slows repeated abuse from the same client.

Rate limit test output:

```text
200
200
200
200
200
200
200
200
200
200
429
429
```

## Audit Log Evidence

The app returns structured log entries from `GET /log`. Example entries:

```json
[
  {
    "event": "classification",
    "timestamp": "2026-06-29T03:07:36.711294Z",
    "content_id": "d7bb7453-4fcc-4bab-9f5d-39600f4000e0",
    "creator_id": "demo-ai",
    "attribution": "likely_ai",
    "confidence": 0.796,
    "status": "classified",
    "signals": {
      "llm": {"score": 0.92, "attribution": "likely_ai"},
      "stylometric": {"score": 0.565, "attribution": "uncertain"}
    }
  },
  {
    "event": "classification",
    "timestamp": "2026-06-29T03:07:36.715421Z",
    "content_id": "3bbb600f-e30a-4af8-82ab-5e6e036b0a28",
    "creator_id": "demo-human",
    "attribution": "likely_human",
    "confidence": 0.166,
    "status": "classified",
    "signals": {
      "llm": {"score": 0.14, "attribution": "likely_human"},
      "stylometric": {"score": 0.215, "attribution": "likely_human"}
    }
  },
  {
    "event": "appeal",
    "timestamp": "2026-06-29T03:07:36.751680Z",
    "content_id": "d7bb7453-4fcc-4bab-9f5d-39600f4000e0",
    "creator_id": "demo-ai",
    "attribution": "likely_ai",
    "confidence": 0.796,
    "status": "under_review",
    "appeal_reasoning": "I wrote this myself and can provide drafts and notes."
  }
]
```

## Bonus Features

Deployed interface: `GET /` serves a working browser interface. It accepts a new post, displays the predicted label and confidence score, supports appeals, and shows the audit log.

Analytics dashboard API: `GET /analytics` returns classification count, appeal count, appeal rate, attribution counts, and average confidence.

## Known Limitations

Formal academic writing may be misclassified as AI-like. This happens because formal writing often has smooth sentence structure, neutral tone, and low punctuation variation. Those properties can raise the stylometric score.

Poems may also be difficult. Repetition, short lines, and unusual punctuation can make the metrics unstable.

Very short text is another weak case. A one-sentence post does not give enough data for sentence variance or vocabulary diversity.

## Spec Reflection

The spec helped me set score thresholds before writing code. That made the label behavior clear: low scores are likely human, middle scores are uncertain, and high scores are likely AI.

One implementation detail diverged from the plan. The plan focused on Groq as the first signal, but I added a local fallback. I did this so the app still works during demos if the API key is missing, the network is unavailable, or the free tier has an error.

## AI Usage

1. I read the project instructions and grading rubric first. Then I used AI to help turn the requirements into an implementation checklist for `/submit`, `/appeal`, `/log`, rate limiting, planning, labels, and audit log evidence. I reviewed the checklist myself and added a simple web interface and analytics endpoint for extra evidence.

2. I used AI to help generate the Flask implementation from my planning sections. It produced the route structure, signal functions, confidence scoring, label mapping, and audit logging. I reviewed the code and changed the scoring thresholds to keep a wide uncertain range because false positives are worse for creators.

3. I used AI to help organize the README after the main features were working. I revised the documentation to include the exact label text, concrete test results, rate-limit output, and specific limitations tied to the detection signals.

## Walkthrough Checklist

For the short video, show these steps:

1. Start the app with `python app.py`.
2. Open `http://localhost:5000`.
3. Submit AI-like text and show the label and confidence.
4. Submit casual human-like text and show the different score.
5. Submit an appeal and show `status: under_review`.
6. Open `/log` and show the structured audit log.
