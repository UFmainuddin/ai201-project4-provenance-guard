import json
import math
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template_string, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

try:
    from groq import Groq
except ImportError:  # pragma: no cover
    Groq = None


load_dotenv()

DATA_DIR = Path("data")
LOG_PATH = DATA_DIR / "audit_log.json"
MODEL_NAME = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
USE_GROQ = os.getenv("PROVENANCE_USE_GROQ", "true").lower() != "false"

LABELS = {
    "likely_ai": (
        "This post is likely AI-generated. Our review found strong signs of AI writing, "
        "so readers should treat the authorship as uncertain unless the creator provides more context."
    ),
    "uncertain": (
        "We are not sure how this post was made. Some signals point in different directions, "
        "so readers should avoid assuming it is fully AI-generated or fully human-written."
    ),
    "likely_human": (
        "This post is likely human-written. Our review found strong signs of personal human writing, "
        "but this label is not a guarantee."
    ),
}


def create_app():
    app = Flask(__name__)
    limiter = Limiter(
        get_remote_address,
        app=app,
        default_limits=[],
        storage_uri="memory://",
    )

    @app.get("/")
    def index():
        return render_template_string(INDEX_HTML)

    @app.post("/submit")
    @limiter.limit("10 per minute;100 per day")
    def submit():
        payload = request.get_json(silent=True) or {}
        text = str(payload.get("text", "")).strip()
        creator_id = str(payload.get("creator_id", "")).strip()

        if not text or not creator_id:
            return jsonify({"error": "text and creator_id are required"}), 400

        content_id = str(uuid.uuid4())
        llm_result = llm_detection_signal(text)
        style_result = stylometric_signal(text)
        confidence = combine_scores(llm_result["score"], style_result["score"])
        attribution = attribution_from_score(confidence)
        label = LABELS[attribution]

        entry = {
            "event": "classification",
            "timestamp": utc_now(),
            "content_id": content_id,
            "creator_id": creator_id,
            "attribution": attribution,
            "confidence": confidence,
            "label": label,
            "status": "classified",
            "signals": {
                "llm": llm_result,
                "stylometric": style_result,
            },
            "text_preview": text[:120],
        }
        append_log(entry)

        return jsonify(
            {
                "content_id": content_id,
                "attribution": attribution,
                "confidence": confidence,
                "label": label,
                "status": "classified",
                "signals": entry["signals"],
            }
        )

    @app.post("/appeal")
    def appeal():
        payload = request.get_json(silent=True) or {}
        content_id = str(payload.get("content_id", "")).strip()
        creator_reasoning = str(payload.get("creator_reasoning", "")).strip()

        if not content_id or not creator_reasoning:
            return jsonify({"error": "content_id and creator_reasoning are required"}), 400

        entries = read_log()
        original = next(
            (
                item
                for item in reversed(entries)
                if item.get("event") == "classification"
                and item.get("content_id") == content_id
            ),
            None,
        )
        if original is None:
            return jsonify({"error": "content_id was not found"}), 404

        entry = {
            "event": "appeal",
            "timestamp": utc_now(),
            "content_id": content_id,
            "creator_id": original.get("creator_id"),
            "attribution": original.get("attribution"),
            "confidence": original.get("confidence"),
            "status": "under_review",
            "appeal_reasoning": creator_reasoning,
            "original_decision": {
                "timestamp": original.get("timestamp"),
                "attribution": original.get("attribution"),
                "confidence": original.get("confidence"),
                "signals": original.get("signals"),
            },
        }
        append_log(entry)

        return jsonify(
            {
                "content_id": content_id,
                "message": "Appeal received. The content is now under review.",
                "status": "under_review",
                "appeal_reasoning": creator_reasoning,
            }
        )

    @app.get("/log")
    def get_log():
        limit = request.args.get("limit", default=20, type=int)
        entries = read_log()
        return jsonify({"entries": entries[-limit:]})

    @app.get("/analytics")
    def analytics():
        entries = read_log()
        classifications = [e for e in entries if e.get("event") == "classification"]
        appeals = [e for e in entries if e.get("event") == "appeal"]
        counts = {"likely_ai": 0, "uncertain": 0, "likely_human": 0}
        for entry in classifications:
            counts[entry.get("attribution", "uncertain")] = counts.get(entry.get("attribution"), 0) + 1

        average_confidence = 0
        if classifications:
            average_confidence = round(
                sum(float(e.get("confidence", 0)) for e in classifications) / len(classifications),
                3,
            )

        return jsonify(
            {
                "classification_count": len(classifications),
                "appeal_count": len(appeals),
                "appeal_rate": round(len(appeals) / len(classifications), 3)
                if classifications
                else 0,
                "attribution_counts": counts,
                "average_confidence": average_confidence,
            }
        )

    return app


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def read_log():
    if not LOG_PATH.exists():
        return []
    with LOG_PATH.open("r", encoding="utf-8") as file:
        return json.load(file)


