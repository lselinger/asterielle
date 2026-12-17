# Understanding photographic coverage

[Knowledge Base](../index.md) · Alpha.3 candidate guide

## What and why

Coverage compares a saved intention with available registered evidence. It helps locate regions needing attention.

## How

1. Start with a physical project and a registered reference or reviewed archive evidence. In Workbench choose **Navigate → Projects**, select the project name and choose **Photographic coverage**. Choose **Assess registered reference** when an accessible reference has not yet been assessed. **Assess archived exposures** is available for applicable exposure identities and current objectives. Previously saved assessments remain viewable against their pinned revisions.
2. Review the **Evidence**, **Acquired area** and **Common area** rows. Select an available evidence source and comparison, then choose **Show coverage**. Use **Coverage** in Picture Perfect to show or hide the layer and choose the available assessment and view.
3. Compare acquired area, the union of assessed exposure footprints, with common overlap, their intersection. Planned panel coverage is a prediction. Review each filter, panel and mosaic seam separately. Disjoint panels can have little common overlap while covering useful total area.
4. If you change the draft geometry, read the warning that the saved assessment no longer applies. Choose **Open assessed revision**, then decide whether to keep the draft or discard it and return.

![A synthetic example separates registered reference coverage from unassessed exposure evidence.](../images/knowledge-base/coverage-summary.png)

*A synthetic example separates registered reference coverage from unassessed exposure evidence.*

![The Coverage toggle, evidence selector and legend in Picture Perfect. The image and exposure are synthetic test data.](../images/knowledge-base/coverage-canvas.png)

*The Coverage toggle, evidence selector and legend in Picture Perfect after the separate archived-exposure assessment. The image and exposure are synthetic test data.*

## What this makes possible

A registered reference may show where a previous image reaches, while exposure evidence can describe a different area. Coverage is geometric evidence, not proof of accepted integration or a complete photographic dataset. Missing WCS or disputed evidence can leave coverage unassessed, which does not mean zero coverage. An assessment can also report bounds containing uncertain boundary cells. Those bounds describe sampling and image support under the registration, not an absolute WCS error or integration depth. A disputed exposure does not erase an unaffected registered reference assessment.
