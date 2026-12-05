# Real Source

Real Source is a static Hebrew text utility hosted on GitHub Pages, with a separate
Python API for multilingual lexical and semantic text comparison. The API uses
free, locally executed models; it does not require paid API keys.

## Architecture

- `index.html` remains the GitHub Pages frontend and public Telegram preview reader.
- `realsource/api.py` serves `/healthz`, `POST /compare`, and
  `POST /extract-facts`.
- `realsource/fact_extraction.py` extracts explicitly stated facts from already
  fetched Telegram posts with deterministic Python rules. It does not download
  model weights or require extra dependencies, so it remains suitable for the
  Render Free service.
- `config.json` controls model names, scoring weights, matching thresholds, and
  segment limits. Environment variables override the deployment-sensitive values.
- `api-config.js` contains the public API base URL used by the static frontend.
  Update `window.REAL_SOURCE_API_URL` after deploying the Render service.
- The default embedding model is the int8 ONNX conversion
  `Xenova/multilingual-e5-small`, based on the MIT-licensed multilingual E5-small
  model. It runs with ONNX Runtime and the lightweight `tokenizers` library,
  avoiding Transformers and PyTorch imports for the default Render Free
  configuration. The default `requirements.txt` avoids installing PyTorch and
  its large CUDA dependencies.
- Other configured embedding models and NLI use Sentence-Transformers, provided
  separately in `requirements-models.txt`. In particular,
  MPNet remains available for a larger instance but is not suitable for the
  Render Free 512 MB memory limit.
- NLI is optional and disabled by default. Enabling it requires `NLI_ENABLED=true`
  and an instance with enough memory for the configured cross-encoder.

Telegram dates are compared as inclusive UTC calendar dates from the timestamp in
each public post's Telegram HTML. The frontend requests HTML from Jina Reader
because its Markdown output can omit post dates. The public preview may still omit
posts or times. A high lexical or semantic score is not proof of agreement,
entailment, factual accuracy, or reliability; entity extraction is heuristic.

## Run locally

Use Python 3.11. From PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn realsource.api:app --host 127.0.0.1 --port 8000
```

The model downloads from its public Hugging Face repository when first needed.
Set `CACHE_DIR` to a writable directory to control the SQLite embedding cache and
the Hugging Face model cache. Cached embeddings survive process restarts while the
directory persists. The default ONNX model and tokenizer download from Hugging
Face the first time they are needed.

Example request:

```powershell
$body = @{
  text_a = "הצעה אושרה ברוב של 12 קולות."
  text_b = "ההצעה התקבלה עם 12 קולות בעד."
  check_contradictions = $false
} | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1:8000/compare -Method Post `
  -ContentType "application/json" -Body $body
```

The frontend expects the deployed API to allow the GitHub Pages origin through
`ALLOWED_ORIGINS` (comma-separated for multiple origins). Do not put secret tokens
in the frontend; the current local-model API requires none.

## Render deployment

The root `render.yaml` describes a Render Free Python web service. Create the
service from the repository and wait for its `/healthz` check to pass. Then set
`window.REAL_SOURCE_API_URL` in `api-config.js` to the Render HTTPS base URL,
without a trailing slash, and publish that frontend change to GitHub Pages.

Free instances have limited CPU and RAM, cold starts, and ephemeral storage. The
semantic model is only loaded when the instance meets its configured memory
minimum. On a Render Free instance (512 MB), comparisons automatically use a
clearly labeled lexical-only mode instead of attempting to load the model and
restarting the service. That mode does not analyze meaning or contradictions.
ONNX inference processes at most four segments per batch and disables ONNX Runtime
memory arenas to reduce peak RAM use when semantic inference is available.
The SQLite and Hugging Face caches are lost when an ephemeral instance is replaced;
use a persistent disk or paid plan if persistent caching is required. The API
limits concurrent inference to one request per process and performs inference in
a worker thread so the event loop remains responsive. For more demanding models or NLI, install the optional dependencies with
`python -m pip install -r requirements-models.txt` and upgrade memory before
changing `EMBEDDING_MODEL`, `MPNET_MODEL`, or `NLI_MODEL`. The default model runtime can be configured with
`ONNX_MODEL`, `ONNX_MODEL_FILE`, `ONNX_MODEL_REVISION`, and
`ONNX_MAX_SEQ_LENGTH`; non-ONNX model names are loaded through
Sentence-Transformers.