def append_log(entry):
    DATA_DIR.mkdir(exist_ok=True)
    entries = read_log()
    entries.append(entry)
    with LOG_PATH.open("w", encoding="utf-8") as file:
        json.dump(entries, file, indent=2)


def llm_detection_signal(text):
    fallback = local_semantic_signal(text)
    api_key = os.getenv("GROQ_API_KEY")
    if not USE_GROQ or not api_key or Groq is None:
        return fallback

    prompt = (
        "You are one signal in an authorship transparency system. "
        "Score whether the writing is AI-generated. Return only JSON with keys "
        "score, attribution, and reasoning. score must be 0.0 for very human-like "
        "and 1.0 for very AI-like. Keep reasoning under 20 words.\n\n"
        f"Text:\n{text[:4000]}"
    )

    try:
        client = Groq(api_key=api_key)
        completion = client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {
                    "role": "system",
                    "content": "Return strict JSON. Do not include markdown.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=120,
        )
        raw = completion.choices[0].message.content or "{}"
        data = json.loads(extract_json(raw))
        score = clamp(float(data.get("score", fallback["score"])))
        return {
            "score": score,
            "attribution": attribution_from_score(score),
            "reasoning": str(data.get("reasoning", "Groq classification completed.")),
            "source": "groq",
        }
    except Exception as exc:
        fallback["reasoning"] = f"Groq unavailable; used local fallback. {type(exc).__name__}"
        return fallback


def extract_json(text):
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    return match.group(0) if match else text


def local_semantic_signal(text):
    lower = text.lower()
    ai_markers = [
        "it is important to note",
        "transformative",
        "paradigm shift",
        "furthermore",
        "in conclusion",
        "stakeholders",
        "responsible deployment",
        "numerous benefits",
    ]
    personal_markers = [
        "i ",
        "my ",
        "honestly",
        "ok so",
        "lol",
        "kinda",
        "probably",
        "way too",
    ]
    ai_hits = sum(1 for marker in ai_markers if marker in lower)
    personal_hits = sum(1 for marker in personal_markers if marker in lower)
    score = 0.5 + (ai_hits * 0.08) - (personal_hits * 0.06)
    return {
        "score": round(clamp(score), 3),
        "attribution": attribution_from_score(score),
        "reasoning": "Local semantic markers were used.",
        "source": "local_fallback",
    }


