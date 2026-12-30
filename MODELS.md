# MODELS.md — which models, why, and the alternatives

## 1. Are we building a VLM? No, and that's the right call
- **Building a VLM** means training: millions of image–text pairs, GPU clusters and weeks. Even *fine-tuning* an open model needs a labelled schematic→netlist dataset and a GPU. None of that is possible in 48 hours at $0, and none of it is what the problem asks for.
- **What we build** is the **system around a pre-trained VLM**: what it's asked (PROMPTS.md), the schemas it must answer in, the dual-view reconciliation, the validator, the datasheet grounding, the planner, and the compile/simulate/measure loop that decides whether its output is right.
  - The model is a replaceable component behind an adapter.
  - Swapping it is a config change, and the eval harness measures the effect.
- **Where we get the model:** we call it as a hosted service (inference API). "Importing from Hugging Face" means downloading open weights and **running them yourself on a GPU**. That's possible (§4), but there's no free, reliable GPU host to deploy it on for a public demo.

## 2. Default: Gemini Flash / Flash-Lite (free tier)

| Why | Detail |
|---|---|
| Free, no card | Free tier with per-project limits (Flash ≈ 20 requests/day, Flash-Lite ≈ 500/day). **The project has no billing account, so cost is provably $0** (SECURITY.md §4.2) |
| **Native PDF input** | The schematic PDF goes in byte for byte. Most open-model APIs accept only images, which would force us to rasterize the PDF, a step that brushes against "no image processing" (§4) |
| Structured output | A JSON schema with string enums, which is what makes the per-package pin enum possible |
| Quality | Best free vision option available to us. In SGAnalog, the best model scored 56.1% exact graph isomorphism **[source]** and Gemini 3.1 Pro (not free) 39.4% (v3 report figure **[verify]**), so even frontier models need the validation layers |
| Zero infrastructure | Nothing to host |

Costs and risks:
- The free tier's data may be used to improve Google's products (consent + public demo files only; SECURITY.md §4.8).
- Quotas are small and unpublished; caching and pre-parsed demo boards handle that (ARCHITECTURE.md §5).

## 3. The provider adapter (so the model really is swappable)

`cm/llm.py` exposes one interface: `call(task, parts, schema, model_key)`. There are two backends:
- **`gemini`:** the google-genai SDK. PDF and image parts; structured output.
- **`openai_compat`:** any OpenAI-compatible chat endpoint with image input (OpenRouter, a local Ollama/vLLM server). Image parts only. JSON-schema output where the server supports it; otherwise JSON mode plus our own Pydantic validation.

Each model key in `config/models.yaml` names `{provider, model_id, base_url?}`. No model ID appears in code.

**Rule for the schematic path on image-only providers:** we never rasterize a PDF ourselves (the no-image-processing rule on the schematic path). Image-only providers receive **PNG/JPG files as uploaded**. For the ablation, export a PNG directly from KiCad. If your KiCad version can't, take a full-page export without cropping or editing, and state that in the eval.

## 3b. A visitor's own key (added 25 Nov 2026)

