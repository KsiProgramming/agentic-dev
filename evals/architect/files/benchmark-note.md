# Implementation note: item update benchmark

Nobody knows how slow `update_quality` gets on a large inventory. Before anyone
optimises it, measure it.

## What to measure

Time `update_quality` on inventories of 100, 1,000 and 10,000 items, ten runs
each, and keep the median.

## What to produce

A short Markdown report, `docs/benchmark.md`, with one table of medians per
size and a sentence on whether the growth looks linear. Do not change the
production code.

## Review

A person reads the report before it is committed to the repository.
