# Aware

Aware is a local-first browser extension prototype for finding web content that may mislead AI agents. It surfaces evidence for a person to review; it does not decide whether a page is malicious or safe.

[Problem](#the-problem) · [Approach](#approach) · [How it works](#how-it-works) · [Results](#results) · [Development](#development) · [Related work](#related-work)

> **Status:** Aware includes manual scanning and opt-in Auto Scan for the Chrome profile where the extension is installed. Results are evidence for a person to review, not a safety guarantee. The separate ML candidate scorer remains an offline experiment and is not part of the extension.

## The problem

AI agents use web pages as information sources. A page can contain instructions or claims that an agent reads even when a person does not see them in the normal page view. Examples include text hidden with CSS, HTML comments, and page metadata. Other attacks use visible wording to steer an agent, so a difference between human-visible and machine-readable content is only one part of the problem.

This is an indirect prompt-injection risk: the page is untrusted input, but an agent may treat its content as instructions while pursuing a user’s task. If the agent also has access to tools or sensitive data, misleading content can have consequences beyond an inaccurate answer.

## Approach

Aware offers a local, explainable scan of the page open in the browser. Manual scanning remains available, and an optional Auto Scan mode can check pages as they load and recheck them when their text or visibility changes. Auto Scan requests optional access to HTTP/HTTPS sites and open tabs; notification access is separately optional. Selecting the mode alone does not grant those permissions. It uses bounded checks to look for:

- Text that is hidden, has no visible area, or is positioned far outside the viewport.
- Instruction-like language in hidden content.
- Instruction-like content in HTML comments or selected metadata fields.

For each finding, Aware shows the observed text, its page location when available, and the reason it was flagged. Scanning runs locally and does not upload page content. Auto Scan keeps a bounded history of page paths, scan times, finding counts, and highest signal levels per tab in Chrome extension storage; it omits query strings, fragments, and evidence snippets. Users can clear the history. The first version uses deterministic checks; machine learning and agent-runtime integrations are possible later steps, after the basic scanner can be evaluated.

## How it works

1. Choose **Manual** to scan the current tab on request, or choose **Auto** to review its behavior, permissions, and local history before opting in.
2. Confirm **Enable Auto Scan** to request optional website and tabs access. Notification access is a separate optional prompt; if denied, scanning still works and Aware uses the toolbar badge and history.
3. In Auto mode, Aware scans open HTTP/HTTPS tabs when enabled, scans new pages after navigation, and debounces rescans when page text or visibility changes. Findings stay local; each tab’s toolbar badge shows scan status and finding count, medium/high findings can trigger notifications, and the popup lists up to 50 recent tab-page summaries. Notification click-through keeps up to 20 single-finding reports in temporary session storage until opened or the browser closes.
4. The scanner inspects the DOM and computed styles locally. It caps the amount of content it examines to keep scans bounded. The popup displays findings with severity, evidence, and location details.

The extension does **not** intercept a separate AI agent’s browser or guarantee that the agent sees Aware’s warnings. Auto Scan operates in the Chrome profile where Aware is installed. Connecting Aware to an agent’s browsing or retrieval path is future work.

## Results

**Verification status:** `npm run build`, `npm run typecheck`, and `git diff --check` pass on the local work. Manual Chrome smoke checks produced a high-severity warning for `hidden-instruction-demo.html`, medium-severity warnings for `metadata-instruction-demo.html` and `comment-instruction-demo.html`, and no findings for `ordinary-metadata.html` or `accessible-content.html`. These five fixture checks are a smoke check, not an accuracy or detection-rate measurement. Auto Scan has also been used across existing and newly opened tabs; broader repeatable browser and fixture evaluation remains future work.

### Preliminary BrowseSafe++ baselines

Two offline classifiers were compared on the same deterministic 20% sample of BrowseSafe++'s labeled training pairs: 4,634 pairs for training and 1,237 pairs for validation. Matched attack/control pages stay together in the split. Both use a 0.5 classification threshold; the publisher's evaluation-only test split was not used.

| Method | Input representation | Accuracy | Attack precision | Attack recall | Attack F1 | Benign false-positive rate | ROC-AUC | Exact pair accuracy |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| TF-IDF word unigrams/bigrams + logistic regression | HTML, up to 16,384 sampled characters | 64.2% | 68.4% | 52.8% | 59.6% | 24.3% | 69.5% | 29.1% |
| Frozen [MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) embeddings + logistic regression | Markdown, four 1,024-character excerpts | 60.5% | 60.9% | 58.7% | 59.8% | 37.7% | 66.5% | 25.8% |

The pretrained encoder did **not** show a useful improvement in this run: its F1 was nearly unchanged, while accuracy, ROC-AUC, pair accuracy, and false-positive rate were worse. This is an early comparison, not a benchmark of Aware's current scanner. The methods use different page views and text coverage, so it is not a controlled comparison of model architecture alone. Both classify whole pages and do not identify evidence locations. The sample comes from the labeled training split, and the exact Hub revision was not captured; treat these results as provisional until rerun with a pinned revision.

The cached MiniLM model occupies about 87 MB. Its timed CPU run took 667.5 seconds (11 minutes, 8 seconds), mostly encoding the sampled page excerpts. This is an offline research measurement on the current development environment, not a Chrome-extension inference benchmark. The encoder revision used was `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`.

Reproduction code: [`experiments/browsesafe_tfidf_baseline.py`](experiments/browsesafe_tfidf_baseline.py) and [`experiments/browsesafe_minilm_baseline.py`](experiments/browsesafe_minilm_baseline.py). Install dependencies from [`requirements-ml.txt`](requirements-ml.txt). Machine-readable outputs stay local under the Git-ignored dataset directory.

### Candidate-snippet scorer experiment

The frozen MiniLM encoder was then trained with a logistic-regression head to score individual snippets: BrowseSafe++ injection-fragment annotations were positive examples, and cue-bearing sentences sampled from matched benign control pages were negative examples. On the initial 20% pair sample, 2,396 held-out injection snippets and 2,474 control snippets produced 96.5% F1 and a 2.4% false-positive rate at threshold 0.5. The experiment was then rerun using the full 29,500-pair labeled training split (28,263 train pairs, 1,237 validation pairs; 111,218 train snippets). This reached **96.4% F1, 95.9% recall, 97.0% precision, and 2.95% false-positive rate** on BrowseSafe validation. Its page aggregation had 99.2% attack recall and 5.2% control-page false-positive rate. The full CPU run took about 10 minutes. The publisher's separate evaluation-only test inputs were not downloaded or used. The local training download did not retain its dataset revision, so this full-split result is not exactly reproducible from a pinned dataset snapshot.

Those benchmark numbers did **not** transfer to Aware's own fixture wording. An initial probe gave three instruction-like fixture snippets scores of 0.15–0.25, below threshold, and scored a benign sentence discussing instruction-like text at 0.90. This prompted a second experiment with a distinct Aware-specific development set and realistic benign hard negatives.

The ML prototype works as a separate second review of the evidence that the deterministic scanner already flagged. Export a scan report from the extension, then score its findings locally:

```sh
.venv-ml/bin/python experiments/score_aware_candidates.py \
  --input ~/Downloads/aware-findings-YYYY-MM-DD.json
```

The output gives each finding an experimental ML review score and indicates whether it crosses the separate calibration threshold. The scorer does not inspect unflagged page text, change scanner severity, clear findings, or label a website safe. The model and report text stay on the device. This is not automatic in the popup yet. On the current Aware-authored diagnostic set, it caught 70% of injection examples and falsely scored 20.8% of benign examples above threshold, so treat disagreement or agreement as an extra clue, not a security decision. Implementation: [`experiments/score_aware_candidates.py`](experiments/score_aware_candidates.py); training: [`experiments/browsesafe_candidate_scoring.py`](experiments/browsesafe_candidate_scoring.py). Model artifacts and page data remain Git-ignored.

#### Aware candidate scorer evaluation

The initial model was poor on a 118-example Aware-authored diagnostic set (38 injection-like, 80 benign): 23.7% recall at threshold 0.5. A later iteration added Aware-authored development examples and a separate calibration set. The diagnostic results informed additional hard-negative coverage, so that 118-example set is no longer considered an untouched holdout for subsequent model versions. It remains useful as a regression probe, not as independent evidence of generalization.

The previous iteration's scores on the 118-example diagnostic set improved (73.7% recall at fixed 0.5), but the set influenced later development examples and is not an untouched holdout. We added 58 benign hard negatives and 29 varied injection examples to development data, then evaluated a smaller-data model on a separate 78-example set. Because those results informed the decision to train on the full public training split, this set is now a diagnostic comparison set, not an independent final evaluation.

After full-split training, the same 78-example diagnostic set scored **75.6% accuracy, 67.7% precision, 70.0% recall, 68.9% F1, 20.8% false-positive rate (10/48), and 84.4% ROC-AUC** at threshold 0.5. The calibration threshold (0.5130) produced the same classifications. This is worse than the smaller-data model's 80.0% recall and 14.6% false-positive rate on the set. The full training data improved BrowseSafe validation but did not improve Aware-specific results. These differing results show that benchmark scores do not establish performance on Aware's findings.

All Aware-specific development, calibration, and evaluation snippets are authored examples modeled on scanner finding categories; no saved live-site scan evidence was available for this experiment. They are a small challenge set, not a representative web sample.

The development, calibration, previous diagnostic, and new evaluation examples are [`fixtures/aware-candidate-dev.jsonl`](fixtures/aware-candidate-dev.jsonl), [`fixtures/aware-candidate-calibration.jsonl`](fixtures/aware-candidate-calibration.jsonl), [`fixtures/aware-candidate-eval.jsonl`](fixtures/aware-candidate-eval.jsonl), and [`fixtures/aware-candidate-eval-v2.jsonl`](fixtures/aware-candidate-eval-v2.jsonl). Re-run the scorer training, then the evaluator, from the local ML environment. The candidate scorer remains experimental and is **not integrated into the extension**; it must not suppress or replace deterministic scanner findings.

#### Collecting private Aware scan examples

After rebuilding and reloading the extension, manually scan a page and choose **Export findings**. Aware asks before downloading. The export omits the page URL and DOM selector, but its evidence text may still contain sensitive content. Review and keep the file locally. Run the curation CLI to label each finding as injection, benign, or skip:

```sh
.venv-ml/bin/python experiments/curate_aware_findings.py ~/Downloads/aware-findings-YYYY-MM-DD.json
```

Reviewed examples are appended to the Git-ignored `fixtures/aware-candidate-collected.jsonl`; they are not sent anywhere. The training script includes collected examples at a 10x sample weight on its next run. Do not add raw scan exports to GitHub. The current 78-example evaluation set must not be reused for future model-selection claims; create a fresh evaluation set after further changes.

The next evaluation should:

- Expand fixture coverage with more benign and adversarial examples, including image-based instructions and visible persuasion.
- Recheck Auto Scan across multiple open tabs, navigation, dynamic content changes, and notification permissions.
- Export real scan findings, review them locally, and label benign false alarms and genuine agent-directed instructions with the curation workflow above.
- Build a new independent evaluation set from later, consented scans before assessing further model changes.
- Compare model scores with the deterministic scanner by finding category; do not let ML hide or downgrade scanner results without clear evidence of benefit.

Static demo pages and smoke-check examples are in [`fixtures/`](fixtures/).

### Future ML research

BrowseSafe++ is Aware's selected public research dataset for offline classifier experiments. Its attack/control page pairs and webpage representations are a closer match for Aware than prompt-only datasets. The reported development baselines use its labeled training split only; the publisher's test inputs remain untouched and are reserved for evaluation under their separate terms. See [the BrowseSafe++ data plan](docs/browsesafe-data-plan.md) before downloading or using it. The current extension remains deterministic and does not load a model.

## Limits

- A warning is a signal for review, not proof of malicious intent; no findings do not prove a page is safe.
- The current checks focus on detectable page structure and wording. They may miss visible persuasion, content rendered only after later interactions, image-based instructions, or other semantic attacks.
- To bound work, the scanner examines at most 8,192 characters from each hidden-content root, HTML comment, or selected metadata value. Content beyond that limit may not be analyzed.
- The extension does not block a page or constrain an AI agent’s tools.
- The current prototype has no database and uses no machine-learning classifier.

## Development

Requires Node.js and npm.

```sh
npm install
npm run build
npm run typecheck
```

To load the built extension, open `chrome://extensions`, enable **Developer mode**, choose **Load unpacked**, and select the generated `dist` directory.

The build and typecheck have been run successfully for the current local work. Load `dist` in Chrome to verify permissions, navigation scans, dynamic page rescans, badge counts, and notifications on your setup.

## Related work

| Work | Relevance to Aware |
|---|---|
| [AI Agent Traps (Google DeepMind researchers)](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6372438) | Describes web-content attacks against agents, including content injection, semantic manipulation, and behavioral control. It provides broader context for Aware’s initial focus on page-level signals. |
| [OWASP Top 10 for LLM Applications: Prompt Injection](https://genai.owasp.org/llmrisk/llm01-prompt-injection/) | Explains how untrusted external content can influence model behavior and why prompt-injection defenses are not foolproof. |
| [OWASP Prompt Injection Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html) | Offers layered defensive guidance such as treating external content as untrusted, limiting permissions, and validating actions separately. |
| [BrowseSafe++](https://github.com/perplexityai/browsesafe-plus-plus) | A research benchmark with paired injected and benign pages across HTML, Markdown, accessibility-tree, and screenshot representations. Used for preliminary offline classifier experiments; its test inputs are evaluation-only. |

Aware is a small defensive prototype. Its scan results should be evaluated against benign and adversarial examples, and used as one signal within a broader agent-safety design.