- **Gemini key:** the same Gemini chain on the visitor's quota; no shared Groq/OpenRouter fallback.
- **Claude key (`sk-ant-…`):** every step on **Claude Sonnet 5.5** (`cm/llm.py` `_anthropic`, official `anthropic` SDK): the PDF or image goes as a document/image block, structured output through `output_config.format` (the schema is cleaned of length/number limits and closed with `additionalProperties: false`; pydantic re-checks the answer). Measured: Claude Haiku 5.5 read an unseen 10-page datasheet (16 registers, 3 rules) for $0.011, but misread a dense TQFP Nano-class board, so the owner chose Sonnet only. All Claude testing for the project cost about $1.50.
- A weak Claude reading (≥ 30 % of the target chip's pins uncertain) is re-read before anything is asked (`jobwork.weak_reading`).

## 4. Alternatives (checked 24 Nov 2026; free offers change weekly, so recheck before relying on any)

| Option | Free? | Vision? | Fits here? | Notes |
|---|---|---|---|---|
| **Gemini Flash / Flash-Lite** | Yes (small quotas) | Yes + PDF | **Default** | §2 |
| **OpenRouter `:free` models** | Yes, ≈ 50 requests/day (higher after a one-time credit purchase, per earlier research) | Some free vision models are listed (Qwen2.5-VL variants, inclusionAI Ling 3.0 Flash VL) **[verify each is still live]** | **Ablation only** | Image input only. The roster rotates. Each upstream provider has its own data policy **[check before uploading anything]** |
| **Self-hosted open weights** (e.g. a Qwen-VL model via Ollama or vLLM) from Hugging Face | Weights are free; compute isn't | Yes | **Local ablation if you have a GPU** | Best for privacy: data never leaves the machine. Open models were far behind frontier models on circuit connectivity in Knossos (v3 report figures; **[verify]** before quoting) |
| Hugging Face Inference Providers | Small monthly credits, reported removed in Oct 2026 (conflicting) | Some | No | Too uncertain for a demo |
| Cloudflare Workers AI | Free daily allowance | Some vision models (third-party lists name Llama 4 Scout) **[verify]** | Possible fallback | Image input only |
| GitHub Models | Reported retired July 2026 | — | No | — |
| **Groq** | Yes, free plan, no card; rate-limited, limits change (check console.groq.com/docs/rate-limits) | **Images only, no PDF.** Max 5 images per request; each image costs about 1–2 k tokens, i.e. heavily downscaled. Vision model listed on the free plan: `qwen/qwen3.6-27b` **[verify the current model list on the day]** | **Text-task backup + PNG ablation.** Not the schematic default | Sending a PDF schematic would force us to rasterize it (breaks rule 1), and a downscaled image loses small pin numbers on a dense board. Good for the text tasks (SPEC, GEN, REP, OV) as a second provider so a Gemini quota hit or outage doesn't stop codegen. JSON can fail validation (`json_validate_failed`): keep our Pydantic check + one retry |
| Azure OpenAI (or another tenant-hosted model) | Paid | Yes | **Production path (inside a cloud tenant)** | Inside the tenant boundary; not used here because of the $0 rule |

**Recommendation:**
- Keep Gemini as the default for the demo.
- Add **Groq as the fallback for text tasks** (SPEC, GEN, REP, OV) through the `openai_compat` adapter: `config/models.yaml` lists `text: [gemini flash-lite, groq <model>]`, tried in order on 429/5xx. Never for the schematic PDF. Its key is `GROQ_API_KEY` (API project only; never the build project).
- Add **one open-model ablation**: an OpenRouter free Qwen-VL **via its API** (runs on their servers, so nothing to download) on board A's PNG, n = 1–3 runs, scored with the same scorer, reported in the leaderboard with its sample size. Skip local Ollama on a laptop with limited RAM/disk: it adds gigabytes and nothing the API path doesn't give.

That answers the open-source-model question with **measured evidence** instead of opinion. Don't make the open model the default: its accuracy and availability are both unproven for this task.

## 4b. Why not an Azure-hosted model for the demo (checked 24 Nov 2026)
- No free, no-card hosted vision API from a major cloud vendor fit the constraints at the time: GitHub Models was reported retired in July 2026, Phi-4-multimodal is listed on OpenRouter as a **paid** model, and an Azure account needs a card to sign up **[verify]**.
- The model is a swappable component behind the adapter, and the production path is a hosted frontier model inside the organisation's own cloud tenant (§5).
- Open-weight vision models (for example Phi-4-reasoning-vision-15B) are natural candidates for the fine-tuning path in §5. They would be adopted only if they win on the held-out evaluation.
- In one line: the demo runs on the free model that reads PDFs natively; the architecture is model-agnostic.

## 5. Production path

Two credible paths, both inside the tenant:
1. **A hosted frontier VLM in the tenant** (Azure OpenAI) behind the same adapter, with no data leaving the boundary.
2. **Fine-tune an open-weight VLM on internal data.** An organisation's own EDA archive is a free source of perfect labels: render every historical schematic to PDF and export its netlist, which gives exact (image, netlist) pairs. That's how SGAnalog and OmniSch built their ground truth.
   - Fine-tuning moved results far more than prompting did in Knossos/Ariadne. The v3 report cites ~80% → ~92% Edge F1 for a fine-tuned 8B model **[verify in the paper before quoting]**.
   - Data stays private, cost per call falls, and the model learns the company's own symbol conventions.

Either way, the validator, citations and simulation gates stay. The model is never the authority.

## 6. Model hygiene
- Model IDs pinned in config. A nightly or manual smoke test catches retirements.
- Prompt versions in the cache key, so a prompt change never silently reuses old outputs.
- Every model output passes schema validation and deterministic checks before use (SECURITY.md §4.2).
- No secrets and no other users' data in any prompt.