def stylometric_signal(text):
    sentences = split_sentences(text)
    words = re.findall(r"[A-Za-z']+", text.lower())
    word_count = len(words)
    unique_count = len(set(words))
    sentence_lengths = [len(re.findall(r"[A-Za-z']+", sentence)) for sentence in sentences]

    if word_count == 0:
        return {
            "score": 0.5,
            "attribution": "uncertain",
            "reasoning": "No words were available for style analysis.",
            "metrics": {},
        }

    avg_sentence_length = sum(sentence_lengths) / max(len(sentence_lengths), 1)
    variance = (
        sum((length - avg_sentence_length) ** 2 for length in sentence_lengths)
        / max(len(sentence_lengths), 1)
    )
    type_token_ratio = unique_count / word_count
    punctuation_density = len(re.findall(r"[!?;:]", text)) / max(word_count, 1)
    contraction_count = len(re.findall(r"\b\w+'\w+\b", text.lower()))

    uniformity_score = 1 - min(variance / 80, 1)
    vocabulary_score = 1 - min(max(type_token_ratio - 0.35, 0) / 0.45, 1)
    punctuation_score = 1 - min(punctuation_density / 0.08, 1)
    contraction_penalty = min(contraction_count / 4, 0.2)

    score = (uniformity_score * 0.42) + (vocabulary_score * 0.28) + (punctuation_score * 0.30)
    score = clamp(score - contraction_penalty)

    return {
        "score": round(score, 3),
        "attribution": attribution_from_score(score),
        "reasoning": "Measured sentence uniformity, vocabulary diversity, and punctuation variation.",
        "metrics": {
            "word_count": word_count,
            "sentence_count": len(sentences),
            "sentence_length_variance": round(variance, 3),
            "type_token_ratio": round(type_token_ratio, 3),
            "punctuation_density": round(punctuation_density, 3),
        },
    }


def split_sentences(text):
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    return sentences or [text]


def combine_scores(llm_score, style_score):
    combined = (float(llm_score) * 0.65) + (float(style_score) * 0.35)
    return round(clamp(combined), 3)


def attribution_from_score(score):
    if score >= 0.72:
        return "likely_ai"
    if score <= 0.35:
        return "likely_human"
    return "uncertain"


def clamp(value):
    if math.isnan(value):
        return 0.5
    return max(0.0, min(1.0, value))


INDEX_HTML = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Provenance Guard</title>
  <style>
    body { font-family: Arial, sans-serif; margin: 0; background: #f6f7f9; color: #1b1f24; }
    main { max-width: 920px; margin: 0 auto; padding: 32px 18px; }
    textarea, input { width: 100%; box-sizing: border-box; margin: 8px 0 14px; padding: 12px; border: 1px solid #b8c0cc; border-radius: 6px; font: inherit; }
    textarea { min-height: 170px; }
    button { background: #155eef; color: white; border: 0; border-radius: 6px; padding: 11px 16px; font-weight: 700; cursor: pointer; }
    section { background: white; border: 1px solid #dde2ea; border-radius: 8px; padding: 18px; margin-top: 16px; }
    pre { white-space: pre-wrap; background: #101828; color: #f9fafb; padding: 14px; border-radius: 6px; overflow-x: auto; }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
    @media (max-width: 720px) { .row { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
<main>
  <h1>Provenance Guard</h1>
  <section>
    <label>Creator ID</label>
    <input id="creator" value="demo-user-1">
    <label>Text to review</label>
    <textarea id="text">Artificial intelligence represents a transformative paradigm shift in modern society. It is important to note that while the benefits of AI are numerous, stakeholders must collaborate to ensure responsible deployment.</textarea>
    <button onclick="submitText()">Review Text</button>
  </section>
  <div class="row">
    <section>
      <h2>Result</h2>
      <pre id="result">Submit text to see a label.</pre>
    </section>
    <section>
      <h2>Appeal</h2>
      <input id="contentId" placeholder="content_id from result">
      <textarea id="reason">I wrote this myself and can provide drafts.</textarea>
      <button onclick="submitAppeal()">Submit Appeal</button>
    </section>
  </div>
  <section>
    <h2>Audit Log</h2>
    <button onclick="loadLog()">Refresh Log</button>
    <pre id="log">No log loaded yet.</pre>
  </section>
</main>
<script>
async function submitText() {
  const res = await fetch('/submit', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({creator_id: creator.value, text: text.value})
  });
  const data = await res.json();
  result.textContent = JSON.stringify(data, null, 2);
  if (data.content_id) contentId.value = data.content_id;
  loadLog();
}
async function submitAppeal() {
  const res = await fetch('/appeal', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({content_id: contentId.value, creator_reasoning: reason.value})
  });
  result.textContent = JSON.stringify(await res.json(), null, 2);
  loadLog();
}
async function loadLog() {
  const res = await fetch('/log?limit=5');
  log.textContent = JSON.stringify(await res.json(), null, 2);
}
</script>
</body>
</html>
"""


app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
