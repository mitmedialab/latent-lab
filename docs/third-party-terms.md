# Data sources & third-party terms

Latent Lab is MIT-licensed, but two of its features talk to third-party
services or read third-party content. The MIT license says nothing about
those services: whoever operates a deployment supplies the keys, and is the
one bound by each provider's terms. This page lists what is called, from
where, and the obligations worth knowing before you switch a feature on.

Nothing here is legal advice. Read the provider's current terms.

## Algorithmic Mirror enrichment

The Mirror ingest door (`POST /merge_social_media_files_to_sparse_csv`) takes a
person's own YouTube, TikTok and Netflix exports. Exports carry little more
than a title or a link, so `processing_server/algorithmic_mirror/` looks up
the missing titles, descriptions and thumbnails before the map is built.
Both keys below are optional — unset, the lookup is skipped with one warning
and rows keep their bare titles.

| Source | Called from | Credential | What the terms require |
|---|---|---|---|
| **TMDB API** (`api.themoviedb.org`, images from `image.tmdb.org`) | `netflix_pipeline.py` | `TMDB_API_TOKEN` | Attribution to TMDB and the notice below wherever TMDB data is shown; no caching beyond what TMDB allows; no implying endorsement. See TMDB's API Terms of Use. |
| **YouTube Data API v3** (`www.googleapis.com/youtube/v3`, thumbnails from `i.ytimg.com`) | `youtube_pipeline.py` | `YOUTUBE_API_KEY` | The YouTube API Services Terms of Service and Developer Policies apply to your API project, and they put obligations on you as the operator: publish a privacy policy that covers the YouTube data you handle, and keep API data no longer than the policies allow — the titles, descriptions and thumbnail URLs this pipeline fetches become part of the dataset and stay as long as it does, so meeting the retention limit (refreshing or deleting) is your job. YouTube's branding guidelines also apply. |
| **TikTok oEmbed** (`www.tiktok.com/oembed`, one request per unique video id; no browser, no page scraping) | `tiktok_pipeline.py` | none | There is no key and no data licence here: oEmbed is the public endpoint websites use to embed a video, and this is automated use of it. TikTok's Terms of Service restrict automated collection. Decide whether your use is acceptable before enabling this on a public deployment. |

A deployment that shows TMDB-sourced data must display:

> This product uses the TMDB API but is not endorsed or certified by TMDB.

TMDB's terms also require the **TMDB logo** beside that sentence wherever TMDB
data is shown. The sentence is `tmdbNotice` in
`client/src/lib/brand/mirror/about.ts`; `TmdbAttribution`
(`client/src/components/brand/mirror/TmdbAttribution.tsx`) renders it in the
About sheet, the guide and under every Netflix row in the selection panel. The
logo itself is TMDB's and is **not in this repository**: download the official
SVG from TMDB's logos & attribution page, place it unmodified at
`client/public/brand/mirror/tmdb.svg` and build; `next.config.js` finds the file
and the component draws it beside the sentence (sized to the text, so it stays
less prominent than the product's own mark, as TMDB's logo guidelines ask).
Without the file the sentence is shown alone and a Mirror build logs a warning,
so a deployment that shows TMDB-sourced data to the public should add the file
first.

Latent Lab and Algorithmic Mirror are not affiliated with, endorsed by, or
sponsored by YouTube, TikTok or Netflix. All trademarks are the property of
their respective owners. Netflix is not called at all: Netflix titles are
looked up on TMDB.

## Generate collectors

Generate (ADR-073) collects a dataset from sources the planning agent
proposes and a human approves. The collectors live in
`shared/generate/collectors.py`.

| Collector | Source | Credential | What to know |
|---|---|---|---|
| `web_search` | **Tavily**, **Exa** or **Brave Search** — chosen with `LATENTLAB_SEARCH_PROVIDER` | `LATENTLAB_SEARCH_API_KEY` (yours) | Commercial APIs, each under its own terms of service and pricing. Their terms govern what you may store and redistribute from results. |
| `web_fetch` | Any public URL in the approved plan | none | Fetches honour `robots.txt` (re-checked on every redirect hop) and an SSRF guard. Site terms of service are **not** enforced in code — the planning agent is instructed to route terms-restricted targets elsewhere, and the person approving the plan is the control. Content you collect stays under its publisher's copyright. |
| `open_data` | **Wikipedia**, **arXiv**, **Hacker News** (via the Algolia HN Search API) | none | Open sources, with conditions. Wikipedia text is CC BY-SA: a dataset built from it, and anything you republish from that dataset, must credit Wikipedia and stay under CC BY-SA. arXiv metadata is free to reuse; the papers themselves keep their own licences. Hacker News content belongs to its authors. |
| `data_provider` | Managed collection services (for example Apify) | per-provider, captured in chat | A stub in this release: it refuses every request. |

Provenance — which collectors ran and which URLs were read — is recorded on
the plan, on the dataset's `Source.config` and in its event feed, so a
dataset's origins can be audited after the fact.

## AI providers

Embeddings, chat and vision calls go to the provider you configure (OpenAI,
Azure OpenAI, Anthropic, Cohere, Google, Hugging Face, or a local Ollama).
The content of your datasets is sent to that provider under your account and
its terms. With Ollama, nothing leaves the machine; note that some local
model weights carry their own non-commercial or acceptable-use terms (see
"Licensing notes" in the repository `README.md` and the next section).

## Model weights and gated downloads

Weights are not covered by the licences of the packages that load them. Two
cases need an operator's attention:

- **`nomic-ai/nomic-embed-vision-v1.5`** is the OCR parser's default
  `VISION_EMBED_MODEL` (`ocr_parser_service/vision_embedder.py`), downloaded
  from Hugging Face on first use when `PARSER_VISION_EMBEDS=true`. Its weights
  are released under **CC-BY-NC-4.0**, a non-commercial licence. A commercial
  deployment must point `VISION_EMBED_MODEL` at a model with suitable terms or
  leave the parser's vision lane off (the "paired" lane in ADR-081).
- **Gated tokenizers.** To count tokens for an Ollama chat model, the servers
  try the matching Hugging Face tokenizer before falling back to tiktoken
  (`OLLAMA_TO_HF_TOKENIZER` in `processing_server/utils/tokenizer.py`; the same
  table in `shared/ai_client/providers/ollama_provider.py`). The `llama*`
  entries point at `meta-llama/*` repositories and the `gemma*` entries at
  `google/gemma-2b`, which are gated: the download succeeds only with a Hugging
  Face token (`HF_TOKEN`, read by `huggingface_hub`) belonging to an account
  that accepted the model's licence; otherwise the load fails with a warning
  and the tiktoken approximation is used. Accepting those licences binds you
  to Meta's and Google's terms, and the Llama / Gemma weights pulled through
  Ollama carry the same terms.
