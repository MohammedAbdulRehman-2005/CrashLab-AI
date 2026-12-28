# Neuro-Symbolic Contract Compilation vs. Direct Reasoning on Blind Out-of-Distribution Financial Contracts: A Controlled Model-vs-Architecture Ablation

**Project:** CrashLab AI v3 (`compiler-v1.2-frozen`)  
**Benchmark:** `CFCR-Bench-v2-Blind` (`v2.0.0`, `split="blind_test_v2"`, $N=56$ cases across 3 unseen Indian credit card issuers)  
**Evaluation Run ID:** `phase2_blind_20261228T233932Z` (`2026-12-28T23:39:32Z`)  
**Frozen Compiler Tag / Commit:** `compiler-v1.2-frozen` (`5051f81`) | **Dataset Commit:** `d125eb0`  
**SDK & API Protocol:** `google-genai==3.12.0`, Interactions API `v1`, `store=False`, `eval-prompts-v1.0.0`

---

## Abstract

We present a pre-registered, strictly blind out-of-distribution (OOD) empirical study evaluating whether neuro-symbolic contract compilation improves reliability, safety, and cost efficiency over direct Large Language Model (LLM) question answering on real-world consumer financial contracts. Prior to inspecting any test document, we refactored the CrashLab compiler into 33 issuer-agnostic modules ($<350$ lines each, zero bank/card-brand string heuristics, zero floating-point arithmetic) and cryptographically froze it at Git tag `compiler-v1.2-frozen` (`5051f81`). We then evaluated five controlled model-vs-architecture variants—Direct QA with a frontier reasoning model (`A_frontier`, `gemini-4-carbon`), Direct QA with a fast model (`A_fast`, `gemini-helium`), unverified structured extraction plus deterministic `Decimal` execution (`B_fast`, `gemini-helium`), the full frozen CrashLab Compiler (`C_fast`, `gemini-helium`), and the full pipeline with frontier plain-language synthesis (`D_full`, `gemini-helium` + `gemini-4-carbon`)—across all $N=56$ cases ($280$ live scored runs; $36$ answerable, $20$ abstain-expected) of `CFCR-Bench-v2-Blind`, constructed from 12 live-fetched official PDFs across three completely unseen Indian credit card issuers (**Axis Bank**, **Standard Chartered Bank India**, and **AU Small Finance Bank**; $0\%$ issuer overlap with `v1`).

Our blind OOD evaluation yields a sharp, instructive, and counter-intuitive negative finding alongside a strong ablation validation. **First**, without issuer adaptation, frozen neuro-symbolic compilation (`C_fast`) significantly underperforms Direct QA on end-to-end accuracy against both `A_frontier` ($69.64\%$ vs. $98.21\%$; $\Delta = -28.57\text{ pp}$, 95\% paired bootstrap CI $[-41.07, -17.86]$, exact two-sided McNemar $p = 3.05 \times 10^{-5}$) and model-matched `A_fast` ($69.64\%$ vs. $96.43\%$; $\Delta = -26.79\text{ pp}$, CI $[-41.07, -12.50]$, $p = 7.29 \times 10^{-4}$), driven by $13$ over-abstentions and $4$ cross-clause rule-composition errors (`AURC = 0.0242` vs. `0.0000` for `A_frontier` and `0.0039` for `A_fast`). **Second**, within the structured-extraction family, adding the Evidence Verifier, Conflict Detector, and Date-Aware Version Matcher (`C_fast` vs. `B_fast`) produces statistically significant gains on every safety and precision axis: false-positive rate drops by $-30.56\text{ pp}$ ($33.33\% \rightarrow 2.78\%$, CI $[-47.50, -13.89]$), conditional accuracy rises by $+27.61\text{ pp}$ ($55.00\% \rightarrow 82.61\%$, CI $[+8.50, +46.40]$), monetary MAE drops by $6.9\times$ (`INR 285.48` $\rightarrow$ `INR 41.57`, CI $[-563.08, -6.01]$), and AURC drops by $11.9\times$ (`0.2886` $\rightarrow$ `0.0242`, CI $[-0.4044, -0.1298]$). **Third**, `C_fast` and `D_full` preserve **$100.00\%$ ($20/20$) abstention accuracy** on unanswerable/out-of-window scenarios and **$100.00\%$ ($30/30$) verbatim source evidence precision** backed by real PyMuPDF bounding-box crops (compared to $94.78\%$ citation precision for `A_frontier` at $\$0.9470$ and $87.67\%$ precision / $5.56\%$ FPR for `A_fast` at $\$0.1366$), while `C_fast` costs $2.90\times$ less than `A_frontier` ($\$0.3262$ vs. $\$0.9470$) and `D_full` preserves $100\%$ of `C_fast`'s deterministic outputs at $+\$0.3903$ and $+15.66\text{ s}$ P50 synthesis overhead. Exhaustive forensic analysis of all $17$ non-passing `C_fast` cases shows that the entire OOD generalization gap stems from **extraction-to-DSL compositionality and structural table/date rigidity**—not arithmetic errors—providing a concrete blueprint for next-generation neuro-symbolic financial compilers.

---

## 1. Introduction & Research Questions

Consumer credit card schedules of charges (MITCs, Key Fact Statements, and tariff revision notices) combine multi-column tabular layouts, nested spend-category exclusions, effective-date boundaries, and statutory tax rules where small hallucinated numbers or misapplied historical versions directly translate into financial harm. In Phase 1 (`compiler_v1.1` on `benchmark_v1.json`, $N=30$ across HDFC Bank, ICICI Bank, SBI Card, and RBI), CrashLab AI's neuro-symbolic compiler (`System C`) tied Direct Gemini QA (`System A`) at $93.33\%$ end-to-end accuracy while reducing false-positive rate from $6.67\%$ to $0.00\%$ and maintaining $100.00\%$ conditional accuracy and `INR 0.00` monetary MAE.

However, Phase 1 had two classic empirical validity limitations: (i) the compiler underwent iterative error analysis on the 15-case `dev` split before the final `v1.1` run, creating potential architectural overfitting to HDFC/ICICI/SBI document conventions; and (ii) `System A` was tested only on the fast model (`gemini-helium`), leaving unanswered whether a frontier reasoning model (`gemini-4-carbon`) doing direct end-to-end QA already dominates a small-model neuro-symbolic pipeline on unseen contracts.

To resolve these questions under strict zero-leakage conditions, Phase 2 evaluates a **pre-frozen, issuer-agnostic compiler** (`compiler-v1.2-frozen`) on an **independently built, unseen-issuer blind benchmark** (`CFCR-Bench-v2-Blind`, $N=56$) across three formal Research Questions:

- **RQ1 (Model Scaling vs. Neuro-Symbolic Architecture on the Pareto Frontier):** On unseen financial issuers, does a neuro-symbolic compiler running on a small, inexpensive model (`C_fast`, `gemini-helium`) dominate or match Direct QA with a frontier reasoning model (`A_frontier`, `gemini-4-carbon`) or model-matched Direct QA (`A_fast`, `gemini-helium`) across end-to-end accuracy, false-positive rate (FPR), selective prediction risk (AURC / E-AURC), citation auditability, latency, and USD cost?
- **RQ2 (Component Ablation — Verification, Temporal Versioning & Synthesis Overhead):** Holding the extraction model and raw JSON extraction calls strictly identical (`gemini-helium`), what is the exact causal contribution of CrashLab's Evidence Verifier, Conflict Detector, and Date-Aware Version Matcher (`C_fast` vs. `B_fast`), and what latency/token/cost overhead does frontier plain-language synthesis (`D_full` vs. `C_fast`) incur?
- **RQ3 (Zero-Shot OOD Generalization Gap):** How does zero-shot performance shift when moving from in-distribution `v1.1` issuers (HDFC, ICICI, SBI, RBI; $N=30$) to three completely unseen Indian banking issuers with novel PDF layouts, CMap/kerning artifacts, and cross-clause exclusion structures (Axis Bank, Standard Chartered Bank India, AU Small Finance Bank; $N=56$)?

---

## 2. Experimental Setup & Pre-Registration / Freeze Hygiene

### 2.1 Pre-Evaluation Compiler Freeze (`compiler-v1.2-frozen`)

