# Observatory administration

[Knowledge Base](../index.md) · Alpha.3 candidate guide

## What and why

Settings brings site, storage, network, trust and appearance choices together with explicit review and save actions.

## How

1. In Workbench choose **Navigate → Settings** and choose the relevant category. Changes can remain unsaved while you move between categories.
2. For identity or site settings, review the entered values and explicitly save. Under **Capture & storage**, choose **Storage policy** and, for **Both · telescope and local**, enter an existing **Local capture directory**. Choose **Save storage**, then **Check capacity** and read the capacity status. **Telescope Only** retains native captures on the telescope. **Both · telescope and local** also keeps a verified local copy.
3. Under **Network access**, configure the listener and address, then choose **Review network changes → Save for next restart**. A saved setting may differ from the running listener until the explicit restart completes.
4. Use **Security & trust** for supported certificate and trusted-browser actions. Verify certificate fingerprints through a trusted channel and resolve browser warnings before proceeding.
5. Export or back up plans and configuration before changing installations. A changed browser origin may have a separate local plan store. Follow [Back up and restore the planner workspace](../open-skies.md#back-up-and-restore-the-planner-workspace) for the steps.

![Alpha.3 Settings groups common categories and asks for review before saving.](../images/knowledge-base/settings.png)

*Alpha.3 Settings groups common categories and asks for review before saving.*

## What this makes possible

A deliberate review makes it easier to distinguish what is running now from what will take effect on restart. See [Private network access](../lan-access.md) for certificate and trust procedures.
