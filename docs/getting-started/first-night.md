# Your first night with Asterielle

[Knowledge Base](../index.md) · Alpha.3 candidate guide

## What and why

Make a first simulated observation and learn where the results go. Holodeck is a safe way to learn the controls before working outdoors.

## How

1. Extract the appropriate portable archive and run `./launch` from its folder. For installation details and checksum verification, see [Start Asterielle in Quick Start](../quick-start.md#start-asterielle). Open the address printed by the launcher.
2. In Workbench choose **Navigate → Settings → Observatory identity**. Enter an observatory name and choose **Continue to observing site**. Enter the site name, latitude and longitude in signed decimal degrees, with west and south negative. Enter and confirm the IANA time zone, such as America/Regina. Choose **Review site and default → Save local settings**. The first save records the name and site together.
3. In Settings choose **Capture & storage**, choose your storage preferences and select **Save storage → Check capacity** if you change them. Open **Appearance** to choose a theme.
4. Choose **Observe**, open the status strip, choose **Observatory Mode → Enter Holodeck**, then **Virtual sky and equipment**. Choose Saskatchewan prairie, UTC 2026-12-17 03:30 and Clear sky, then **Apply virtual conditions**. Open the status strip if needed, choose **Connect Simulator** and wait for **Simulator connected**. The Holodeck theme alone does not change operating mode.
5. Choose **Explore Sky**, search for M31, select the Andromeda Galaxy card and choose **Observe now**. In **Capture preferences**, enable **Keep accepted subframes** if you want individual files. Choose a 10-second subexposure, a one-minute integration goal and **Image Now**.
6. Follow simulated progress in Observe or Workbench. While imaging, **Stop Imaging** ends the session. For a finite goal, wait for completion and choose **Stow Simulator** when offered. Choose **Open Saved Images**, select the session in the image library, then open **Original exposures**. These session FITS files are separate from the Saved captures counter. After finishing or stopping and stowing, return to **Observe** and choose **Disconnect**. Open the status strip and select **Observatory Mode → Switch to Real observatory** when you are ready to leave Holodeck.

![The actual Holodeck session reports simulated integration after an explicit start.](../images/knowledge-base/observe-completed.png)

*The actual Holodeck session reports simulated integration after an explicit start.*

## What this makes possible

A simulated session shows how accepted frames become an image and how to find the files afterwards. It does not establish physical pointing or real-sky performance.
