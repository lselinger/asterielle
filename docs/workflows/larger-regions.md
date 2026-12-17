# Photographing larger regions

[Knowledge Base](../index.md) · Alpha.3 candidate guide

## What and why

A mosaic divides an intended region into individual camera panels that can be reviewed and planned.

## How

1. Start with a saved composition. From Workbench choose **Navigate → Picture Perfect**. Under **Saved compositions**, select the name you want. This library lists the latest revision of each composition. The chart opens and the heading identifies that revision. The **Saved compositions** selector in an open chart lists compositions for the current target. To reopen an older project revision, choose **Workbench → Navigate → Projects**, select the project and choose **Open framing**. The heading identifies the project and its pinned **Saved · R** revision. To create a field first, follow [Picture Perfect](../user-guide/picture-perfect.md).
2. In the **Composition** panel choose **Mosaic** under **Composition mode**. Drag the region and its handles or enter **Width (°)**, **Height (°)**, **Desired angle** and **Overlap (%)**. The sky scale and physical camera footprint are separate from the region dimensions.
3. Inspect the numbered panels and predicted overlap on the chart. Choose **Save new revision** and wait for the saved revision indicator. Choose **Plan this mosaic** to open **Add mosaic panels**. Select an **Observing plan** and set **Integration per panel (minutes)** first. All panels start selected. Changing the common goal later overwrites individual panel minutes. Open **Panel and capture settings**, then select the individual panels you want.
4. Set each selected panel’s integration goal. **Filter for selected visits** and **Exposure for selected visits** apply to all selected visits. Choose **Add selected panels** to send visits to Mission Control, then refine individual visit settings in the Planning Desk. Adding a panel again creates another visit.
5. The Planning Desk opens with the selected panels listed as unscheduled visits. For manual allocation, expand the panel’s acquisition visits, choose **Allocate**, then in the acquisition window editor enter **Start · elapsed min from availability** and **Block wall time (min)**. Choose **Apply block edit**, resolve any feedback, and choose **Close**. Alternatively, choose **SMART Optimize** and review the proposal. **Apply Optimization** appears when an applicable proposal is available. Choose it if suitable. Choose **Save schedule** and look for the saved confirmation. In Holodeck, select an individual visit and choose **Observe visit in Holodeck** to review it before starting. Physical panel acquisition and transitions remain subject to qualification.

![The saved composition list in Picture Perfect.](../images/knowledge-base/saved-compositions.png)

*Choose the composition name to open its latest revision before selecting Mosaic.*

![A two-panel example in the accepted framing workspace. The outlined footprints are predicted geometry.](../images/knowledge-base/mosaic.png)

*A two-panel example in the accepted framing workspace. The outlined footprints are predicted geometry.*

## What this makes possible

A single composition can span neighbouring targets while retaining an identifiable centre for each panel. Coverage is an ideal prediction until actual optics and orientation are qualified. Project creation is optional; autonomous physical panel transitions are not qualified.
