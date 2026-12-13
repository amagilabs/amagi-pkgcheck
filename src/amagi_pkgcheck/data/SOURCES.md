# Where the bundled data comes from

The typosquat check compares a package name with the most popular packages on each registry. Both
lists are plain names, one per line, most popular first. Nothing is downloaded at run time.

## pypi_top.txt (15,000 names)

The top 15,000 projects by downloads over the previous 30 days, from Hugo van Kemenade's
"Top PyPI Packages" dataset (https://github.com/hugovk/top-pypi-packages), snapshot dated
2026-10-01. Only the names are kept; download counts were dropped. The dataset is published under
CC BY 4.0. Credit: Hugo van Kemenade, "Top PyPI Packages".

## npm_top.txt (17,338 names)

The package names from `npm-high-impact` 1.13.0 (https://github.com/wooorm/npm-high-impact), which
lists npm packages with high download counts or many dependents. npm-high-impact is MIT licensed,
copyright (c) Titus Wormer. The order is the order in that list, which is not a strict download rank.

## How the lists are used

- A name that is on the list is treated as popular and is never looked up or flagged.
- A name that is NOT on the list is compared with the first 5,000 entries of the list (the
  "targets"). One edit away (substitution, insertion, deletion or swapping two neighbours), or the
  same after folding look-alike characters and separators (`rn`/`m`, `vv`/`w`, `0`/`o`, `1`/`i`/`l`, and dropped `-`, `_`, `.`), is a
  typosquat finding. Names shorter than 4 characters are never compared.

## Limits

- The lists are a snapshot. A package that became popular after the snapshot is missing, and a very
  new typosquat of it will not be caught by the offline check.
- A real package outside the 15,000 / 17,338 names that happens to sit one edit from a target is
  flagged. Measured on the list itself: of the 10,000 PyPI names ranked 5,001-15,000, 351 (3.5%)
  would be flagged if they were not on the list; of the 12,338 npm names after the first 5,000, 177
  (1.4%) would be. Those are real, legitimate packages, so expect occasional false positives on
  niche names. Allowlist them.

## Refreshing

Replace the files with newer snapshots in the same format.