## Compare files and export reports

Provide two UTF-8 files. The CLI prints a Hebrew report and writes both Markdown
and JSON files under `reports/` by default:

```powershell
python compare.py --text-a source.txt --text-b reference.txt
python compare.py --text-a source.txt --text-b reference.txt --nli
python compare.py --text-a source.txt --text-b reference.txt `
  --model sentence-transformers/paraphrase-multilingual-mpnet-base-v2 `
  --output-dir reports --name election-coverage
```

`--nli` and `--check-contradictions` are aliases. NLI must also be enabled in the
server environment and may not fit on the Free instance.

The API request accepts `text_a`, `text_b`, optional sentence/post arrays named
`segments_a` and `segments_b` (each segment may include `date`, `url`, and
`post_id`), `check_contradictions`, and an optional configured `embedding_model`.
The response contains the weighted score, five-star rating, Hebrew category,
TF-IDF and semantic scores, coverage, top aligned segments, unmatched segments,
entity differences, optional NLI labels, and the disclaimer.
The five-star meter uses these score bands: עד 10%, מעל 10% ועד 20%,
מעל 20% ועד 30%, מעל 30% ועד 50%, and מעל 50% ועד 100%. A score exactly on
a boundary stays in the lower band.

## Extract facts from Telegram posts

After loading posts in the Telegram panel, select **חלץ עובדות מהפוסטים**.
The browser sends only those already-loaded post texts and their source metadata
to `POST /extract-facts`; this endpoint does not fetch Telegram content. Results
include typed fact records, source quotes, character offsets into the original
post, confidence, extraction origin, quote/value verification, categories not
found, and possible date conflicts. The UI displays the results in Hebrew and
offers a JSON download.

The extractor is deliberately deterministic and rules-only to fit the current
Render Free memory limit. It normalizes niqqud, common quote/dash forms, and
Hebrew final letters for matching while preserving source text and offsets.
Hebrew prefixes are retained. It recognizes numeric and written dates, times,
numbers, common units/currency/percentages, Israeli mobile phone numbers, a
small explicit list of organizations and places, people following explicit
role titles, and a bounded list of event/relation patterns. Long sentences are
processed in overlapping chunks and duplicate matches are removed.

This is not Dicta NER, syntactic parsing, extractive QA, or NLI. Names, places,
and relations outside the explicit patterns may not be found; implicit facts
are not guessed. “אומת” means only that the quote and extracted value
appear in the submitted text—it does not verify the real-world truth or
entailment of a claim. Suspected date conflicts are rule-based hints and need
human review.

### Evaluate against a labeled gold set

Create a UTF-8 JSON file with representative texts and their expected facts.
Fact types are `people`, `organizations`, `locations`, `dates`, `quantities`,
`events`, and `relations`; matching is exact after Hebrew normalization:

```json
{
  "examples": [
    {
      "text": "הכנסת אישרה 12 הצעות ב-3 בדצמבר.",
      "facts": [
        {"type": "organizations", "value": "הכנסת"},
        {"type": "quantities", "value": "12"},
        {"type": "dates", "value": "3 בדצמבר"}
      ]
    }
  ]
}
```

Run `python evaluate_facts.py labeled_facts.json` to print precision and recall
separately for every fact type. Include 10–20 manually checked representative
texts before using those metrics to tune extraction rules.

## Calibration

Create a UTF-8 CSV with the exact columns `text_a,text_b,label`. Labels may be the
category identifiers (`same_topic_same_claim`, `same_topic_with_differences`,
`partially_related`, `unrelated`) or their Hebrew display labels:

```csv
text_a,text_b,label
"הצעה אושרה ב-12 קולות","ההצעה התקבלה עם 12 תומכים",same_topic_same_claim
"הדיון יתקיים ביום שני","הדיון נדחה ליום שלישי",same_topic_with_differences
```

Run:

```powershell
python calibrate.py labeled_pairs.csv
```

Calibration runs the configured local model for each pair, reports category score
distributions, searches normalized weights in 0.1 increments, and suggests
threshold boundaries when adjacent categories have examples. Treat the results as
guidance only; evaluate proposed changes on a separate, representative labeled
sample before updating `config.json`.

## Tests

```powershell
python -m pytest
```

Core tests use deterministic fake embedding backends and do not download models.
The runtime dependencies are listed in `requirements.txt`.
