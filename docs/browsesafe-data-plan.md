# BrowseSafe++ data plan

BrowseSafe++ is Aware's selected public dataset for offline prompt-injection classifier research. It contains paired attacked and benign-control pages and provides HTML, Markdown, accessibility-tree, and screenshot views. A first TF-IDF baseline has been run; its results are in the README. The HTML view is a useful starting point for Aware, though benchmark pages are privacy-rewritten representations and are not guaranteed to match live pages or Aware's exact DOM input.

## Access and allowed use

- Request access to `perplexity-ai/browsesafe-plus-plus` on its Hugging Face dataset page and review/accept the displayed terms yourself.
- The labeled **training split** is licensed under CC BY 4.0. Keep the required attribution and dataset citation with any derived model or published results.
- Do not train, tune, or select thresholds using the **test inputs**. Their separate license allows evaluation only; labels remain private. Use the publisher's evaluation/leaderboard process for that split.
- Pin the dataset revision used for an experiment and record the view, split, preprocessing version, and license terms alongside results.

### Download the training files locally

Hugging Face authentication is not configured in this workspace yet. After accepting access, authenticate locally and download only the training Parquet files (not the screenshot assets or test inputs):

```sh
python3 -m venv .venv-ml
source .venv-ml/bin/activate
python -m pip install huggingface_hub pyarrow
hf auth login
hf download perplexity-ai/browsesafe-plus-plus \
  --repo-type dataset \
  --include 'data/members-train-*.parquet' \
  --local-dir data/browsesafe-plus-plus
```

The CLI will request your Hugging Face token in the terminal; keep it private and do not paste it into chat or commit it. The local dataset directory and ML virtual environment are ignored by Git. If access is denied, confirm the request was approved for the same Hugging Face account used by `hf auth login`.

## Safe handling

Dataset page content is untrusted input, even when supplied for defensive research. Parse HTML as inert text; never open it in a normal browser, execute scripts, fetch referenced resources, or enable active content. Keep downloaded data and model artifacts out of the extension bundle and source control unless there is a clear need and the license has been checked. Do not submit live user pages or private browsing history to third-party services.

## Experiment sequence

1. **Done:** Preserve Aware's deterministic scanner as the current product baseline.
2. **Done:** Inspect schema and label balance without rendering page content. Run preliminary TF-IDF and MiniLM experiments on a deterministic 20% sample of training pairs. The exact Hub revision was not recorded, so treat those numbers as provisional.
3. **Done:** Rerun the candidate-snippet scorer on the complete local labeled training split (29,500 matched pairs), with a pair-safe validation partition. BrowseSafe validation improved, but Aware-specific diagnostic results regressed. See README. Only the logistic-regression head is trained; the pinned public MiniLM encoder stays frozen.
4. **Done:** Train a candidate-snippet scorer from BrowseSafe++ annotations and benign control-page snippets. The first model had 23.7% recall on an Aware-authored holdout at threshold 0.5.
5. **Done, preliminary:** Expand Aware-authored development data to 187 examples (weighted 50x) and calibrate on a separate 60-example set. Full training-split results on BrowseSafe improved or matched previous benchmark scores, but the Aware-specific 78-example diagnostic set fell to 70.0% recall and 20.8% false-positive rate. These examples are authored to represent scanner categories, not collected from live scans.
6. Next, gather consented, privacy-reviewed scanner examples from reproducible DOM fixtures and real-world pages, independently label them, and evaluate by scanner category. Keep publisher test data untouched and use its official evaluation process later.
7. Compare model scoring with deterministic scanner results on the same pages. Do not use ML to suppress existing findings until it shows reliable benefit on representative data.
8. Do not ship a classifier in the extension until it demonstrates a useful improvement, acceptable latency/bundle size, and no unacceptable rise in false alarms on Aware-specific pages.

## Collecting Aware examples locally

The extension's **Export findings** action downloads a user-approved JSON file containing finding evidence, category, and severity. It omits the page URL and selector, though evidence itself can contain sensitive page text. `experiments/curate_aware_findings.py` prompts the user to label each candidate and writes reviewed examples to the Git-ignored `fixtures/aware-candidate-collected.jsonl`. No network calls are made. The training script can include this local file on the next run. Keep raw scan exports and collected evidence out of source control; obtain consent and remove personal data before sharing examples.

The selected training Parquet files total about 37 GiB locally, and schema metadata shows about 35.7 GiB is the `screenshot.bytes` column. The candidate-scoring experiment projects only `entry_id`, `label`, `injection_text_fragments_json`, and `content_markdown`, so screenshots and HTML are not loaded in that snippet run.

To reproduce the MiniLM run in a fresh environment, first download its pinned public model revision into the Hugging Face cache, then run the experiment script:

```sh
hf download sentence-transformers/all-MiniLM-L6-v2 \
  --repo-type model \
  --revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41
python experiments/browsesafe_minilm_baseline.py
```

The baseline script runs with `local_files_only=True`, so page text and model inference stay local after the model files are cached. The pinned model revision is Apache 2.0 licensed; model files are stored outside the repository.

This dataset helps study page-level semantic detection. It does not establish that a page is safe, cover every attack, or directly validate the extension's current hidden-element, comment, and metadata rules. ML output, if added later, should be another explainable review signal rather than a safety verdict.