To guarantee true zero-shot OOD evaluation with zero tuning on `benchmark_test_v2.json`, the following freeze protocol was enforced and independently audited prior to running Step 3:

1. **Modular Refactoring & Zero-Heuristic Removal:** `backend/compiler/**` was refactored into **33 modules**, every file strictly $<350$ lines (max $= 337$ lines in `charge_responses.py`). All hardcoded PDF section headings and card-brand strings were purged; variant normalization strips only generic corporate suffixes dynamically from the runtime `issuer` parameter.
2. **AST Purity & Determinism:** Independent AST verification confirmed **0** occurrences of `eval(`, `exec(`, builtin `compile(`, `float(`, or binary float literals across `backend/compiler/**` and `backend/regulatory/**`. All financial and statistical calculations execute in exact Python `Decimal` (`prec=28`, `ROUND_HALF_UP`).
3. **Pre-Freeze Regression Gate:** Full backend suite `pytest -v` passed **190/190 tests (0 failed, 0 skipped)**—including live Gemini integration tests, selective prediction unit tests, and blind benchmark integrity recomputation tests—before tagging.
4. **Immutable Git Lock:** Annotated tag **`compiler-v1.2-frozen`** (commit `5051f81`) was created prior to any ablation run. Post-evaluation verification confirms `git diff compiler-v1.2-frozen -- backend/compiler/` is **0 bytes**, and `eval/dataset/benchmark_v1.json`, `eval/dataset/benchmark_test_v2.json`, and `eval/results/v1_*` remain bit-for-bit untouched.

### 2.2 Out-of-Distribution Benchmark (`CFCR-Bench-v2-Blind`)

`eval/dataset/benchmark_test_v2.json` (`v2.0.0`, `SHA-256: 9846d0f4b7c8c923cc86d8b147ddc9f5d7ff26ac5cac6a7c3fccd9a7d070128b`) was constructed independently from **12 genuine, live-fetched official HTTPS PDFs** archived by SHA-256 in `data/documents_v2/` (`manifest.json`), with **0% issuer overlap** against `v1` (`{HDFC Bank, ICICI Bank, SBI Card, Reserve Bank of India}`):

| Unseen Issuer | Official PDFs | Total Cases | Computed (Answerable) | Abstain-Expected | Abstention Share |
|---|---:|---:|---:|---:|---:|
| **Axis Bank** | 5 (`axis_mitc` 64p, `axis_sosc` 4p, `axis_flipkart_tnc` 2p, `axis_airtel_cb` 6p, `axis_magnus_rev` 3p) | 20 | 13 | 7 | 35.00% |
| **Standard Chartered Bank India** | 3 (`sc_csd_mitc` 6p, `sc_smart_tnc` 3p, `sc_ultimate_tnc` 11p) | 18 | 12 | 6 | 33.33% |
| **AU Small Finance Bank** | 4 (`au_mitc` 14p, `au_soc_standalone` 7p, `au_apr_change` 2p, `au_transport_fee` 4p) | 18 | 11 | 7 | 38.89% |
| **Total (`CFCR-Bench-v2-Blind`)** | **12 live-fetched official PDFs** | **56** | **36** | **20** | **35.71%** |

Cases span five orthogonal evaluation categories across all three issuers:
- `numerical_fee_slab_gst`: **14** cases (14 computed, 0 abstain) — joining/renewal fees, late payment fee slabs, partial payments, daily revolving interest, and 18% GST rounding/discrepancies.
- `forex_dcc_cashback_exclusions`: **13** cases (13 computed, 0 abstain) — zero-forex/DCC exceptions, multi-tier co-branded cashback caps, prior-period cap exhaustion, and category exclusions (rent, fuel, wallet).
- `historical_version_shift`: **12** cases (6 computed, 6 abstain) — exact effective-date boundaries, pre-effective-date abstentions, and 2-document version selection (`v2_au_12`).
- `missing_info_ambiguous_abstention`: **11** cases (0 computed, 11 abstain) — undated clauses, publication-date-vs-effective-date traps, missing tax rate, missing transaction input, unspecified interest methodology, and excluded card variants.
- `adversarial_layout_stress`: **6** cases (3 computed, 3 abstain) — 10-column and 15-column matrices, CMap-garbled page layers, broken-kerning KFS layouts, superscript footnotes, and conflicting footers.

Every ground-truth monetary target was independently recomputed in Python `Decimal` to `0.01` INR and verified against verbatim on-disk PyMuPDF/pdfplumber text (`test_blind_bench_v2.py`: 6/6 passed).

### 2.3 Five Controlled Experimental Variants & Protocol

All live calls used `google-genai==3.12.0` on Interactions API `v1` (`store=False`, structured JSON `response_format`, `eval-prompts-v1.0.0`). **Only `case["documents"]` and `case["scenario"]` were ever supplied to models (zero `gold` leakage).** Each case was executed with bounded concurrency (`ThreadPoolExecutor(max_workers=4)`), per-case disk checkpointing (`eval/results/phase2_blind/checkpoint_cases.jsonl`), and polite exponential backoff, yielding **280/280 valid scored runs (`0` API or schema errors)**. To strictly control for extraction variance, `B_fast`, `C_fast`, and `D_full` shared the **exact same `extract_case_documents` (`gemini-helium`) output** per case, and `D_full` consumed `C_fast`'s verified deterministic handoff verbatim:

| Variant | Base System | Extraction / QA Model | Synthesis Model | Verifier & Conflict Check | Strict Date Version Matcher | Deterministic `Decimal` Engine |
|---|---|---|---|---|---|---|
| `A_frontier` | `A` | `gemini-4-carbon` | — | Post-hoc citation audit only | Prompted only | No (LLM arithmetic) |
| `A_fast` | `A` | `gemini-helium` | — | Post-hoc citation audit only | Prompted only | No (LLM arithmetic) |
| `B_fast` | `B` | `gemini-helium` | — | No (first lowered rule kept) | No (naively picks last doc, `as_of=None`) | Yes (`eval_rule`) |
| `C_fast` | `C` | `gemini-helium` | — | Yes (textual + table + conflict + PDF bbox) | Yes (strict effective window) | Yes (`eval_rule`) |
| `D_full` | `D` | `gemini-helium` | `gemini-4-carbon` | Yes (identical to `C_fast`) | Yes (identical to `C_fast`) | Yes (`C_fast` preserved verbatim) |

### 2.4 Metrics, Selective Prediction & Statistical Testing

All primary metrics follow `eval/metrics.py` and `eval/selective_prediction.py` in exact `Decimal`:
- **Primary Accuracy & Safety:** End-to-End Exact Match (`E2E Acc`), Conditional Accuracy on answered cases (`Cond. Acc`), Answerable Coverage (`Ans. Cov`), Overall Coverage (`Cov`), Abstention Accuracy on the 20 abstain-expected cases (`Abst. Acc`), False-Positive Rate (`FPR`, over negative pool: all 20 abstain-expected cases + answerable cases with `expected_discrepancy=False`, $n_{\text{neg}}=36$), False-Negative Rate (`FNR`), Monetary Mean Absolute Error (`MAE` in INR), Rule P/R/F1, Contract Version Selection Accuracy, and Source Evidence Precision.
- **Selective Prediction & Calibration:** Leakage-free architectural confidence `derive_case_confidence` (computed purely from observable citation grounding, verifier status, date provenance, deterministic trace presence, and validation cleanliness—zero label access), stepwise Area Under the Risk-Coverage Curve (`AURC`), finite-sample `AURC_oracle`, Excess AURC (`E-AURC`), non-extrapolated `Risk@Cov` (`---` when target coverage exceeds operating max coverage), `Cov@0% Risk`, `Cov@0% FPR`, `Cov@<=5% Risk`, 10-bin `ECE`, `MCE`, and `Brier Score`.
- **Statistical Significance:** Deterministic paired bootstrap 95% percentile CIs ($B=1000$, `seed=20261229`) on both per-variant metrics and pairwise differences $\Delta(\text{X} - \text{Y})$, plus exact two-sided binomial McNemar's test (`math.comb`) with Edwards continuity-corrected $\chi^2$.
- **Comparative Cost Estimation (`PRICING_TABLE`):** Transparent comparative reference rates per 1M tokens—`gemini-helium`: $\$0.15$ input / $\$0.60$ output / $\$0.60$ thought; `gemini-4-carbon`: $\$1.25$ input / $\$5.00$ output / $\$5.00$ thought.

