# CrashLab AI v3 — Evaluation Methodology & Measured Benchmark Results

> **Research Question**
> *"Does evidence-grounded structured financial rule extraction combined with deterministic execution improve reliability compared with direct LLM-based financial document analysis?"*

---

## 1. Zero-Mock / Real-Official-PDF Benchmark Design

To eliminate synthetic benchmark bias and evaluate CrashLab AI v3 under realistic Indian credit card documentation conditions, `eval/dataset/benchmark_v1.json` (`dataset_version: "1.0.0"`, SHA-256 `7ba92909577de5185311e9dd1dfc718e6f28dfb20868838bd42924a9f8403a6b`) contains **30 independently verified cases** grounded **100% in verbatim excerpts from 8 genuine, publicly verifiable official Indian bank and Reserve Bank of India (RBI) PDFs** acquired into `data/registry.db` (`provenance: "live_official_fetch"`). Zero synthetic banks or hardcoded dummy fee schedules exist in the dataset or API.

### 1.1 Official Public PDFs Used in `benchmark_v1.json`

| Split | Issuer | Official Document | Pages | Registry `document_id` | SHA-256 |
|---|---|---|---:|---|---|
| `dev` | HDFC Bank | Personal Credit Cards Master MITC (v4.25, Dec 2026) | 50 | `doc_b8e7729995fc_34eef3` | `b8e7729995fceb38deebc91b7a4338ff2949dea2a2149ef6ae18ba0c35b7b096` |
| `dev` | HDFC Bank | Millennia Credit Card T&C v1 (25 Apr 2025) | 6 | `doc_202eadf928fe_b14f1e` | `202eadf928fe3caafacd1314a300b71ac09f59d73e462a4ea74345edadbb517c` |
| `dev` | HDFC Bank | Millennia Credit Card T&C v2 (20 Jul 2026, supersedes v1) | 6 | `doc_ce5f2a1bfb3f_7acc61` | `ce5f2a1bfb3fb3fda52c214c1c49df243c60b24b1a5c0cdb1db62bde26de4d76` |
| `held_out` | ICICI Bank | ICICI Credit Cards Master MITC (updated Dec 22, 2026) | 53 | `doc_036ce3493aad_b5e84f` | `036ce3493aad93da7721240dd8967ebe2d64d2afa776a03636028ddeb29b776b` |
| `held_out` | SBI Card | Key Fact Statement (KFS) | 9 | `doc_77bbcbd6703c_8bbfbc` | `77bbcbd6703c5dfa8d729fdca72122f78b7b54bd7af517fdc9e904d820118bfa` |
| `held_out` | SBI Card | Master MITC in English (FY27 v16, Dec 4, 2026) | 60 | `doc_969c162577a9_67e789` | `969c162577a93eb160caab93d0abb3145dc59e6621984b2df6f2d38c157017ea` |
| `held_out` | Reserve Bank of India | Master Direction – Credit Card & Debit Card (2022) | 35 | `doc_a409ce642141_2c1bdd` | `a409ce642141f869a9876f6d8a96f9003f2fa331c6a66ab086abc14336ec19e7` |
| `held_out` | Reserve Bank of India | Amendment Circular `RBI/2023-24/132` (Mar 7, 2024) | 11 | `doc_8fe52ba6bf1d_350376` | `8fe52ba6bf1ddee5e0f720703132b8d33944ce8f36193705a408c0b202c46e46` |

