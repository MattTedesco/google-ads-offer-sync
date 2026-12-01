# Google Ads Offer Sync — Offline Portfolio Edition

An offer changes once. The same data then builds responsive search ad copy and the JSON used by model landing pages.

This Python project extracts the planning logic from my dealership offer automation: model-to-ad-group mapping, fixed and dynamic copy templates, offer formatting, multiple model years, and page data generation. Every example uses a fictional dealer, fictional vehicles, and fictional prices.

The production workflow reads offer workbooks, updates Google Ads, and uploads landing-page JSON. This edition produces local review files. It contains no live API adapters, account IDs, credentials, client data, scraper, or storage configuration.

## Run the example

Python 3.10 or newer; no third-party packages or accounts required.

```bash
python3 offer_sync.py --dry-run --as-of 2027-01-01 --output-dir preview
python3 -m unittest discover -s tests -v
```

The sample creates a review plan for **four ads across three models**, plus landing-page data for the newest year of each model:

| Model | Ad plan | Landing-page data |
| --- | --- | --- |
| Summit | 2027 lease/finance and 2026 zero-APR variants | 2027 offer |
| Metro | 2027 lease variant | 2027 offer |
| Voyager | 2027 customer-bonus variant | 2027 offer |

`preview/ad_plan.json` contains generated headlines, descriptions, landing URLs, proposed labels, warnings, and a `replacement_candidate` marker for the first valid ad in each model's group. `preview/landing_pages.json` contains the corresponding formatted offers and sample disclaimer text. The marker describes a review decision; it does not pause or replace any ads.

Without `--output-dir`, the entire plan is printed to standard output and no files are written. `--dry-run` is accepted for clarity; every run is offline. There is no apply or upload mode. The pinned `--as-of` date makes the example reproducible; omit it to evaluate offer expiration against today's date.

## How the workflow works

1. Read offers, dealer settings, and templates from explicit JSON files.
2. Validate numbers, terms, dates, duplicate model-year rows, and landing URLs.
3. Remove expired lease, finance, and bonus terms before generating either output.
4. Map configured ad groups to models. Keep the newest model year and any older year with an active offer.
5. Fill fixed templates first, then dynamic templates. Drop copy with missing variables, duplicates, or text longer than the configured asset limits.
6. Include only ad variants with at least three headlines and two descriptions in the review plan.
7. Build one page-data entry per model using its newest model year.

Fixed and dynamic copy remains in input order so reviews are deterministic. The original workflow shuffles dynamic templates once per run. The original formatting and template-substitution approach is retained, with explicit decimal APR inputs and validation added for this standalone version.

Starting MSRP stays separate from a lease trim's MSRP. Zero APR remains a valid value. Older-year ads are considered individually, and only the first valid variant is marked as a replacement candidate. An expired offer drops out of the copy and page data; the newest year may still have a generic model ad if enough valid non-offer assets remain.

## Inputs

- [examples/offers.json](examples/offers.json): one record per model and year. CPO records are skipped. Monetary values are numbers; `APR` is a decimal fraction (`0.029` = 2.9%). Expiry fields use `YYYY-MM-DD`. `Lease_Down` means **total due at signing** in this example; normalize upstream data to this definition before adapting the pattern.
- [examples/dealer.json](examples/dealer.json): make and dealer display fields, the ad-group mapping, and model URLs. Sample URLs use the reserved `.example` domain. HTTPS URLs are validated as strings and are never fetched.
- [examples/templates.json](examples/templates.json): fixed and dynamic headline and description arrays. Placeholders use names such as `{Year}`, `{Model}`, `{Lease_Payment}`, `{APR}`, and `{MSRP}`.

To try your own local fixtures:

```bash
python3 offer_sync.py \
  --offers path/to/offers.json \
  --dealer path/to/dealer.json \
  --templates path/to/templates.json \
  --output-dir preview
```

Keep real client files outside the repository. The ignore rules exclude common credentials, local workbooks, logs, and generated previews, but they do not anonymize arbitrary input files.

## Scope and validation

This is a runnable portfolio extraction of a production code pattern, not the complete production integration. It does not scrape offers, authenticate, query ad groups, create or pause ads, manage labels, upload JSON, or deploy pages. A downstream publisher would need its own reviewed integration, credentials, idempotency strategy, and current API validation.

The configured asset counts and character lengths are local planning checks. They do not establish ad approval, offer eligibility, legal completeness, or suitability of generated copy. Fictional disclaimer text is present to show the data flow and must not be used for a real advertisement.

The test suite checks multi-year behavior, zero APR, expired terms, invalid input, template filtering, deterministic output, safe import, default runs without filesystem writes, and explicit local previews with network creation blocked.

## License

[MIT](LICENSE) — Copyright 2026 Matt Tedesco.