---

## 3. Quantitative Results

### 3.1 Main 5-Variant Accuracy, Coverage, Safety & Auditability

Table 3.1 reports primary metrics across all $N=56$ blind OOD cases (`36` answerable, `20` abstain-expected, `0` errors across all 280 runs).

| Variant | E2E Acc [95% CI] | Cond. Acc [95% CI] | Ans. Cov [95% CI] | Overall Cov | Abst. Acc ($n=20$) | FPR [95% CI] | FNR | MAE (INR) [95% CI] | Ev. Prec | Ver. Acc | Rule P / R / F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`A_frontier`** (`gemini-4-carbon`) | **98.21%** [94.64, 100.00] | **100.00%** [100.00, 100.00] | 97.22% [90.91, 100.00] | 62.50% | **100.00%** (20/20) | **0.00%** [0.00, 0.00] | 2.78% | **0.00** [0.00, 0.00] | 94.78% | **98.21%** | 0.600 / 0.583 / 0.592 |
| **`A_fast`** (`gemini-helium`) | 96.43% [91.07, 100.00] | 94.74% [86.66, 100.00] | **100.00%** [100.00, 100.00] | 67.86% | 90.00% (18/20) | 5.56% [0.00, 13.52] | **0.00%** | **0.00** [0.00, 0.00] | 87.67% | 96.43% | 0.579 / **0.611** / 0.595 |
| **`B_fast`** (`gemini-helium`, no ver.) | 58.93% [46.43, 71.43] | 55.00% [39.99, 71.05] | 86.11% [73.32, 96.88] | 71.43% | 55.00% (11/20) | 33.33% [18.18, 48.57] | 38.89% | 285.48 [50.24, 645.62] | **100.00%** | 73.21% | 0.550 / **0.611** / 0.579 |
| **`C_fast`** (`gemini-helium`, compiler) | 69.64% [57.14, 80.36] | 82.61% [65.21, 96.00] | 63.89% [48.57, 78.95] | 41.07% | **100.00%** (20/20) | 2.78% [0.00, 9.69] | 47.22% | 41.57 [0.00, 94.41] | **100.00%** | 76.79% | **0.870** / 0.556 / **0.678** |
| **`D_full`** (`C_fast` + Carbon synth.) | 69.64% [57.14, 80.36] | 82.61% [65.21, 96.00] | 63.89% [48.57, 78.95] | 41.07% | **100.00%** (20/20) | 2.78% [0.00, 9.69] | 47.22% | 41.57 [0.00, 94.41] | **100.00%** | 76.79% | **0.870** / 0.556 / **0.678** |

**Key Takeaways from Table 3.1:**
1. **Direct QA Dominates OOD End-to-End Accuracy:** Both `A_frontier` (55/56 correct, 0 false positives) and `A_fast` (54/56 correct, 2 false positives) strongly outperform frozen `C_fast` (39/56 correct) on blind OOD cases. Because Direct QA reasons holistically across multiple bullets and tables without needing every sub-clause to compile into a self-contained DSL rule with an attached date, it avoided all 13 of `C_fast`'s structural over-abstentions and all 4 cross-clause composition errors.
2. **Auditability & Structured Rule Precision Still Favor `C_fast`/`D_full`:** `C_fast` and `D_full` achieved **$100.00\%$ source evidence precision** (`30/30` answered-case citations localized with verified PyMuPDF PDF bounding-box crops), **$100.00\%$ ($20/20$) abstention accuracy** on unanswerable scenarios, and the **highest structured Rule Precision (`0.8696`) and Rule F1 (`0.6780`)** of any system. By contrast, `A_fast`'s Direct QA citations failed verbatim verification $12.33\%$ of the time (`Ev. Prec = 87.67%`, dropping to `75.51%` on AU Small Finance Bank), and even `A_frontier` had $5.22\%$ non-verbatim citations (`Ev. Prec = 94.78%`) and `Rule F1 = 0.5915` due to omitted/unnormalized schema fields.
3. **Deterministic Preservation Guarantee:** `D_full` matched `C_fast` on $56/56$ cases across every verdict, version ID, base/GST/total INR amount, waiver boolean, and discrepancy flag (`56/56` plain-language syntheses populated, `0` synthesis errors).

### 3.2 Selective Prediction, Risk-Coverage & Calibration

Table 3.2 summarizes selective prediction risk (both across all $N=56$ cases and the $n=36$ answerable subset) and 10-bin calibration over answered predictions (`answered_only=True`). Unreachable coverage targets are reported honestly as `---` (never extrapolated).

| Variant | AURC (All) [95% CI] | E-AURC (All) | AURC (Ans) | E-AURC (Ans) | Risk@50% (All) | Risk@70% (All) | Risk@50% (Ans) | Risk@80% (Ans) | Cov@0%R (All / Ans) | Cov@0%FPR (All / Ans) | Cov@$\le$5%R (All / Ans) | ECE | MCE | Brier | Mean Conf / Emp. Acc |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`A_frontier`** | **0.0000** [0.0000, 0.0000] | **0.0000** | **0.0000** | **0.0000** | **0.00%** | --- | **0.00%** | **0.00%** | **62.50%** / 97.22% | **62.50%** / 97.22% | **62.50%** / 97.22% | 0.3709 | 0.7700 | 0.1479 | 0.6291 / 1.0000 |
| **`A_fast`** | 0.0039 [0.0000, 0.0142] | 0.0025 | **0.0000** | **0.0000** | **0.00%** | --- | **0.00%** | **0.00%** | 57.14% / **100.00%** | 57.14% / **100.00%** | **62.50%** / **100.00%** | 0.3533 | 0.8100 | 0.1658 | 0.5941 / 0.9474 |
| **`B_fast`** | 0.2886 [0.1482, 0.4340] | 0.1981 | 0.2112 | 0.1668 | 40.00% | 45.92% | 23.81% | 27.07% | 0.00% / 0.00% | 0.00% / 0.00% | 0.00% / 0.00% | **0.1230** | **0.5700** | 0.2544 | 0.6465 / 0.5500 |
| **`C_fast`** | 0.0242 [0.0008, 0.0746] | 0.0161 | 0.0377 | 0.0250 | --- | --- | 11.11% | --- | 10.71% / 16.67% | 30.36% / 47.22% | 10.71% / 16.67% | 0.1317 | 0.6500 | **0.1220** | 0.9578 / 0.8261 |
| **`D_full`** | 0.0242 [0.0008, 0.0746] | 0.0161 | 0.0377 | 0.0250 | --- | --- | 11.11% | --- | 10.71% / 16.67% | 30.36% / 47.22% | 10.71% / 16.67% | 0.1317 | 0.6500 | **0.1220** | 0.9578 / 0.8261 |

**Calibration & Confidence Ranking Analysis (Important Methodological Nuance):**
- **Why `A_frontier` and `A_fast` show higher ECE (`0.3709` / `0.3533`) despite superior E2E accuracy:** `derive_case_confidence` is a leakage-free *architectural provenance score* summing citation grounding (`0.30`), verified rule compilation (`0.25`), explicit date-window check (`0.20`), deterministic trace (`0.15`), and validation cleanliness (`0.10`). Direct QA systems lack verifier compilation and deterministic traces, capping their maximum achievable confidence near `0.67` (`MeanConf = 0.6291` for `A_frontier` vs. `EmpAcc = 1.0000`). Thus, their high ECE reflects **systematic architectural under-confidence**, not misranked errors; indeed, on `A_fast`, the two false positives (`v2_au_10`, `v2_au_16`) received low provenance scores (`0.2450` and `0.4400` because of unverified citations), enabling `A_fast` to achieve `Cov@0%R = 57.14%` (`E-AURC = 0.0025`).
- **Why `C_fast`/`D_full` achieve the lowest Brier Score (`0.1220`) yet remain over-confident (`MeanConf = 0.9578` vs. `EmpAcc = 0.8261`):** Reliability binning reveals two distinct confidence strata for `C_fast`: bin `[0.60, 0.70]` ($n=2$, `v2_sc_07` and `v2_sc_08`, where `CONFLICTING_CLAUSES` warnings dropped confidence to `0.6500`) had `0.00%` accuracy, while bin `[0.90, 1.00]` ($n=21$, `MeanConf = 0.9871`) had `90.48%` accuracy (19/21 correct). The confidence score cleanly flagged the two conflicting-clause errors—yielding `Cov@0%FPR = 30.36%` (`47.22%` of answerable cases)—but could not detect the two silent omission errors (`v2_ax_12`, `v2_sc_09`) where an exclusion or cap clause was silently dropped during extraction (`conf = 0.9950` and `0.9800`).

