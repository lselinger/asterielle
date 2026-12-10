# Asterielle v0.1.0-alpha.1.2.1

## What’s new

Holodeck is a virtual observatory you can explore without a telescope. Pick a virtual model and a prairie, coastal or desert site. Open the arm, switch on Wide Angle preview and steer around the horizon. When you’re ready for a night session, **First Virtual Night** walks you through a complete Iris observation. [Illustrated Holodeck guide](holodeck.md)

- Terrestrial Remote Control puts the viewfinder beside the joystick and Stop Motion. Rotate or scale the displayed image, and turn on **Orientation** to see the virtual pointing and modelled horizon.
- Observe shows deployment, slew, centring, focus and capture as they happen. Simulated integration and elapsed capture time have separate labels.
- Sessions & Images and presentation exports distinguish simulated results, genuine archived observations and telescope acquisitions. Synthetic FITS record their simulated origin and time provenance. Recorded Sky continues to replay genuine archived exposures.
- Pocket keeps Observatory Mode accessible and shows the completed integration and frame counts. Choose **Exit Simulator** from Observatory Mode to restore the saved live context.
- Before simulated pointing or autofocus, Holodeck verifies the requested filter. A mismatch stops the workflow before capture.

See the virtual landscapes and the completed synthetic Iris observation in Pocket. [Holodeck gallery](gallery.md#holodeck-virtual-observatory)

## Limits

Holodeck uses synthetic optics, imagery and equipment responses. Virtual product storage is separate from the live library. Supported virtual profiles are for rehearsal. Real equipment qualification continues to cover the Seestar S30 Pro in Alt/Az, with the scope described in the [Alpha.1.2 notes](alpha-1.2.md). The physical filter remains manually controlled. This update leaves Alpha.1.2’s live capture and recovery policy in place. Outdoor optical pointing, stellar focus and astronomical tracking still require current physical acceptance.

The preview and integration shown in the [gallery](gallery.md#holodeck-virtual-observatory) come from Simulator. Historical Rosette and Cat’s Eye pictures in the same gallery come from genuine archived observations.

## Update an existing installation

Stop the running application and extract the new archive into a new folder. Open its **launch**. Your local settings and observation library remain in their existing locations. Keep the previous folder available for rollback. [Quick Start](quick-start.md)