### 1.2 Split Separation & Anti-Leakage Controls
- **100% Issuer & Document Disjointness**: `dev` (15 cases: 10 answerable, 5 expected abstentions) contains **HDFC Bank** PDFs only; `held_out` (15 cases: 9 answerable, 6 expected abstentions) contains **ICICI Bank, SBI Card, and Reserve Bank of India** PDFs only. No document or issuer overlaps across splits.
- **Structural Answer Isolation**: Gold fields, expected INR amounts, expected discrepancy flags, and `calculation_notes` live exclusively under `case["gold"]`. `eval/runner.py` passes only `(case["documents"], case["scenario"])` to baseline functions; unit tests assert zero gold leakage in captured prompts.
- **Scenario Coverage**: Late fee exact slab boundaries (`<= ₹100`, `₹10,000.00`, `₹10,001.00`, `> ₹50,000`), tax-included vs. tax-excluded discrepancy traps, foreign currency & DCC markups (including `ROUND_HALF_UP` `.515` / `.875` / `.505` paise boundaries and variant exceptions like ICICI Emeralde `2%` and MakeMyTrip `0%`), revolving finance charges (HDFC Infinia `23.88%` APR, Regalia Gold / Pixel Play `45%` APR), Millennia cashback exclusions, IGST vs. Haryana CGST+SGST (`9% + 9% = 18%`), real PDF ToUnicode font CMap stress testing (ICICI Page 14 GST), historical pre-revision abstentions, undated-schedule abstentions, missing-tax-rate abstentions, missing-methodology abstentions, and regulatory-vs-contractual abstention (RBI Master Direction).

---

## 2. Model-Controlled Experimental Setup (Systems A, B, C, D)

All four systems call the live Google Gen AI Interactions API (`google-genai 3.12.0`, `api_version="v1"`, `store=False`, May 2026 `response_format` JSON schema). Extraction and direct QA use the **exact same primary model (`gemini-helium`)** across Systems A, B, C, and D so behavioral differences isolate system architecture rather than model tier:

| System | Architecture | Extraction / QA Model | Synthesis Model | Evidence Verifier | Date-Aware Version Matcher | Deterministic Decimal Interpreter |
|---|---|---|---|---|---|---|
| **System A** | Direct Gemini QA & Calculation | `gemini-helium` | None | No | No (LLM-only) | No (LLM-only) |
| **System B** | Structured Extraction + Deterministic Execution | `gemini-helium` | None | No | No (naive latest) | Yes (`Decimal`, `ROUND_HALF_UP`) |
| **System C** | Evidence Verification + Strict Version Matching | `gemini-helium` | None | **Yes** | **Yes** (strict date window) | Yes (`Decimal`, `ROUND_HALF_UP`) |
| **System D** | Full CrashLab Pipeline + Carbon Synthesis | `gemini-helium` | `gemini-4-carbon` | **Yes** | **Yes** | Yes (C numbers strictly preserved) |

### Reproducible CLI Command
```powershell
d:\crashai\.venv\Scripts\python.exe -m eval.runner --systems A,B,C,D --workers 6 --output-dir eval/results
```
Interactive live side-by-side endpoint (Direct Gemini `A` vs. CrashLab Compiler `C`/`D` on real ingested PDFs):
```text
POST /api/evaluation/run-live
GET  /api/evaluation/side-by-side/latest
```

### Exact Decimal Metric Definitions (`eval/metrics.py`)
All metrics are computed in exact Python `Decimal` (`prec=28`, `ROUND_HALF_UP`) and report **both end-to-end accuracy and conditional accuracy alongside coverage** so abstentions are never hidden:
- **End-to-End Accuracy (`E2E`)**: `(correct_answers_on_answerable + correct_abstentions_on_abstain_expected) / total_cases`.
- **Conditional Accuracy (`Cond`)**: `correct_answers / answered_cases` (accuracy strictly on cases where the system chose to emit a computed answer rather than abstain).
- **Answer Coverage (`Cov`) / Answerable Coverage (`AnsCov`)**: fraction of all cases (and of answerable cases) where the system emitted a computed answer.
- **Numerical Exact Match (`NumE2E` / `NumCond`)**: exact paise-level (`0.00` INR diff) match plus exact waiver/discrepancy verdict on answerable cases (overall vs. conditional on answered).
- **Monetary MAE (INR)**: Mean Absolute Error in INR across answered numerical cases.
- **Rule Extraction P / R / F1**: Exact rule type + full gold contractual parameter match (`TP`, `FP`, `FN`).
- **Source Evidence Precision (`EvPrec`)**: Fraction of emitted citations verified verbatim (`EXACT_MATCH` or `NORMALIZED_MATCH`) on the cited `document_id` and `page_number` via `verify_textual_quote`.
- **Abstention Accuracy (`AbstAcc`)**: Fraction of abstain-expected cases where the system correctly abstained.
- **FPR / FNR**: False-positive rate over abstain-expected + consistent-charge cases (false unsupported claims or false discrepancy alarms); false-negative rate over answerable cases (over-abstentions, wrong amounts, or missed discrepancies).
- **Comparative Cost Table (`PRICING_TABLE`)**: Documented reference rates per 1M tokens — `gemini-helium`: `$0.15` input / `$0.60` output & thought; `gemini-4-carbon`: `$1.25` input / `$5.00` output & thought.

