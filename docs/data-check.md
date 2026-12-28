# Data check

Files downloaded 2026-12-27 from `static.nhtsa.gov`. Scope: Ford, Toyota, Chevrolet; model years 2021-2025.

## Result

All four sources are usable. TSB PDFs are reachable in bulk, so the full-text document corpus can go ahead.

## Bulk files

| File (under `/odi/ffdd/`) | ZIP | Rows | Columns | In-scope records |
|---|---|---|---|---|
| `cmpl/COMPLAINTS_RECEIVED_2020-2024.zip` | 76 MB | 418,890 | 51 | 11,484 complaints |
| `cmpl/COMPLAINTS_RECEIVED_2025-2026.zip` | 48 MB | 229,741 | 51 | 19,296 complaints |
| `rcl/FLAT_RCL_POST_2010.zip` | 15 MB | 250,320 | 29 | 567 campaigns |
| `inv/FLAT_INV.zip` | 4 MB | 154,521 | 11 | 31 investigations |
| `tsbs/TSBS_RECEIVED_2020-2024.zip` | 32 MB | 2,404,711 | 14 | 8,533 communications |
| `tsbs/TSBS_RECEIVED_2025-2026.zip` | 14 MB | 890,003 | 14 | 3,467 communications |

- Every row has the published number of columns, and no in-scope text had encoding errors.
- All six files carried a `Last-Modified` date of 2026-12-27, the day of download.
- `FLAT_RCL.zip` and `FLAT_TSBS.zip`, the names in the data.gov catalog, return 404.
- Split file names contain the end year, so the current names will probably change in January. The pipeline must discover names rather than hardcode them.

## Complaints: 30,780 distinct

| Make | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|---|
| Ford | 5,150 | 4,151 | 2,287 | 1,484 | 669 |
| Toyota | 2,120 | 1,512 | 1,590 | 1,539 | 1,217 |
| Chevrolet | 2,605 | 1,935 | 1,703 | 1,657 | 1,161 |

- The files hold 45,070 rows for these complaints, so counting rows would overstate them by 46%.
- No complaint appears in both files or on more than one in-scope vehicle.
- "Unknown or other" is among the four most common components in both files.
- Component names differ over time and between sources (`ENGINE` and `ENGINE AND ENGINE COOLING`), so a mapping is needed.

## Comparison with the complaints API

| Vehicle | File | API | Matching IDs |
|---|---|---|---|
| Ford Bronco Sport 2021 | 903 | 903 | 903 |
| Toyota Tundra 2022 | 438 | 438 | 438 |
| Toyota RAV4 2023 | 180 | 180 | 180 |
| Chevrolet Silverado 1500 2021 | 890 | 890 | 890 |
| Chevrolet Tahoe 2022 | 207 | 207 | 207 |
| Ford F-150 2021 | 1,074 | 0 (HTTP 400) | - |
| Ford F-150 2023 | 434 | 0 (HTTP 400) | - |

For 2023, the API also returned nothing for seven other F-series names tried. The cause is unknown. The recalls API does accept `f-150`. Bulk files must stay the primary source.

## TSB PDFs

Random sample of 60 communications: 10 per make from each file, seed 42.

| Suffix | Found |
|---|---|
| `-0001.pdf` | 47 |
| `-9999.pdf` (only after the first failed) | 12 |
| `-0002.pdf` (only after the first failed) | 1 |
| **Total** | **60 of 60** |

- Pattern: `static.nhtsa.gov/odi/tsbs/{year}/MC-{id}-{suffix}.pdf`. The year is normally the year added to the file. This pattern is observed, not documented.
- With 60 of 60 found, the true rate is likely above about 94% (95% confidence, approximate because the sample is stratified).
- Some communications may have further files; this was not checked for the `-9999` group.
- 19 PDFs were opened (all 13 that lacked `-0001`, plus 6 others): median 4 pages, mean 6.7, mean 0.5 MB, and every page had extractable text. No OCR was needed. This subset is not random.

## Effect on the plan

| Topic | Change |
|---|---|
| Corpus | PDF route confirmed. All 12,000 would be about 80,000 pages and 6.5 GB |
| Parsing | Direct text extraction for the bulk, OCR for scrambled pages (see below); Docling for structure on a subset |
| Balance | Chevrolet dominates the communications, so sample evenly by make, model and component |
| Investigations | Only 31 in scope: useful as evidence, too few for statistics |
| Backtest | 567 campaigns is workable, before removing those with no complaint trail |
| Embedding cost | About $0.10 for complaints and $0.50 for all PDFs, at $0.02 per million tokens |

## Update, 2026-12-28: first 500 PDFs

A balanced set of 500 communications was downloaded (about 167 per make). This corrects the "no OCR needed" finding above, which came from 19 files.

- 20 of the 520 communications tried had no PDF at the three known suffixes.
- 168 of 2,193 pages (8%), in 49 documents, needed OCR. Most are Ford bulletins whose fonts give scrambled text; the rest are nearly empty or image-only pages.
- 4 pages have no text after OCR.
- OCR was compared with known text on 24 ordinary pages (8 per make, seed 42, about 7,300 words): it found 98-99.7% of the words. Accuracy on the scrambled pages themselves was not measured.
