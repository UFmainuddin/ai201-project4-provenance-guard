# Provenance Guard Planning

## Problem
Provenance Guard is a backend service for a writing platform. A creator submits text, and the system gives readers a clear authorship label. The system should not pretend AI detection is perfect. It must show uncertainty and let creators appeal.

## Detection Signals
The system uses two signals.

1. LLM classification signal
   - What it measures: the overall style and meaning of the text. It looks for patterns that feel AI-written or human-written.
   - Output: a score from 0.0 to 1.0. A score near 0.0 means more human-like. A score near 1.0 means more AI-like.
   - Why I chose it: an LLM can notice flow, tone, and common AI writing patterns that simple math may miss.
   - What it misses: it can be wrong on polished human writing, edited AI writing, or short samples.

2. Stylometric signal
   - What it measures: sentence length variance, vocabulary diversity, punctuation density, and contractions.
   - Output: a score from 0.0 to 1.0. A high score means the text looks more uniform and AI-like.
   - Why I chose it: AI text often has smooth sentence patterns. Human writing often has more uneven sentence length, punctuation, and informal wording.
   - What it misses: formal human writing can look uniform. A poem or short post can also confuse this signal.

The combined score is weighted like this:

```text
combined_score = (llm_score * 0.65) + (stylometric_score * 0.35)
```

The LLM signal gets more weight because it reads the whole passage. The stylometric signal still matters because it is independent and easy to inspect.

## Uncertainty Representation
The combined score is not a truth score. It is a confidence score for how AI-like the submitted text appears.

Score ranges:

| Score range | Result | Meaning |
| --- | --- | --- |
| 0.00 to 0.35 | likely_human | The system sees strong signs of human writing. |
| 0.36 to 0.71 | uncertain | The signals are weak or mixed. |
| 0.72 to 1.00 | likely_ai | The system sees strong signs of AI writing. |

A score of 0.60 means the text is somewhat AI-like, but not strong enough for a high-confidence AI label. This matters because false positives can hurt creators. The uncertain range is wide on purpose.

## Transparency Label Design
The exact label text is:

| Variant | Exact label text |
| --- | --- |
| High-confidence AI | "This post is likely AI-generated. Our review found strong signs of AI writing, so readers should treat the authorship as uncertain unless the creator provides more context." |
| Uncertain | "We are not sure how this post was made. Some signals point in different directions, so readers should avoid assuming it is fully AI-generated or fully human-written." |
| High-confidence human | "This post is likely human-written. Our review found strong signs of personal human writing, but this label is not a guarantee." |

## Appeals Workflow
A creator can appeal any classification by sending the `content_id` and `creator_reasoning`.

When an appeal is received:

- The system finds the original classification entry.
- The system writes a new audit log entry with `status: "under_review"`.
- The appeal entry includes the creator's reasoning and a copy of the original decision.
- The response confirms that the appeal was received.

A human reviewer would see the original decision, both signal scores, the combined confidence score, and the creator's reasoning.

## Anticipated Edge Cases
1. Formal academic writing may be misclassified as AI-like because it often has smooth sentence structure, low punctuation variation, and a neutral tone.
2. Poems may be misclassified because repetition, short lines, and unusual punctuation can break the stylometric assumptions.
3. Very short posts may get weak scores because there is not enough text for stable sentence or vocabulary metrics.
4. Heavily edited AI output may look human enough to move into the uncertain range.

## Architecture

```text
Submission flow

Client
  |
  | POST /submit with creator_id and text
  v
Flask API
  |
  | raw text
  v
LLM signal --------\
                   | signal scores
Stylometric signal /
  |
  v
Confidence scoring
  |
  | attribution + confidence
  v
Transparency label
  |
  | structured classification entry
  v
Audit log
  |
  v
JSON response to client


Appeal flow

Client
  |
  | POST /appeal with content_id and creator_reasoning
  v
Flask API
  |
  | original decision lookup
  v
Audit log
  |
  | appeal entry with status under_review
  v
JSON confirmation to client
```

The submission flow sends text through two signals, combines the scores, creates a reader label, and records the full decision in the audit log. The appeal flow does not reclassify the text. It changes the content status to under review by writing a structured appeal entry beside the original decision.

## API Plan
| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/` | GET | Simple web interface for testing. |
| `/submit` | POST | Accepts `creator_id` and `text`, then returns attribution, confidence, label text, and signal scores. |
| `/appeal` | POST | Accepts `content_id` and `creator_reasoning`, then records an appeal. |
| `/log` | GET | Returns recent structured audit log entries. |
| `/analytics` | GET | Returns simple metrics for classification counts, appeal rate, and average confidence. |

## AI Tool Plan
M3: Submission endpoint and first signal
- I will give the AI my Detection Signals section, Architecture section, and API Plan.
- I will ask it to help create the Flask app structure, the `POST /submit` route, and the first LLM-based signal function.
- I will check the output by calling the signal with sample text and then testing `/submit`. The response should include `content_id`, `attribution`, `confidence`, and `label`.

M4: Second signal and confidence scoring
- I will give the AI my Detection Signals section, Uncertainty Representation section, and Architecture diagram.
- I will ask it to help create the stylometric signal and the function that combines both signal scores.
- I will test clearly AI-like text, clearly human-like text, and borderline text. I will check that the scores are meaningfully different and that the labels match my thresholds.

M5: Production layer
- I will give the AI my Transparency Label Design section, Appeals Workflow section, and Architecture diagram.
- I will ask it to help create the label mapping, the `POST /appeal` endpoint, structured audit logging, and rate limiting.
- I will verify that all three label variants can appear, an appeal changes the status to `under_review`, `/log` shows at least three structured entries, and too many requests return a `429` response.
