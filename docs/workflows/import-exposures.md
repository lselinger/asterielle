# Importing historical exposures

[Knowledge Base](../index.md) · Alpha.3 candidate guide

## What and why

Review existing FITS exposure evidence for a physical photographic project while leaving originals in their archive.

## How

1. Start with a physical project and an operator-configured archive. In Workbench choose **Navigate → Projects**, select the project name and choose **Import historical exposures**. Choose the pinned field or panel and filter objective, then a registered archive. If none is available, an operator must configure one first. See [archive prerequisites](../picture-perfect.md#review-historical-exposures). Keep the archive ID stable and retain the original session, frame journal and checksums where available. Storage policy alone does not register an archive.
2. Use **Select whole archive**, **Select all on this page** or individual selections. Use **Select none** to clear the selection. Choose **Inspect selected FITS** and allow inspection to finish.
3. Review proposed attribution, duplicates, exclusions and uncertainties. Open the technical evidence disclosure when you need its details. Unknown actual duration remains unknown. Duplicate samples add no second exposure. Disputed attribution or incompatible evidence needs review against the objective, original files and receipts. Conflicting receipts may suspend previously eligible exposure totals and coverage when the review is confirmed. Check the evidence before confirming.
4. Choose **Save reviewed evidence** only after review. The **Archive review saved** screen reports the number of new sample identities and goal credit added. Choose **Back to project** to return. Reopen an interrupted review if necessary. Keep archive identity and supporting session records available.

![Choose an objective, registered archive and selection. The files in this example are synthetic test data.](../images/knowledge-base/history-select.png)

*Choose an objective, registered archive and selection. The files in this example are synthetic test data.*

![Review the requested duration, unknown actual duration and attribution before saving. This is a synthetic test case.](../images/knowledge-base/history-review.png)

*Review the requested duration, unknown actual duration and attribution before saving. This is a synthetic test case.*

## What this makes possible

Compatible re-exports can supply useful registration evidence without counting the same sensor samples twice. Requested duration and unknown actual duration remain distinct; historical physical imports add zero integration goal credit in this candidate, even if acquisition records mark frames accepted. A stack used as a framing reference is not itself verified exposure credit.
