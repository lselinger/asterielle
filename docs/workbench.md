# Your observatory, your way

> For the Alpha.3 candidate, start with the [Knowledge Base](index.md). This page includes earlier release context and may describe older controls.

Workbench lets you arrange instruments around your observing session. Layouts are saved automatically in the current browser, and observing state is shared with Observe and Pocket.

## Three ways to make it yours

**Image first.** Give the image room to breathe, with session information nearby.

![Large Rosette Nebula Picture Frame in an uncluttered Workbench](images/gallery-deep-space.webp)

*Deep Space with the completed Rosette Recorded Sky stack.*

**Technical observer.** Keep available equipment state, session information and Pulse metrics in view.

![Equipment and Remote Control sharing one Workbench](images/cohesion-workbench.webp)

*Recorded bench readings and a Rosette display sample in the Alpha.1.2 controls.*

**Planning first.** Arrange the available planning and observing tools around tonight's targets.

![Workbench combining a Picture Frame and the Tonight’s plan instrument](images/gallery-holodeck.webp)

*Tonight’s Plan beside the archived Rosette replay.*

These are examples of arrangements, not separate application editions or promised built-in presets.

## Arrange, resize and restore

1. Open **Workbench**. Click an instrument under **Instruments · Add / Restore**, or drag its rail button onto the canvas. Use **＋ Image viewer** to add an independent viewer.
2. Drag the title of an instrument to move it. For a Picture Frame, hover or focus the frame to reveal its move handle **✥**. Drag a resize grip at an edge or corner. You can also focus a move or resize handle and use the arrow keys. Instrument **Layout options** offer **Left**, **Right**, **Up**, **Down**, **Wider**, **Narrower**, **Taller** and **Shorter** when space permits.
3. Use the instrument's **Minimize** control to hide it temporarily. Select it again in the rail to restore it. **Maximize** and **Restore** on conventional panels toggle their suggested maximum size.
4. Changes save in this browser automatically. Return to the same Asterielle address in the same browser to recover the layout after a reload. **Reset layout** restores the defaults after confirmation. A narrow window rearranges the display while preserving desktop placement.

## Live Observatory and Simulator

Choose a saved observing site from the observatory status menu. Workbench and Equipment use that site for optional forecasts when site sharing is enabled. Use **Simulator** in the header to explore the interface without connecting a telescope. Active live sessions must be released before entering the Simulator. While Simulator is active, choose **Exit Simulator** in the header to return to your saved telescope and site.

## Equipment and manual control

Use **Equipment** to check hardware identity, connection, arm and mount state, available readings and storage. **Diagnostics** opens the detailed equipment tools. Existing layouts keep their Equipment panel, or use the former Telescope panel's position if Equipment was not visible.

Open **Remote Control** from the tool rail to connect, open or close the arm, steer, adjust focus and select a filter. Choose a camera and press **Start Preview**. **Camera settings** contains exposure adjustment and the telephoto snapshot control. **Save Frame** keeps a full-resolution original and makes the FITS download available.

**Close Arm** and **Stow & disconnect** end active preview acquisition automatically and report the progress of stowing.

## Live Camera

Add **Live Camera** when you want another view of the same image. Start preview in **Remote Control**. Live Camera follows that session and can open in a separate browser window. Adding or closing a viewer does not start or stop an acquisition.

Both viewfinders support rotation in either direction, **Fit**, **Fill**, zoom and fullscreen. Use **1:1** for the native raster, with Bayer samples displayed in monochrome, and drag when the image exceeds the viewing area. These controls affect only the display. Original pixels, FITS orientation and physical joystick directions are preserved.

## Themes and Night Vision

Use the theme selector in the header. Open **Appearance** to change **Background treatment** or **Panel opacity**. Choose **Illustrated · cinematic artwork** for the original scene or **Minimal · CSS / SVG** for the simpler treatment. Workbench remembers your choice for each theme. For a single instrument, use **Panel opacity** in its layout menu. Choose **Red Night Vision** for dimmer red surroundings and presentation. In a Picture Frame you can optionally use **Show full colour for 1 minute**, then return to the low-light presentation. The display choice leaves the saved scientific and presentation files unchanged.

![Red Night Vision theme and a red-tinted Rosette replay in a Picture Frame](images/gallery-red-night-vision.webp)

*The same sky shown in Red Night Vision.*

Use **Navigate → Sessions & Images** to browse saved sessions and choose available exports. Use **Open in Picture Frame** to view a chosen product independently. **Navigate → Pocket Observatory**, or the `/pocket` route, opens the phone-oriented view. Pocket follows the same observing session and offers its available controls through [private network access](lan-access.md).

[Asterielle in Pictures](gallery.md) · [Back to Asterielle](../README.md)

## Tonight’s Plan

Open **Tonight’s Plan** from the Workbench instrument drawer to follow your saved observing plan. The current session shows its target, state, accepted frames and accepted integration when those readbacks are available. The Now line marks the current time. Hover over the line or active marker to read its plotted time.

The illuminated marker follows verified activity. Scheduled windows remain visible as plans, and an ended window does not establish that its integration goal was met. Use **Mission Control** to edit visits. In Holodeck, a session started from a visit can contribute verified simulated integration to that visit. Live and independent observations show their session totals.

When a target has multiple eligible photographs, move over its picture or focus its controls to browse. Use the arrows or swipe horizontally on a touch screen. The displayed credit follows the image. Browsing leaves the saved picture preference unchanged.

[See Tonight’s Plan in the gallery](gallery.md#cohesion) · [Plan acquisition visits](nightfall.md#one-composition-multiple-visits)
