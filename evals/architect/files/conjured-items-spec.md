# Conjured items

## Context

The Gilded Rose inventory has no rule for conjured items, so they age like any
other item. The shop wants them to lose quality twice as fast.

## Requirements

### Quality rules

- A conjured item loses 2 quality per day before its sell-by date has passed
  and 4 per day after it.
- Quality is never negative and never above 50.

### Existing behaviour

- Every other item keeps its current rules. No existing test may change.

## Acceptance criteria

- Given a conjured item with quality 10 and 5 days left, after one day its
  quality is 8.
- Given a conjured item past its sell-by date with quality 10, after one day its
  quality is 6.
- All existing tests still pass.

## Delivery

- The change is made on a branch and a pull request is opened for review.
- Nothing is merged without a person approving it.
