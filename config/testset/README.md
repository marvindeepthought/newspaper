# Test set labels

Kirushanth's blind labels for the scoring eval (TDD section 12). One JSON object per line: `id`, `title`, `source`, `topic`, `batch`, `url`, `label` (`out`, `in` or `must`).

Only headlines and links live here. Blurbs and article text are never committed (public repo); the eval fetches them at run time.

The held-out half moves to `pipeline/eval/heldout/` once all batches are in, and is guarded from then on.

| Batch | Date | Stories | out / in / must |
| --- | --- | --- | --- |
| b1-2026-12-08 | 8 Dec 2026 | 47 (about 4 per feed, last 36 hours) | 15 / 28 / 4 |
| b2-2026-12-09 | 9 Dec 2026 | 52 (about 5 per feed, last 36 hours; 6 repeats of batch 1 dropped) | 15 / 34 / 3 |
| b3-2026-12-10 | 10 Dec 2026 | 23 (2 per feed, last 36 hours; none repeat batches 1–2) | 7 / 16 / 0 |

Batch 1 re-check (8 Dec): 6 stories first labelled `in` were changed to `out` with Kirushanth's OK, because they broke locked rules: the film trailer (not tech), and transfer gossip, a tour preview, two features and a retirement quote (sports is results and major news only, kept by his card choice). This file, not the labelling desk, is the source of truth.

Batch 2 re-check (9 Dec): 5 sports stories first labelled `in` were changed to `out` by Kirushanth's card choice (rule wins): the Ashes explainer, the TMS podcast, the Cummins Sandpapergate quote, the Pochettino tactics feature and the Bellingham brand feature.

Batch 3 (10 Dec): no labels changed. One borderline sports label kept as Kirushanth gave it: the Cummins/New Zealand Test day report is `in`, read as a match result rather than a feature. Total 122 stories.