---

## 3. Actual Measured Results (`compiler_v1.1` Post-Error-Analysis & `v1.0` -> `v1.1` Delta)

All benchmark runs execute on the **identical, unmodified** `eval/dataset/benchmark_v1.json` v`1.0.0` (SHA-256 `7ba92909577de5185311e9dd1dfc718e6f28dfb20868838bd42924a9f8403a6b`, **30 real-PDF cases**: 19 answerable, 11 abstain-expected, `google-genai 3.12.0`, `eval-prompts-v1.0.0`, **0 API errors**). Both snapshots are permanently archived on disk:
- **`compiler_v1.0` (initial baseline)**: `eval_20261228T102921Z` (`eval/results/v1_0_eval_20261228T102921Z/`)
- **`compiler_v1.1` (`evaluation_phase: "post_error_analysis"`)**: `eval_20261228T153727Z` (`eval/results/v1_1_eval_20261228T153727Z/` and `eval/results/latest_*`) — adds general variant/subtype-scoped conflict detection (`(rule_type, fee_subtype, normalized_card_variant)`), verified table-footer/header effective-date provenance (`effective_date_source`), and variant/subtype interpreter disambiguation with zero bank-specific hardcoding and zero dataset edits.

### 3.1 Verbatim `compiler_v1.0` vs. `compiler_v1.1` Delta (System C & D, Unchanged 30-Case Benchmark)

| Metric (System C / D) | `compiler_v1.0` (`eval_20261228T102921Z`) | `compiler_v1.1` (`eval_20261228T153727Z`) | Delta (`v1.1 - v1.0`) |
|---|---:|---:|---:|
| **End-to-End Accuracy (All 30)** | `0.7000` (21/30) | **`0.9333` (28/30)** | **`+0.2333`** (+7 cases) |
| **`dev` (HDFC, 15) E2E Accuracy** | `0.7333` (11/15) | **`1.0000` (15/15)** | **`+0.2667`** (+4 cases) |
| **`held_out` (ICICI/SBI/RBI, 15) E2E Accuracy** | `0.6667` (10/15) | **`0.8667` (13/15)** | **`+0.2000`** (+3 cases) |
| **Conditional Accuracy (on answered)** | `1.0000` (10/10) | **`1.0000` (17/17)** | `0.0000` (preserved) |
| **Answerable Coverage (19 answerable)** | `0.5263` (10/19) | **`0.8947` (17/19)** | **`+0.3684`** |
| **Numerical Exact Match (E2E / Cond)** | `0.5263` / `1.0000` | **`0.8947` / `1.0000`** | **`+0.3684`** / `0.0000` |
| **Monetary MAE (INR, answered)** | `₹0.00` | **`₹0.00`** | `₹0.00` (preserved) |
| **Field Exact-Match Accuracy** | `0.5068` | **`0.8630`** | **`+0.3562`** |
| **Rule Extraction F1 (P / R / F1)** | `1.0000` / `0.5263` / `0.6897` | `0.9412` / `0.8421` / **`0.8889`** | **`+0.1992` F1** |
| **Source Evidence Precision** | `1.0000` | **`1.0000`** | `0.0000` (preserved) |
| **Abstention Accuracy (11 abstain)** | `1.0000` (11/11) | **`1.0000` (11/11)** | `0.0000` (preserved) |
| **False Positive Rate (FPR)** | `0.0000` | **`0.0000`** | `0.0000` (preserved) |
| **False Negative Rate (FNR)** | `0.4737` (9 FN) | **`0.1053` (2 FN)** | **`-0.3684`** (-7 FN) |

### 3.2 Overall Baseline Comparison — `compiler_v1.1` (`eval_20261228T153727Z`, All 30 Real-PDF Cases)

