# NLP course project: evaluating Tanod

A study for the Natural Language Processing course. It evaluates **Tanod**, the dashboard's rule-based chat assistant (`dashboard/src/tanod/brain.ts`), as an NLP application. Tanod's code is used as it is and is not changed here, and nothing here touches ProcureGuard's indicators, model or scores.

## Files

| File | Does |
|---|---|
| `questions.json` | 148 test questions written by the team, each with a category and the expected outcome, fixed before Tanod was run. |
| `preprocess.py` | NLTK tokenization, stop words, Porter and Lancaster stemming, POS tagging, lemmatization, shortcut expansion. Writes `results/variants.json` (each question after each step) and `results/preprocessing.json`. With a question as argument, prints every step for it. |
| `tanod_eval.test.ts` | Runs Tanod's `answer()`, a keyword-overlap baseline, Tanod's first version and an ablation of its topic scorer on every question. Writes `results/predictions.json`. |
| `versions/brain_v1.ts` | Tanod's matcher as first committed, kept only for the comparison. |
| `vitest.config.mjs` | Lets the dashboard's Vitest run the evaluation without adding it to the dashboard's test suite. |
| `analyze.py` | Accuracy, Wilson and bootstrap intervals, McNemar tests, development, ablation, ties and error kinds. Writes `results/results.json` and `results/predictions.csv`. |
| `requirements.txt` | Extra Python packages (on top of the root `requirements.txt`). |

## Run

From the repository root (dashboard dependencies installed):

```powershell
.venv\Scripts\python -m pip install -r coursework\nlp-tanod\requirements.txt
.venv\Scripts\python -c "import nltk; [nltk.download(p) for p in ['punkt_tab','stopwords','wordnet','omw-1.4','averaged_perceptron_tagger_eng','words']]"
.venv\Scripts\python coursework\nlp-tanod\preprocess.py
cd dashboard; npx vitest run --config ../coursework/nlp-tanod/vitest.config.mjs; cd ..
.venv\Scripts\python coursework\nlp-tanod\analyze.py
```

If `brain.ts` changes, rerun from the Vitest step.
