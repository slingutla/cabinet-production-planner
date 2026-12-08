# Handoff comparison

20 hand-labelled cases, 6 of them held out of prompt tuning (C6, C8, C12, C15, C17, C20).

| Measure | Rules |
|---|---|
| Blocked order wrongly cleared | 0 of 20 |
| Decision left open when evidence missing | 5 of 5 |
| Correct next owner | 20 of 20 |
| Cites the record that supports it | 20 of 20 |
| Clean order worded as a promise | 0 of 20 |
| All checks pass | 20 of 20 |

## Per case

### C1 SO-100: Clean order
- **Rules**: NO_BLOCKER_UNDER_RULES · owner None · PASS
  - No blocker found on the records checked. This is not a guarantee the order ships.

### C2 SO-101: Hinge short 40 units
- **Rules**: DO_NOT_PROMISE · owner Materials planning · PASS
  - 40 units short against this order's allocation by 2026-12-07.

### C3 SO-102: Paint finishes after pack cutoff
- **Rules**: DO_NOT_PROMISE · owner Production scheduling · PASS
  - Scheduled completion 2026-12-12 is after the 2026-12-10 ship/pack deadline.

### C4 SO-103: Active finish hold
- **Rules**: DO_NOT_PROMISE · owner Quality · PASS
  - Active hold blocks shipment.

### C5 SO-104: Quality feed missing
- **Rules**: DECISION_OPEN · owner Production planning · PASS
  - No quality feed supplied; missing is not the same as no holds.

### C6 SO-101: Short AND quality feed missing (held out)
- **Rules**: DO_NOT_PROMISE · owner Materials planning · PASS
  - 40 units short against this order's allocation by 2026-12-07.

### C7 SO-104: Quality record arrives: no holds
- **Rules**: NO_BLOCKER_UNDER_RULES · owner None · PASS
  - No blocker found on the records checked. This is not a guarantee the order ships.

### C8 SO-104: Quality record arrives: active hold (held out)
- **Rules**: DO_NOT_PROMISE · owner Quality · PASS
  - Active hold blocks shipment.

### C9 SO-100: Past the ship promise and still open
- **Rules**: DO_NOT_PROMISE · owner Customer service · PASS
  - Open order is past the 2026-12-11 ship promise.

### C10 SO-100: Operation overdue on the floor
- **Rules**: DO_NOT_PROMISE · owner Production supervision · PASS
  - Operation was scheduled to finish 2026-12-08 and is still open.

### C11 SO-100: Truck booked after the promise date
- **Rules**: DO_NOT_PROMISE · owner Shipping · PASS
  - Planned shipment 2026-12-12 is after promise 2026-12-11.

### C12 SO-100: Paint done on promise day but after pack cutoff (held out)
- **Rules**: DO_NOT_PROMISE · owner Production scheduling · PASS
  - Scheduled completion 2026-12-11 is after the 2026-12-10 ship/pack deadline.

### C13 SO-100: Hinge allocation dated after the need date
- **Rules**: DECISION_OPEN · owner Production planning · PASS
  - Invalid component requirement or dated allocation record.

### C14 SO-103: Finish hold released
- **Rules**: NO_BLOCKER_UNDER_RULES · owner None · PASS
  - No blocker found on the records checked. This is not a guarantee the order ships.

### C15 SO-101: Short AND an active hold: Quality must act first (held out)
- **Rules**: DO_NOT_PROMISE · owner Quality · PASS
  - Active hold blocks shipment.

### C16 SO-104: Quality record arrives with an unknown status
- **Rules**: DECISION_OPEN · owner Production planning · PASS
  - Invalid hold record or disposition.

### C17 SO-102: Routing feed missing (held out)
- **Rules**: DECISION_OPEN · owner Production planning · PASS
  - No scheduled operations were supplied.

### C18 SO-100: Shipment plan missing
- **Rules**: DECISION_OPEN · owner Production planning · PASS
  - Missing or inconsistent shipment and pack cutoff dates.

### C19 SO-102: Late paint AND quality feed missing
- **Rules**: DO_NOT_PROMISE · owner Production scheduling · PASS
  - Scheduled completion 2026-12-12 is after the 2026-12-10 ship/pack deadline.

### C20 SO-100: Second component short by one (held out)
- **Rules**: DO_NOT_PROMISE · owner Materials planning · PASS
  - 1 units short against this order's allocation by 2026-12-07.