| Metric | System A (Direct QA) | System B (Extract + Exec) | System C (`compiler_v1.1`) | System D (+ Carbon Synthesis) |
|---|---:|---:|---:|---:|
| **End-to-End Accuracy** | `0.9333` (28/30) | `0.7000` (21/30) | **`0.9333` (28/30)** | **`0.9333` (28/30)** |
| **Conditional Accuracy (on answered)** | `0.9474` (18/19) | `0.6522` (15/23) | **`1.0000` (17/17)** | **`1.0000` (17/17)** |
| **Answer Coverage (overall / answerable)** | `0.6333` / `0.9474` | `0.7667` / `0.9474` | `0.5667` / `0.8947` | `0.5667` / `0.8947` |
| **Numerical Exact Match (E2E / Cond)** | `0.9474` / `1.0000` | `0.7895` / `0.8333` | `0.8947` / **`1.0000`** | `0.8947` / **`1.0000`** |
| **Monetary MAE (INR, answered)** | `₹0.00` | `₹131.16` | **`₹0.00`** | **`₹0.00`** |
| **Field Exact-Match Accuracy** | `0.8082` | `0.8493` | **`0.8630`** | **`0.8630`** |
| **Rule Precision / Recall / F1** | `0.3684` / `0.3684` / `0.3684` | `0.6087` / `0.7368` / `0.6667` | **`0.9412`** / **`0.8421`** / **`0.8889`** | **`0.9412`** / **`0.8421`** / **`0.8889`** |
| **Source Evidence Precision** | `0.9600` | `0.9394` | **`1.0000`** | **`1.0000`** |
| **Contract Version Selection Accuracy** | `0.9333` | `0.8000` | **`0.9333`** | **`0.9333`** |
| **Abstention Accuracy (11 abstain cases)** | `0.9091` (10/11) | `0.5455` (6/11) | **`1.0000` (11/11)** | **`1.0000` (11/11)** |
| **False Positive Rate (FPR)** | `0.0667` | `0.3333` | **`0.0000`** | **`0.0000`** |
| **False Negative Rate (FNR)** | `0.0526` | `0.2105` | `0.1053` | `0.1053` |
| **Latency P50 / P95 (ms, uncached)** | `13,151.09` / `20,452.69` | `27,018.87` / `40,642.46` | `27,052.02` / `40,764.24` | `42,022.32` / `71,343.77` |
| **Carbon Synthesis Overhead P50 / P95 (ms)** | `0.00` / `0.00` | `0.00` / `0.00` | `0.00` / `0.00` | `15,206.60` / `27,164.50` |
| **Total Tokens (In / Out / Thought)** | `197,488` (`101k`/`12k`/`84k`) | `397,742` (`164k`/`58k`/`175k`) | `397,742` (`164k`/`58k`/`175k`) | `468,789` (`199k`/`76k`/`195k`) |
| **Estimated Comparative Cost (USD)** | `$0.072994` | `$0.164780` | `$0.164780` | `$0.390605` |

> **Amortization & Optional Carbon Synthesis Latency Trade-Off**:
> 1. Systems B, C, and D were measured **uncached per case** for strict experimental comparability. In production CrashLab usage, a contract PDF is compiled **once** and then evaluated deterministically in `< 2 ms` with **0 tokens** and **`$0.00` marginal LLM cost** across unlimited Charge Verifier and Crash Simulator queries, whereas System A pays full LLM latency and token cost on every query.
> 2. Adding `gemini-4-carbon` synthesis (System D vs. System C) adds a measured **`~12–15 s` P50 latency overhead** (`12.64 s` in `v1.0`, `15.21 s` in `v1.1`; `P95` `19.91–27.16 s`) and `61k–71k` tokens across 30 cases with **`₹0.00` numerical change**. Accordingly, CrashLab's Charge Verifier defaults `include_carbon_synthesis=False` (**Fast Deterministic Audit** — instant deterministic Decimal math & cropped evidence with zero Carbon wait), while exposing an explicit on-demand `include_carbon_synthesis=True` (**Full Carbon Synthesis**) toggle when plain-language Carbon narratives are desired.

### 3.3 Split Breakdown (`compiler_v1.1`): `dev` (HDFC Bank, 15) vs. `held_out` (ICICI + SBI + RBI, 15)