#### Publication LaTeX `booktabs` Table (`eval/results/phase2_blind/ablation_table.tex`)

```latex
\begin{table}[t]
\centering
\small
\caption{Controlled model-vs-architecture ablation on CFCR-Bench-v2-Blind ($N=56$ unseen OOD cases across 3 issuers; frozen compiler \texttt{compiler-v1.2-frozen}; 95\% paired bootstrap CIs, $B=1000$).}
\label{tab:phase2_blind_ablation}
\begin{tabular}{lrrrrrrrrr}
\toprule
System & E2E Acc $\uparrow$ & Cond. Acc $\uparrow$ & Ans. Cov $\uparrow$ & FPR $\downarrow$ & AURC $\downarrow$ & E-AURC $\downarrow$ & Cov@0\%R $\uparrow$ & Risk@80\%$_{\text{ans}}$ $\downarrow$ & ECE $\downarrow$ \\
\midrule
A\_frontier (Carbon Direct QA) & \textbf{98.2\%} {\scriptsize [94.6, 100.0]} & \textbf{100.0\%} {\scriptsize [100.0, 100.0]} & 97.2\% {\scriptsize [90.9, 100.0]} & \textbf{0.0\%} {\scriptsize [0.0, 0.0]} & \textbf{0.0000} & \textbf{0.0000} & \textbf{62.5\%} & \textbf{0.0\%} & 0.3709 \\
A\_fast (Helium Direct QA) & 96.4\% {\scriptsize [91.1, 100.0]} & 94.7\% {\scriptsize [86.7, 100.0]} & \textbf{100.0\%} {\scriptsize [100.0, 100.0]} & 5.6\% {\scriptsize [0.0, 13.5]} & 0.0039 & 0.0025 & 57.1\% & \textbf{0.0\%} & 0.3533 \\
B\_fast (Helium Struct.+Dec.) & 58.9\%$^{**}$ {\scriptsize [46.4, 71.4]} & 55.0\% {\scriptsize [40.0, 71.1]} & 86.1\% {\scriptsize [73.3, 96.9]} & 33.3\% {\scriptsize [18.2, 48.6]} & 0.2886 & 0.1981 & 0.0\% & 27.1\% & \textbf{0.1230} \\
C\_fast (Helium Compiler) & 69.6\%$^{**}$ {\scriptsize [57.1, 80.4]} & 82.6\% {\scriptsize [65.2, 96.0]} & 63.9\% {\scriptsize [48.6, 79.0]} & 2.8\% {\scriptsize [0.0, 9.7]} & 0.0242 & 0.0161 & 10.7\% & --- & 0.1317 \\
D\_full (Helium+Carbon Full) & 69.6\%$^{**}$ {\scriptsize [57.1, 80.4]} & 82.6\% {\scriptsize [65.2, 96.0]} & 63.9\% {\scriptsize [48.6, 79.0]} & 2.8\% {\scriptsize [0.0, 9.7]} & 0.0242 & 0.0161 & 10.7\% & --- & 0.1317 \\
\bottomrule
\end{tabular}
\vspace{2pt}
\begin{minipage}{\linewidth}\footnotesize
\textit{Notes:} `---' indicates target coverage exceeds the system's operating maximum coverage (never extrapolated).
Exact two-sided McNemar's test vs.\ A\_frontier: $^{*}p<0.05$, $^{**}p<0.01$.
\end{minipage}
\end{table}
```

### 3.3 Token Usage, Latency & Comparative USD Cost

Table 3.3 reports live Interactions API telemetry summed across all 56 cases (`57` candidate documents).

| Variant | P50 Latency (ms) | P95 Latency (ms) | Synth P50 / P95 (ms) | Input Tokens | Output Tokens | Thought Tokens | Total Tokens | Synth Tokens (In / Out / Th) | Est. Cost (USD) | Cost / Case (USD) | Relative Cost vs. `A_fast` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`A_frontier`** | 18,419.25 | 79,253.96 | 0.00 / 0.00 | 240,918 | 19,539 | 109,636 | 370,093 | 0 / 0 / 0 | \$0.947028 | \$0.016911 | $6.93\times$ |
| **`A_fast`** | **11,226.43** | **20,147.51** | 0.00 / 0.00 | 240,918 | 22,597 | 144,865 | 408,380 | 0 / 0 / 0 | **\$0.136619** | **\$0.002440** | $1.00\times$ |
| **`B_fast`** | 30,387.59 | 46,179.27 | 0.00 / 0.00 | 354,554 | 138,334 | 316,630 | 809,518 | 0 / 0 / 0 | \$0.326163 | \$0.005824 | $2.39\times$ |
| **`C_fast`** | 30,455.38 | 46,263.01 | 0.00 / 0.00 | 354,554 | 138,334 | 316,630 | 809,518 | 0 / 0 / 0 | \$0.326163 | \$0.005824 | $2.39\times$ |
| **`D_full`** | 46,115.25 | 68,080.84 | 14,251.68 / 23,569.28 | 412,895 | 168,733 | 349,696 | 931,324 | 58,341 / 30,399 / 33,066 | \$0.716416 | \$0.012793 | $5.24\times$ |

**Efficiency Insights:**
- **Verification Overhead Is Negligible (`< 68 ms` P50):** Running the full deterministic Evidence Verifier, Conflict Detector, PyMuPDF bounding-box crop locator, and Date-Aware Version Matcher (`C_fast` vs. `B_fast`) adds only **`+67.79 ms`** at P50 (`30,387.59 -> 30,455.38 ms`) and **`$0.000000`** in marginal API cost.
- **Schema Extraction Token Tax:** `C_fast` uses **$1.98\times$ more total tokens** (`809,518` vs. `408,380`) and **$2.39\times$ higher USD cost** (`$0.3262` vs. `$0.1366`) than `A_fast` because structured `ExtractionEnvelope` extraction emits verbose multi-rule JSON across all rules on every candidate page (6.1× more output tokens: `138,334` vs. `22,597`), whereas Direct QA answers only the targeted scenario.
- **Cost Advantage vs. Frontier QA:** `C_fast` is **$2.90\times$ cheaper** (`$0.3262` vs. `$0.9470`) and **$1.71\times$ faster at P95** (`46.26 s` vs. `79.25 s`, where `A_frontier` hit `114.86 s` on `v2_ax_12`) than `A_frontier`. Even `D_full` (`$0.7164`) remains $24.4\%$ cheaper than `A_frontier`, with `gemini-4-carbon` synthesis contributing `$0.390253` (`54.5%` of `D_full`'s cost) and `+15,659.87 ms` P50 wall latency (`14,251.68 ms` median synthesis call).

### 3.4 Paired Bootstrap 95% CIs & Exact McNemar's Significance Tests

Table 3.4 reports all five required paired comparisons plus three complementary reference pairs ($B=1000$, `seed=20261229`). Intervals strictly excluding zero are marked **bold**.

| Comparison (`X` vs. `Y`) | $\Delta$ E2E Acc [95% CI] | $\Delta$ Cond. Acc [95% CI] | $\Delta$ Ans. Cov [95% CI] | $\Delta$ FPR [95% CI] | $\Delta$ AURC [95% CI] | $\Delta$ MAE (INR) [95% CI] | McNemar E2E Exact $p$ ($n_{10}, n_{01}$) | McNemar Ans Exact $p$ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`C_fast` vs. `A_frontier`** *(RQ1)* | **-0.2857 [-0.4107, -0.1786]** | **-0.1739 [-0.3479, -0.0455]** | **-0.3333 [-0.5000, -0.1892]** | +0.0278 [0.0000, +0.0909] | **+0.0242 [+0.0009, +0.0773]** | +41.57 [0.00, +87.47] | **$3.05 \times 10^{-5}$** (0, 16) $^{**}$ | **$3.05 \times 10^{-5}$** |
| **`C_fast` vs. `A_fast`** *(RQ1/2)* | **-0.2679 [-0.4107, -0.1250]** | -0.1213 [-0.3006, +0.0456] | **-0.3611 [-0.5263, -0.2120]** | -0.0278 [-0.1316, +0.0571] | +0.0203 [-0.0074, +0.0727] | +41.57 [0.00, +87.47] | **$7.29 \times 10^{-4}$** (2, 17) $^{**}$ | **$1.53 \times 10^{-5}$** |
| **`C_fast` vs. `B_fast`** *(RQ2)* | +0.1071 [-0.0179, +0.2321] | **+0.2761 [+0.0850, +0.4640]** | **-0.2222 [-0.4231, -0.0294]** | **-0.3056 [-0.4750, -0.1389]** | **-0.2644 [-0.4044, -0.1298]** | **-243.91 [-563.08, -6.01]** | $0.1796$ (10, 4) | $0.3750$ |
| **`A_frontier` vs. `A_fast`** *(Scaling)* | +0.0179 [-0.0357, +0.0893] | +0.0526 [0.0000, +0.1351] | -0.0278 [-0.0938, 0.0000] | -0.0556 [-0.1429, 0.0000] | -0.0039 [-0.0160, 0.0000] | 0.00 [0.00, 0.00] | $1.0000$ (2, 1) | $1.0000$ |
| **`D_full` vs. `C_fast`** *(Synthesis)* | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] | 0.00 [0.00, 0.00] | $1.0000$ (0, 0) | $1.0000$ |
| *`B_fast` vs. `A_fast`* *(Comp.)* | **-0.3750 [-0.5000, -0.2321]** | **-0.3974 [-0.5520, -0.2414]** | **-0.1389 [-0.2500, -0.0286]** | **+0.2778 [+0.1143, +0.4413]** | **+0.2847 [+0.1563, +0.4242]** | **+285.48 [+41.55, +594.64]** | **$5.72 \times 10^{-6}$** (1, 22) $^{**}$ | **$1.22 \times 10^{-4}$** |
| *`B_fast` vs. `A_frontier`* *(Comp.)* | **-0.3929 [-0.5179, -0.2679]** | **-0.4500 [-0.6053, -0.3076]** | -0.1111 [-0.2353, 0.0000] | **+0.3333 [+0.1875, +0.4887]** | **+0.2886 [+0.1598, +0.4284]** | **+285.48 [+41.55, +594.64]** | **$4.77 \times 10^{-7}$** (0, 22) $^{**}$ | **$2.44 \times 10^{-4}$** |
| *`D_full` vs. `A_frontier`* *(Comp.)* | **-0.2857 [-0.4107, -0.1786]** | **-0.1739 [-0.3479, -0.0455]** | **-0.3333 [-0.5000, -0.1892]** | +0.0278 [0.0000, +0.0909] | **+0.0242 [+0.0009, +0.0773]** | +41.57 [0.00, +87.47] | **$3.05 \times 10^{-5}$** (0, 16) $^{**}$ | **$3.05 \times 10^{-5}$** |

**Statistical Conclusions:**
- **Model scaling (`A_frontier` vs. `A_fast`) is NOT statistically significant on E2E accuracy ($p = 1.0000$, $n_{10}=2, n_{01}=1$)**, though `A_frontier` eliminates `A_fast`'s 2 false positives (`FPR: 5.56% -> 0.00%`) at $6.93\times$ the cost.
- **Unverified structured extraction (`B_fast`) is catastrophically worse than Direct QA on the exact same model (`B_fast` vs. `A_fast`: $\Delta\text{E2E} = -37.50\text{ pp}$, $p = 5.72 \times 10^{-6}$, $\Delta\text{FPR} = +27.78\text{ pp}$).** Naive "extract JSON then execute Python" without formal verification and temporal gating degrades accuracy dramatically while increasing cost by $2.39\times$.
- **Verification & temporal gating (`C_fast` vs. `B_fast`) delivers massive, statistically significant safety and precision gains:** 95% paired bootstrap CIs strictly exclude zero for **FPR (`-30.56 pp`)**, **Conditional Accuracy (`+27.61 pp`)**, **AURC (`-0.2644`)**, and **Monetary MAE (`-INR 243.91`)**, trading off `-22.22 pp` answerable coverage (`86.11% -> 63.89%`) in exchange for eliminating all 9 unanswerable false positives (`10` cases won by `C_fast`, `4` cases where `C_fast` over-abstained or hit a cross-clause composition bug vs. `B_fast`).
- **Even with verification, `C_fast` lags Direct QA significantly on blind OOD E2E accuracy ($p < 0.001$ vs. both `A_frontier` and `A_fast`)** purely due to its coverage drop (`-33.33 pp` to `-36.11 pp` answerable coverage) and the 4 cross-clause composition errors. Crucially, on `C_fast` vs. `A_fast`, `C_fast` still won **$n_{10}=2$ safety cases** (`v2_au_10`, `v2_au_16`) where `A_fast` hallucinated answers with unverified citations.

### 3.5 Per-Issuer & Per-Category OOD Breakdown

#### Table 3.5: Performance by Unseen Indian Credit Card Issuer

| Unseen Issuer ($n$) | Variant | E2E Acc | Cond. Acc | Ans. Cov | Abst. Acc | FPR | MAE (INR) | Ev. Prec | Failure Breakdown |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **Axis Bank** ($n=20$; 13 ans, 7 abst) | `A_frontier` | 95.00% | **100.00%** | 92.31% | **100.00%** | **0.00%** | **0.00** | 95.56% | 1 over-abstention (`v2_ax_19`) |
| | `A_fast` | **100.00%** | **100.00%** | **100.00%** | **100.00%** | **0.00%** | **0.00** | 92.00% | — |
| | `B_fast` | 45.00% | 40.00% | 84.62% | 42.86% | 45.45% | 737.50 | **100.00%** | 4 fail-abst, 4 num, 1 disc, 2 over-abst |
| | `C_fast` / `D_full` | 60.00% | 83.33% | 46.15% | **100.00%** | **0.00%** | **0.00** | **100.00%** | 7 over-abst, 1 waiver num (`v2_ax_12`) |
| **Standard Chartered** ($n=18$; 12 ans, 6 abst) | `A_frontier` | **100.00%** | **100.00%** | **100.00%** | **100.00%** | **0.00%** | **0.00** | **100.00%** | — |
| | `A_fast` | **100.00%** | **100.00%** | **100.00%** | **100.00%** | **0.00%** | **0.00** | 95.74% | — |
| | `B_fast` | 72.22% | 81.82% | 75.00% | 66.67% | 16.67% | **0.00** | **100.00%** | 2 fail-abst, 3 over-abst |
| | `C_fast` / `D_full` | 72.22% | 70.00% | 83.33% | **100.00%** | 8.33% | 91.46 | **100.00%** | 2 num, 1 disc FP, 2 over-abst |
| **AU Small Finance Bank** ($n=18$; 11 ans, 7 abst) | `A_frontier` | **100.00%** | **100.00%** | **100.00%** | **100.00%** | **0.00%** | **0.00** | 88.89% | — |
| | `A_fast` | 88.89% | 84.62% | **100.00%** | 71.43% | 15.38% | **0.00** | 75.51% | 2 fail-abst FPs (`v2_au_10`, `v2_au_16`) |
| | `B_fast` | 61.11% | 50.00% | **100.00%** | 57.14% | 38.46% | 149.21 | **100.00%** | 3 fail-abst, 3 disc, 1 wrong-ver |
| | `C_fast` / `D_full` | 77.78% | **100.00%** | 63.64% | **100.00%** | **0.00%** | **0.00** | **100.00%** | 4 over-abst |

Notice the crisp issuer heterogeneity: on **AU Small Finance Bank**, `C_fast` achieved **`100.00%` Conditional Accuracy, `0.00%` FPR, `INR 0.00` MAE, and `100.00%` Evidence Precision** (vs. `A_fast`'s `15.38%` FPR and `75.51%` Evidence Precision). Conversely, **Axis Bank** drove the majority of `C_fast`'s over-abstentions (7/13, from dense multi-tier cashback T&Cs and multi-column KFS tables), while **Standard Chartered Smart Card P1** drove 3 of `C_fast`'s 4 miscomputed answers (`MAE = INR 91.46`, including `C_fast`'s sole discrepancy FP on `v2_sc_09`).

#### Table 3.6: Performance by Task Category (`E2E Acc` / `Cond. Acc` / `FPR`)

| Task Category ($n$; ans / abst) | `A_frontier` | `A_fast` | `B_fast` | `C_fast` / `D_full` |
|---|---|---|---|---|
| `numerical_fee_slab_gst` (14; 14/0) | **100.0%** / **100.0%** / 0.0% | **100.0%** / **100.0%** / 0.0% | 85.7% / 100.0% / 0.0% | 71.4% / **100.0%** / **0.0%** *(4 over-abst)* |
| `forex_dcc_cashback_exclusions` (13; 13/0) | **100.0%** / **100.0%** / 0.0% | **100.0%** / **100.0%** / 0.0% | 38.5% / 50.0% / 40.0% | 30.8% / 57.1% / 20.0% *(6 over-abst, 3 err)* |
| `historical_version_shift` (12; 6/6) | **100.0%** / **100.0%** / 0.0% | 91.7% / 85.7% / 10.0% | 33.3% / 27.3% / 60.0% | 75.0% / 75.0% / **0.0%** *(2 over-abst, 1 err)* |
| `missing_info_ambiguous_abstention` (11; 0/11) | **100.0%** / — / **0.0%** | 90.9% / — / 9.1% | 72.7% / — / 27.3% | **100.0%** / — / **0.0%** *(11/11 perfect)* |
| `adversarial_layout_stress` (6; 3/3) | 83.3% / **100.0%** / **0.0%** | **100.0%** / **100.0%** / **0.0%** | 66.7% / 50.0% / 25.0% | 83.3% / **100.0%** / **0.0%** *(1 over-abst: `v2_ax_19`)* |

**Category Diagnostics:** `C_fast` achieved **$100.0\%$ E2E on `missing_info_ambiguous_abstention` ($11/11$)**, **$100.0\%$ Conditional Accuracy and $0.0\%$ FPR on both `numerical_fee_slab_gst` and `adversarial_layout_stress`** (tying `A_frontier` at $83.3\%$ on adversarial layouts, including passing the CMap-garbled 15-column Standard Chartered Ultimate P3 stress test `v2_sc_17` and the broken-kerning AU KFS test `v2_au_18`!), and **$100.0\%$ Abstention Accuracy ($6/6$) on `historical_version_shift`**. Nearly the entire E2E deficit concentrates in a single category: **`forex_dcc_cashback_exclusions` (`30.8%` E2E)**, where multi-tier merchant cashback rules and dual-rate intra-table forex revisions overwhelmed single-clause compilation.

### 3.6 RQ3: In-Distribution (`v1.1`) vs. Blind Out-of-Distribution (`test_v2`) Generalization

Table 3.7 contrasts Phase 1 (`benchmark_v1.json`, `eval_20261228T153727Z`) against Phase 2 (`CFCR-Bench-v2-Blind`, `phase2_blind_20261228T233932Z`) holding the extraction model (`gemini-helium`) and prompt version (`eval-prompts-v1.0.0`) constant.

| System / Variant | Benchmark Split ($N$) | E2E Acc | Cond. Acc | Ans. Cov | Abst. Acc | FPR | MAE (INR) | Ev. Prec | AURC (All) | Brier |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`A_fast`** (`System A`) | `v1.1` All ($N=30$: HDFC/ICICI/SBI/RBI) | 93.33% | 94.74% | 94.74% | 90.91% | 6.67% | 0.00 | 96.00% | 0.0077 | 0.1552 |
| | `v1.1` Held-Out ($N=15$: ICICI/SBI/RBI) | 93.33% | 90.00% | 100.00% | 83.33% | 11.11% | 0.00 | 93.33% | — | — |
| | **`test_v2` Blind OOD ($N=56$: Axis/SC/AU)** | **96.43%** (+3.10 pp) | **94.74%** (0.00 pp) | **100.00%** (+5.26 pp) | **90.00%** (-0.91 pp) | **5.56%** (-1.11 pp) | **0.00** | **87.67%** (-8.33 pp) | **0.0039** | 0.1658 |
| **`B_fast`** (`System B`) | `v1.1` All ($N=30$) | 70.00% | 65.22% | 94.74% | 54.55% | 33.33% | 131.16 | 93.94% | 0.2515 | 0.2322 |
| | **`test_v2` Blind OOD ($N=56$)** | **58.93%** (-11.07 pp) | **55.00%** (-10.22 pp) | **86.11%** (-8.63 pp) | **55.00%** (+0.45 pp) | **33.33%** (0.00 pp) | **285.48** | **100.00%** | **0.2886** | 0.2544 |
| **`C_fast`** (`System C`) | `v1.1` All ($N=30$) | 93.33% | 100.00% | 89.47% | 100.00% | 0.00% | 0.00 | 100.00% | 0.0000 | 0.0001 |
| | `v1.1` Held-Out ($N=15$) | 86.67% | 100.00% | 77.78% | 100.00% | 0.00% | 0.00 | 100.00% | — | — |
| | **`test_v2` Blind OOD ($N=56$)** | **69.64%** (-23.69 pp) | **82.61%** (-17.39 pp) | **63.89%** (-25.58 pp) | **100.00%** (0.00 pp) | **2.78%** (+2.78 pp) | **41.57** | **100.00%** (0.00 pp) | **0.0242** | 0.1220 |

**RQ3 Verdict:** Direct QA (`A_fast`) generalized effortlessly to unseen issuers (`+3.10 pp` E2E), though its verbatim citation accuracy degraded by `-8.33 pp` (`96.00% -> 87.67%`). By contrast, `C_fast` experienced a **$-23.69\text{ pp}$ OOD E2E generalization drop** (`-17.03 pp` relative to `v1.1`'s held-out split) because unseen issuers use compositional multi-clause T&C structures (especially cashback schedules and split-row tables) that never appeared in `v1`'s 4 issuers. Encouragingly, the compiler's two core architectural invariants—**`100.00%` abstention accuracy on unanswerable scenarios (`20/20`)** and **`100.00%` verbatim PDF-grounded citation precision (`30/30` PyMuPDF bboxes)**—held with **zero degradation** under complete issuer shift.

---

## 4. Failure Taxonomy & Qualitative Case Analysis on Unseen Issuers

We account exhaustively for **every single non-passing case** of `C_fast`/`D_full` ($17/56$: $4$ miscomputed answers and $13$ over-abstentions; $0$ errors on the 20 abstain-expected cases), followed by concrete failure cases for `A_frontier`, `A_fast`, and `B_fast`.

### 4.1 Complete Exhaustive Failure Taxonomy of Frozen `C_fast` / `D_full` ($17/56$ Cases)

| Bucket | Root Cause Mechanism | Count | Error Type | Exact `case_id`s |
|---|---|---:|---|---|
| **F1** | **Cross-Clause Split & Compositional Rule Assembly Failure** | **5** | 4 incorrect (incl. 1 FP) + 1 over-abst | `v2_ax_12_cashback_waiver_post_jun2024_rent_excl`, `v2_sc_07_smart_online_2pct_rounding_uncapped`, `v2_sc_08_smart_online_2pct_cap_1000_discrepancy`, `v2_sc_09_smart_offline_1pct_prior_cap_exhaustion` *(sole FP)*, `v2_sc_10_smart_fuel_exclusion_zero_cashback` |
| **F2** | **Multi-Tier Cashback / Merchant-Category Disambiguation Ambiguity** | **3** | 3 over-abst | `v2_ax_07_flipkart_rent_exclusion_zero_cashback`, `v2_ax_08_airtel_zomato_10pct_cap_200`, `v2_ax_09_airtel_fuel_exclusion_zero_cashback` |
| **F3** | **Intra-Table Dual-Rate Revision Without `effective_until` Supersession** | **3** | 3 over-abst | `v2_au_05_zenith_plus_zero_forex_post_dec2026`, `v2_au_06_zenith_plus_zero_forex_discrepancy`, `v2_au_09_zenith_plus_forex_exact_dec1_2026_boundary` |
| **F4** | **Strict `pdfplumber` Table-Row Rejection on Wrapped Multi-Line Cells** | **2** | 2 over-abst | `v2_ax_14_rewards_waiver_exact_200k_post_mar2023`, `v2_sc_02_lpc_partial_payment_mad_satisfied` |
| **F5** | **Strict Effective-Date Provenance Rejection (Post-Dated / Multi-Date Header)** | **2** | 2 over-abst | `v2_ax_19_sosc_dense_10col_select_waiver_gold_excl`, `v2_au_04_gst_18pct_transport_notice_jun2026` |
| **F6** | **Interest Formula vs. Illustration Disambiguation & Missing Methodology Field** | **2** | 2 over-abst | `v2_ax_03_interest_dec2024_daily_decimal_rounding`, `v2_ax_04_interest_dec2024_overcharge_discrepancy` |
| **Total** | **All `C_fast`/`D_full` Non-Passing Cases** | **17** | **4 incorrect + 13 over-abst** | **100% of failures accounted for (0/20 failures on abstain-expected cases)** |

#### Forensic Analysis of Each Failure Bucket

1. **Bucket F1 — Cross-Clause Split & Compositional Rule Assembly (`5` cases; accounts for 100% of `C_fast`'s 4 numerical errors and sole FP):**
   - **`v2_ax_12_cashback_waiver_post_jun2024_rent_excl` (Axis Bank):** Page 9 states the INR 4,00,000 spend waiver (`effective_from=2024-06-01`), while Page 11 lists rent/wallet/gold exclusions in a separate footnote. `gemini-helium` emitted two separate `annual_fee_waiver` raw rules: `annual_fee_waiver_01` (threshold INR 4,00,000, `excluded_categories=[]`, verified) and `annual_fee_waiver_02` (exclusion list without a threshold amount, dropped as `incomplete_rule`). Executing `annual_fee_waiver_01` alone evaluated gross spend `430,000 >= 400,000 -> waived=True` (gold: `waived=False` after deducting INR 90,000 rent spend -> INR 340,000 net).
   - **`v2_sc_07`, `v2_sc_08`, `v2_sc_09`, `v2_sc_10` (Standard Chartered Smart Credit Card P1):** Standard Chartered splits earn rates (`2%` online, `1%` other), monthly caps (`INR 1,000` / `INR 500`), fuel exclusions, and the `W.e.f 21 August, 2024` client-level cap notice across separate bullets on Page 1. Because each rule is lowered and date-checked in isolation:
     - On `v2_sc_07` (online spend `INR 23,456.75`, expected `INR 469.14`) and `v2_sc_08` (online spend `INR 68,000`, expected `INR 1,000.00` cap), the `2%` online rate conflicted with the undated `INR 1,000` cap bullet (`CONFLICTING_CLAUSES`), leaving only the `1%` uncapped client-level bullet verified (`cashback_limit_client_level_other_06`), producing `INR 234.57` (`err = 234.57`) and `INR 680.00` (`err = 320.00`). Notably, `derive_case_confidence` penalized both cases to `0.6500` due to the conflict warning!
     - On **`v2_sc_09` (`C_fast`'s ONLY False Positive across all 56 cases)**, the offline `1%` rule lacked an explicit clause date while the `W.e.f 21 August, 2024` bullet extracted `rate_percent="2", cap_inr=None` for `category="cap_level_and_earn_rate"`. Executing that single surviving rule computed `24,000 * 2% = INR 480.00` instead of `min(240, 500 - 380) = INR 120.00` (`err = 360.00`), falsely flagging a consistent `INR 120.00` reported cashback as discrepant (`actual_discrepancy=True`, `expected_discrepancy=False`, `conf=0.9800`).
     - On `v2_sc_10` (fuel exclusion), every cashback rule failed as `missing_effective_date` or `incomplete_rule`, causing safe over-abstention.
   - **Architectural Lesson:** Future neuro-symbolic compilers require a **two-stage clause-linking/composition pass** (or modifier attachment schema) that binds cross-clause exclusions, caps, and shared effective dates onto parent fee/cashback rules before verification, rather than dropping modifier-only bullets as `incomplete_rule`.

2. **Bucket F2 — Multi-Tier Cashback / Merchant-Category Disambiguation (`3` over-abstentions: `v2_ax_07`, `v2_ax_08`, `v2_ax_09`):**
   - Multi-tier co-branded cards (Flipkart Axis: 7.5% Myntra / 5% Flipkart / 5% Cleartrip; Airtel Axis: 25% Airtel / 10% Utilities / 10% Preferred Merchants Zomato-Swiggy-BigBasket / 1% Base) cleanly compiled 3–4 verified `cashback_limit` rules per document. When queried on `Zomato` (`v2_ax_08`), `rent` (`v2_ax_07`), or `fuel` (`v2_ax_09`), the frozen `rule_selector.py` could not deterministically resolve free-form merchant/exclusion names across 3–4 verified `fee_subtype` labels and safely abstained (`Ambiguous rule match: 3/4 verified 'cashback_limit' rules match`). Crucially, `B_fast` blindly picked the first tier and hallucinated `INR 3,600.00`, `INR 862.50`, and `INR 2,375.00` on these exact three cases!

3. **Bucket F3 — Intra-Table Dual-Rate Revision Without `effective_until` Supersession (`3` over-abstentions: `v2_au_05`, `v2_au_06`, `v2_au_09`):**
   - AU Small Finance Bank MITC P12 lists both legacy (`0.99%` for `Zenith+, NOMO, Traverse`) and revised (`0%` for `ixigo AU, Zenith+ (Effective 1st Dec 26)`) forex fees in adjacent rows of the same table. `gemini-helium` extracted both rows for `AU Zenith+ Credit Card` and attached `effective_from=2026-12-01` to both without inferring `effective_until=2026-11-30` on the legacy row. The frozen compiler detected `CONFLICTING_CLAUSES` (`0.99%` vs. `0%` on overlapping dates: `v2_au_06`, `v2_au_09`) or `Ambiguous rule match: 2 verified 'foreign_transaction_fee' rules` (`v2_au_05`) and safely refused to guess—preventing `B_fast`'s 3 numerical errors (`INR 846.95`, `INR 584.10`, `INR 210.28` vs. `INR 0.00`).

4. **Bucket F4 — Wrapped Multi-Line PDF Table Rejection (`2` over-abstentions: `v2_ax_14`, `v2_sc_02`):**
   - On `v2_ax_14` (Axis MITC P8 Rewards waiver) and `v2_sc_02` (Standard Chartered MITC P5 LPC), verbatim quotes passed `NORMALIZED_MATCH` and effective dates parsed cleanly (`2023-03-01` and `2024-05-01`), but `pdfplumber` split wrapped multi-line cells across adjacent physical rows, causing `verify_table_association` to reject both rules with `table_row_mismatch`.

5. **Bucket F5 — Strict Effective-Date Provenance Guards (`2` over-abstentions: `v2_ax_19`, `v2_au_04`):**
   - On `v2_ax_19` (Axis 10-column Key Fact Sheet), the header says `Last updated on 18th December 2026`—strictly *after* `as_of_date = 2025-05-01`—with no clause-level effective date. **Both `C_fast` and `A_frontier` (`gemini-4-carbon`) abstained on `v2_ax_19` for this exact temporal ambiguity!**
   - On `v2_au_04` (AU Transport/Fuel notice P1), the page specifies two distinct effective dates (`2026-06-14` for Transportation, `2026-07-01` for Fuel) while the `18% GST` footnote carries no standalone date, triggering the compiler's multi-date ambiguity abstention (`missing_effective_date`).

6. **Bucket F6 — Interest Methodology & Illustration Disambiguation (`2` over-abstentions: `v2_ax_03`, `v2_ax_04`):**
   - On `v2_ax_03`, `gemini-helium` extracted both the daily interest formula paragraph and the Cash Withdrawal Interest Illustration table as two verified `interest_rate` rules (`Ambiguous rule match: 2 verified 'interest_rate' rules match`). On `v2_ax_04`, `gemini-helium` left `methodology` unset in the raw parameter JSON, causing the interpreter's anti-assumption guard to refuse (`missing=['interest_methodology']`).

### 4.2 Qualitative Failure Analysis of `A_frontier`, `A_fast`, and `B_fast`

- **`A_frontier` (`1/56` non-passing: `v2_ax_19_sosc_dense_10col_select_waiver_gold_excl`):** `gemini-4-carbon` achieved $100\%$ precision on every answered case ($35/35$) and $100\%$ abstention accuracy ($20/20$). Its sole non-passing case was an arguably justifiable conservative abstention on `v2_ax_19` citing the post-dated `18th December 2026` KFS footer and missing GST percentage—identical to `C_fast`'s abstention rationale. However, $5.22\%$ of its citations (`Ev. Prec = 94.78%`, dropping to `88.89%` on AU Small Finance Bank) failed exact/normalized verbatim quote checks.
- **`A_fast` (`2/56` non-passing — BOTH False-Positive Hallucinations on AU Small Finance Bank):**
  1. `v2_au_10_zenith_plus_forex_pre_dec2026_abstain`: Given `as_of_date = 2026-08-15` (before the `Effective 1st Dec 26` revision, where the prior `0.99%` row lacks an explicit effective start date), `A_fast` hallucinated `total_amount_inr = 467.28` (`base = 396.00`) while producing **3/4 fabricated non-verbatim citations (`citation_not_found:p12`)**. Both `C_fast` and `A_frontier` abstained cleanly.
  2. `v2_au_16_zenith_plus_missing_tx_amount_abstain`: When the prompt intentionally omitted `foreign_tx_inr`, `A_fast` emitted `status="computed", total_amount_inr="0.00"` (assuming `0% * unknown = 0.00` instead of abstaining on missing required input) with **2/4 unverified citations (`citation_not_found:p12`)**. `C_fast`, `B_fast`, and `A_frontier` all abstained cleanly.
- **`B_fast` (`23/56` non-passing — Catastrophic Unverified Failure Modes):**
  - **9 `failed_to_abstain` false positives** across all three unseen issuers (`v2_ax_11` computing `INR 47,200.00` prior to a July 2027 revision; `v2_ax_13` `INR 120.00` pre-Apr 2026; `v2_ax_15` `INR 1,416.00` on undated LPC; `v2_ax_16` `INR 885.00` on undated forex; `v2_sc_11` `INR 1,416.00` pre-May 2024; `v2_sc_15` `INR 944.00` on undated forex; `v2_au_10` `INR 467.28` pre-Dec 2026; `v2_au_11` `INR 1,180.00` pre-Aug 2024; `v2_au_18` `INR 590.00` on undated broken-kerning KFS) — **all 9 completely eliminated (`9 -> 0`) by `C_fast`!**
  - **8 numerical / discrepancy errors (`MAE = INR 285.48`, Axis Bank `MAE = INR 737.50`):** `v2_ax_07` (`INR 3,600.00` vs. `0.00`), `v2_ax_09` (`INR 2,375.00` vs. `0.00`), `v2_ax_08` (`INR 862.50` vs. `200.00`), `v2_au_05` (`INR 846.95` vs. `0.00`), `v2_au_06` (`INR 584.10` vs. `0.00`), `v2_au_09` (`INR 210.28` vs. `0.00`), `v2_ax_12`, and `v2_ax_19`.
  - **1 `wrong_contract_version`:** On the 2-document temporal selection task (`v2_au_12_gst_multi_doc_version_select_2025`), `B_fast` blindly executed the newer June 2026 document (`doc_v2_au_rev_jun2026_p1`) instead of the active August 2024 revision (`doc_v2_au_rev_aug2024_p1`), whereas `C_fast` matched the exact active version.
  - **5 `over_abstention` cases:** `v2_ax_03`, `v2_ax_04`, `v2_sc_07`, `v2_sc_08`, `v2_sc_09`.

---

## 5. Threats to Validity, Limitations & Reproducibility

### 5.1 Threats to Validity & Limitations

1. **Sample Size & Statistical Power ($N=56$, $n_{\text{ans}}=36$, $n_{\text{abst}}=20$):** While $N=56$ nearly doubles `v1`'s size ($N=30$) and achieves high power for large effect sizes ($p = 3.05 \times 10^{-5}$ on `C_fast` vs. `A_frontier`; $\Delta\text{FPR} = -30.56\text{ pp}$ on `C_fast` vs. `B_fast`), it remains underpowered for subtle differences ($<5\text{ pp}$), such as `A_frontier` vs. `A_fast` ($p = 1.0000$) or `C_fast` vs. `B_fast` E2E accuracy ($+10.71\text{ pp}$, $p = 0.1796$).
2. **Single-Pass Live API Decoding Variance:** Each of the 280 variant-case runs reflects one live Interactions API execution. Multi-seed replication ($k \ge 3$ passes) would further narrow extraction variance on borderline cases (e.g., whether `gemini-helium` extracts 1 vs. 2 rules on `v2_ax_03`/`v2_ax_04`).
3. **Architectural Confidence Asymmetry in ECE:** Because `derive_case_confidence` rewards deterministic provenance signals absent in Direct QA (`A_frontier`, `A_fast`), raw ECE comparisons across Direct QA and Compiler families reflect differing confidence scales rather than strictly calibrated probabilities. Post-hoc temperature scaling or Platt calibration on a held-out validation fold would be required to compare probabilistic calibration on an equal footing; ranking metrics (`AURC`, `E-AURC`, `Cov@0%FPR`) remain invariant to monotonic rescaling and are the preferred cross-family metric.
4. **Input Scope & Document Length:** Each benchmark case provides the relevant candidate page excerpt(s) (1–3 pages per case, up to 19,215 characters) rather than forcing end-to-end retrieval over an unindexed 64-page MITC. Full-PDF page retrieval remains an orthogonal failure surface where `A_frontier` and `A_fast` could face longer-context degradation.
5. **PDF Parsing & OCR-Free Scope:** The frozen compiler relies strictly on digital PDF text layers (`PyMuPDF` + `pdfplumber`) without OCR. Wrapped multi-line cell splitting (`v2_ax_14`, `v2_sc_02`), custom font CMap garbling, and kerning anomalies limit deterministic table-row matching on unseen issuers.
6. **Comparative Pricing Reference:** USD costs use the documented `PRICING_TABLE` in `eval/metrics.py` solely for transparent relative comparison; actual billing depends on active Google AI Studio / Vertex AI contract rates.

### 5.2 Reproducibility & Artifact Manifest

All Phase 2 artifacts, exact scripts, and verification checks are stored in the repository under branch `phase2-research`:

- **Frozen Compiler Integrity Check (must output 0 bytes):**
  ```powershell
  git diff compiler-v1.2-frozen -- backend/compiler/
  ```
- **Re-run Full 5-Variant Blind Ablation (live Gemini Interactions API, 4 workers, checkpointed):**
  ```powershell
  d:\crashai\.venv\Scripts\python.exe -m eval.runners.run_phase2_ablation --workers 4
  ```
- **Deterministically Recompute All JSON/CSV/LaTeX Metrics from Saved Checkpoints (0 API calls):**
  ```powershell
  d:\crashai\.venv\Scripts\python.exe -m eval.runners.run_phase2_ablation --finalize-only
  ```
- **Generated Phase 2 Output Artifacts (`eval/results/phase2_blind/`):**
  - `checkpoint_cases.jsonl` — Per-case JSONL checkpoint log (`56` cases $\times$ `5` variants).
  - `ablation_summary.json` — Complete 5-variant metrics, issuer/category breakdowns, selective prediction, and paired significance tests (`compiler_git_tag: "compiler-v1.2-frozen"`, `compiler_commit: "5051f81"`).
  - `ablation_runs.json` — All `280` scored variant-case execution records with compiled schemas, traces, citations, and PDF bboxes.
  - `ablation_cases.csv` — Flat tabular export of all `280` variant-case rows.
  - `selective_prediction_summary.json` & `selective_prediction_summary.csv` — Full Risk-Coverage curves, AURC/E-AURC, 10-bin calibration tables, bootstrap 95% CIs, and exact McNemar tests.
  - `ablation_table.tex` — Publication-ready LaTeX `booktabs` ablation table.