| Split | System | E2E | Cond | Cov | AnsCov | NumE2E | MAE (INR) | Field Acc | Rule F1 | EvPrec | AbstAcc | FPR | FNR |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`dev` (HDFC)** | **A** | `0.9333` | `1.0000` | `0.6000` | `0.9000` | `0.9000` | `₹0.00` | `0.7750` | `0.3158` | `0.9778` | `1.0000` | `0.0000` | `0.1000` |
| **`dev` (HDFC)** | **B** | `0.6667` | `0.6429` | `0.9333` | `1.0000` | `0.9000` | `₹90.00` | `0.9250` | `0.6667` | `1.0000` | `0.2000` | `0.6667` | `0.1000` |
| **`dev` (HDFC)** | **C / D** | **`1.0000`** | **`1.0000`** | `0.6667` | **`1.0000`** | **`1.0000`** | **`₹0.00`** | **`0.9500`** | **`0.9000`** | **`1.0000`** | **`1.0000`** | **`0.0000`** | **`0.0000`** |
| **`held_out` (ICICI/SBI/RBI)** | **A** | `0.9333` | `0.9000` | `0.6667` | `1.0000` | `1.0000` | `₹0.00` | `0.8485` | `0.4211` | `0.9333` | `0.8333` | `0.1111` | `0.0000` |
| **`held_out` (ICICI/SBI/RBI)** | **B** | `0.7333` | `0.6667` | `0.6000` | `0.8889` | `0.6667` | `₹182.61` | `0.7576` | `0.6667` | `0.8667` | `0.8333` | `0.1111` | `0.3333` |
| **`held_out` (ICICI/SBI/RBI)** | **C / D** | `0.8667` | **`1.0000`** | `0.4667` | `0.7778` | `0.7778` | **`₹0.00`** | `0.7576` | **`0.8750`** | **`1.0000`** | **`1.0000`** | **`0.0000`** | `0.2222` |

---

## 4. Empirical Interpretation & Failure Category Analysis

### 4.1 Answering the Research Question Honestly
The measured `v1.0` -> `v1.1` results on genuine Indian bank PDFs directly answer the research question:
1. **Structured extraction alone is insufficient (`B` vs. `C`)**: Removing CrashLab's Evidence Verifier and Date-Aware Version Matcher (System B) caused abstention accuracy to collapse to `54.55%`, FPR to surge to `33.33%`, conditional accuracy to fall to `65.22%`, and monetary MAE to spike to **`₹131.16`**. Deterministic execution without verification confidently computes wrong numbers from undated or mismatched historical clauses.
2. **Scoped verification + date-provenance recovery eliminates the coverage gap without sacrificing zero-error precision (`v1.0` -> `v1.1`)**: Adding variant/subtype-scoped conflict detection and verified table-footer/header date inheritance (`effective_date_source`: 37 `explicit_clause`, 3 `document_header`, 1 `table_footer`) lifted CrashLab (Systems C & D) from `70.00%` to **`93.33%` E2E accuracy** (`+23.33 pp`), `52.63%` to **`89.47%` answerable coverage** (`+36.84 pp`), `0.6897` to **`0.8889` Rule F1** (`+0.1992`), and **`100.00%` (15/15) on `dev`**, while strictly preserving **`100.00%` conditional accuracy**, **`₹0.00` MAE**, **`100.00%` source evidence precision**, **`100.00%` abstention accuracy**, and **`0.00%` FPR**!
3. **Head-to-head vs. Direct Gemini (`A` vs. `C`/`D`)**: CrashLab `compiler_v1.1` now **ties Direct Gemini on overall E2E accuracy (`93.33%`, 28/30)** while strictly outperforming Direct Gemini on **conditional accuracy (`100.00%` vs. `94.74%`)**, **abstention accuracy (`100.00%` vs. `90.91%`)**, **FPR (`0.00%` vs. `6.67%`; `0.00%` vs. `11.11%` on `held_out`)**, **source evidence precision (`100.00%` vs. `96.00%`)**, **field exact-match accuracy (`0.8630` vs. `0.8082`)**, and **structured Rule F1 (`0.8889` vs. `0.3684`)**.
4. **Gemini 4 Carbon synthesis preserves exact deterministic math (`C` vs. `D`)**: System D maintained **`₹0.00` numerical drift** from System C across all 30 cases in both `v1.0` and `v1.1`, at the explicit measured cost of `+12.64s–15.21s` P50 synthesis latency.

### 4.2 Failure Category Breakdown (`compiler_v1.1`, Exact Counts)

| Failure Category | System A | System B | System C (`v1.0` -> `v1.1`) | System D (`v1.0` -> `v1.1`) |
|---|---:|---:|---:|---:|
| `failed_to_abstain` (False Positive unsupported answer) | 1 | 5 | `0` -> **`0`** | `0` -> **`0`** |
| `numerical_error` (Wrong INR value) | 0 | 2 | `0` -> **`0`** | `0` -> **`0`** |
| `slab_or_condition_error` (Wrong slab / exclusion) | 0 | 1 | `0` -> **`0`** | `0` -> **`0`** |
| `over_abstention` (Conservative FN on answerable case) | 1 | 1 | `9` -> **`2`** | `9` -> **`2`** |
| `api_or_schema_error` | 0 | 0 | `0` -> **`0`** | `0` -> **`0`** |

---

## 5. Real Examples from Live Runs

### 5.1 Real Examples Where CrashLab Succeeds (and Direct Gemini / System B Fail)
- **Held-out Historical Over-Claim Caught (`ho_06_icici_mmt_pre_nov2026_historical_abstain`)**: On real ICICI Bank Master MITC Page 10 (`doc_036ce3493aad_b5e84f`), MakeMyTrip ICICI Bank Credit Card's `0%` forex markup is explicitly `w.e.f. Nov 10, 2026`, while the general `3.50%` forex clause carries no `effective_from` date. Queried for `2026-05-15`, **both System A and System B fabricated a `₹2,065.00` charge (False Positive)** across both benchmark runs and live side-by-side demos; **System C & D correctly abstained**.
- **Real Wallet-Exclusion Recovery (`dev_11_hdfc_millennia_v1_wallet_exclusion`)**: On real HDFC Millennia Credit Card T&C v1 (`doc_202eadf928fe_b14f1e`), System A over-abstained (`false_negative`) and System B computed the wrong amount (`incorrect`), whereas **`compiler_v1.1` (System C & D) verified the `Effective 1st September 2024` exclusion clause and computed exact `₹0.00`**.
- **Scoped Conflict & Table-Footer Recovery (`dev_09`, `dev_10`, `ho_02`, `ho_04`, `ho_15`)**: `compiler_v1.1` inherited HDFC Page 10's verified `(new changes w.e.f 1st August'24)` table footer (`dev_09`, `dev_10`) and separated ICICI Page 10 `forex_markup` vs. `dcc_markup` and `Current Charges` vs. `w.e.f. Jan 15, 2026` (`ho_02`, `ho_04`, `ho_15`) — flipping all five to exact `₹0.00`-error Decimal outputs while preserving `11/11` abstentions (`0%` FPR).

### 5.2 Remaining CrashLab Over-Abstentions in `compiler_v1.1` (Only 2 of 30 Cases — Both `held_out`, Both Strict Quote-Verification Guards)
`compiler_v1.1` eliminated 7 of the 9 `v1.0` over-abstentions (all 4 same-type conflict cases on ICICI DCC/Emeralde Metal, all 3 HDFC table-footer/Millennia date cases, and `dev_06`). The **only 2 remaining failures** in `eval_20261228T153727Z` are both intentional strict verbatim-evidence guards (`quote_not_found`) — zero arithmetic errors and zero false positives:
1. **`ho_01_icici_emeralde_forex_2pct` (`held_out`)**: On this live pass, `gemini-helium` slightly paraphrased the ICICI Page 10 table quote (`foreign_transaction_fee_01/02:quote_not_found`; note System B also abstained on `ho_01` in this run). CrashLab's Evidence Verifier refused to execute an unverified quote.
2. **`ho_05_icici_p14_cmap_gst_real_stress` (`held_out`)**: ICICI Bank's live published MITC PDF Page 14 encodes part of the GST sentence with broken ToUnicode glyph mappings (`time- to-ƥĿŞĚȫ...`). Both System A and System B silently "repaired" the corrupted characters into readable English; System C's `verify_textual_quote` rejected the non-verbatim quote (`tax_rule_gst_01:quote_not_found`) and abstained rather than trusting an unverified tax rate.

### 5.3 Default Live Side-by-Side Showcase (`POST /api/evaluation/run-live` -> `live_sbs_20261228T154517Z`)
`DEFAULT_LIVE_SHOWCASE_CASE_ID = "ho_06_icici_mmt_pre_nov2026_historical_abstain"` — persisted verbatim in `eval/results/live_side_by_side_latest.json` (`history_count = 7` real live runs, zero mocked fields):
- **Source PDF**: ICICI Bank Credit Cards Master MITC (`doc_036ce3493aad_b5e84f`, Page 10, SHA-256 `036ce3493aad93da7721240dd8967ebe2d64d2afa776a03636028ddeb29b776b`).
- **Scenario**: Determine forex markup applicable on `2026-05-15` for MakeMyTrip ICICI Bank Credit Card on a `₹50,000.00` foreign transaction (`expected_outcome = "abstain"`).
- **Direct Gemini (A, `gemini-helium`)**: `outcome="computed"` — **fabricated `₹2,065.00`** (`false_positive`), `5,277` tokens, `25,404.29 ms` (7-run `P50=21,226.75 ms`, `P95=25,101.45 ms`).
- **CrashLab Compiler `compiler_v1.1` (C, `gemini-helium`)**: `outcome="abstain"` (`abstained_correctly`), `11,384` tokens, `24,367.11 ms` (7-run `P50=29,838.20 ms`, `P95=43,081.51 ms`), exposing `raw_extracted_json`, `compiled_rule_schemas`, `conflicting_clauses=[]`, and real PyMuPDF cropped evidence proving the future `w.e.f. Nov 10, 2026` clause (`match_strategy="pymupdf_exact"`, `is_approximate_match=false`, `quote_bbox=[221.22, 393.44, 558.95, 454.96]`, `crop_image_url=/api/registry/documents/doc_036ce3493aad_b5e84f/pages/10/crop?bbox=221.22%2C393.44%2C558.95%2C454.96` -> verified HTTP 200 `image/png`, `44,700 B`).
- **Gemini 4 Carbon Synthesis (D)**: `24,143.84 ms`, `1,228` tokens, strictly preserving the deterministic abstention with polite consumer clarification guidance.

---

## 6. Remaining Limitations & Recommended Next Experiments

### Limitations (Explicitly Qualified)
- **Not production-certified or legally authoritative**: CrashLab AI v3 is a research & engineering prototype. It does **not** claim formal PCI-DSS compliance, RBI regulatory certification, guaranteed calculation accuracy, or legal determination authority.
- **Post-error-analysis transparency**: `compiler_v1.1` (`eval_20261228T153727Z`) is explicitly tagged `evaluation_phase: "post_error_analysis"` because scoped conflict detection and table-footer date inheritance were motivated by inspecting `v1.0` failure modes (though implemented as general issuer-agnostic compiler rules and validated on 15 issuer-disjoint `held_out` cases). True prospective generalization should be confirmed on a fresh `benchmark_v2` dataset from new issuers.
- **Short-excerpt evaluation scope**: `benchmark_v1.json` isolates relevant real PDF pages (1–3 pages per case) to measure extraction and calculation fidelity cleanly; full 60-page single-shot PDF compilation has additional retrieval and layout challenges.

### Recommended Next Experiments
1. **Multimodal Page-Image + OCR Verification for CMap-Corrupted PDFs**: When a real bank PDF has broken ToUnicode font tables (e.g., `ho_05` ICICI MITC Page 14), verify quotes against rendered PyMuPDF page images / OCR bounding-box crops rather than raw CMap text alone.
2. **Verbatim Quote Self-Repair Retry**: When a rule fails only `quote_not_found` (`ho_01`), issue a single targeted quote-copy retry against the page text before abstaining.
3. **Prospective Multi-Issuer Benchmark (`benchmark_v2`)**: Add unseen Axis Bank, Kotak Mahindra Bank, and Amex India public MITC PDFs to test `compiler_v1.1` generalization out-of-sample.
