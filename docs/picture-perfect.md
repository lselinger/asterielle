# Picture Perfect

> For the Alpha.3 candidate, start with the [Knowledge Base](index.md). This page includes earlier release context and may describe older controls.

In **Explore Sky**, select a target and choose **Frame this field**. The gold marker shows the catalogue centre. The outline shows the estimated S30 Pro telephoto field and the crosshair gives the intended acquisition centre. The chart uses offline HYG catalogue positions. A dotted object ellipse appears only when the catalogue supplies a supported size and angle. Reference photographs remain in Explore Sky.

Drag the field to compose. Drag its top handle or enter the **Desired angle** to rotate the intended field on the sky. **Pan sky** moves the chart. Scroll over the sky to zoom around the cursor, or use the zoom buttons or pinch. The footprint retains its optical dimensions. **Find field** brings your current framing back into view. **Reset to catalogue centre** moves the intended centre to the reference position while retaining the desired angle. With chart focus, use arrow keys for fine movement and Shift with the arrows for larger steps. The exact centre editor accepts decimal J2000 right ascension in hours and signed declination in degrees.

Name and **Save composition**. Choose it again from **Saved compositions** when you reopen framing from the same target. **Save new revision** records a new field identity. Existing visits retain their pinned revision and coordinates. **Save as copy** creates a separate composition. Older revisions remain available through existing plan visits. For an existing personal centre, open **Frame this field** from that personal target to start at its saved centre.

**Add to Mission Control** adds an unscheduled visit to the chosen plan. An existing visit for the same saved revision opens in Mission Control, where you can add another visit. SMART and visibility calculations use the field's saved centre. The sensor profile is a geometric estimate based on a prior scale measurement. Desired position angle is a photographic intention. Actual equipment angle and full-field coverage require a verified setup and exposure solution. Real Alt/Az tracking may rotate the image relative to your desired framing.

Compositions belong to this observatory profile. Back up its private `picture-perfect` directory with the browser plan workspace while the observatory service is stopped. A plan JSON references the saved fields by ID and is suitable for restoring them against that same profile. Transfer of composition definitions between observatories is a future increment. Keep a pre-framing browser backup for rollback to a version that predates saved fields.

Open **Picture Perfect** from the observatory menu to recall a saved composition. **Return to Explore Sky** takes you back to the atlas in the same tab.

## Sky Canvas

Choose **DSS2 Colour** for optical context or **AllWISE** for false-colour infrared context. Enabling a survey allows the observatory to request sky tiles from CDS as you pan or zoom. The catalogue chart remains available offline. To browse previously cached imagery without contacting CDS, turn off **Download imagery as I browse** in **Sky settings**. Set the observatory's cache budget there, or clear cached tiles. The default is 256 MiB of compressed imagery. Clearing this cache does not change compositions or observing plans.

Turn **Objects**, **Labels** and **Stars** on or off independently. Select a neighbouring label to inspect its catalogue identity without moving the field. **Objects in field** lists the oriented catalogue ellipses that fit wholly or partly and the centres of objects whose extent cannot be established. Deep nebulosity may extend beyond catalogue dimensions. Optical and infrared imagery show different structures and neither predicts a Seestar exposure.

DSS optical imagery is optional and subject to the STScI notices for use under CC BY-NC-SA 4.0. Digitized plates are credited to STScI/NASA, Palomar and the UK Schmidt Telescope. The colour HiPS is by CDS. AllWISE uses W4, W2 and W1 for the display's red, green and blue channels. It credits IPAC/NASA and the WISE and NEOWISE teams. The CDS HiPS databases are ODbL 1.0. The canvas applies a viewing stretch and a reprojection. Survey files are acquired separately and are excluded from the application archives.

- [DSS2 Colour HiPS and full acknowledgements](https://alasky.cds.unistra.fr/DSS/DSSColor/properties)
- [STScI DSS data use and plate copyright notices](https://archive.stsci.edu/publishing/data-use)
- [AllWISE HiPS and full acknowledgements](https://alasky.cds.unistra.fr/AllWISE/RGB-W4-W2-W1/properties)
- [IRSA public data terms](https://irsa.ipac.caltech.edu/data_use_terms.html)

## Personal FITS backgrounds

Choose **Personal FITS…** beside the canvas. Upload a FITS exposure, or link an existing original from a configured **Recorded Sky** archive. Choose a saved image and select **Use image**. **Find photo** centres and zooms the sky view on the image without moving the composition. **Balanced**, **Faint detail** and **Linear** change the display stretch. Transparent areas show the catalogue chart outside measured coverage and through missing pixels. Switch back to a survey or the catalogue chart at any time. Changing the background leaves the saved photographic centre, angle, camera field and mosaic panels intact.

A FITS image needs a valid, fixed celestial WCS, including its orientation and pixel scale. For a compatible full-size S30 Pro exposure or stack that lacks WCS, enable **Try the local S30 Pro solver if WCS is missing**. A verified local solution is saved separately from the original. Frames that cannot be registered stay out of the background library. Embedded FITS WCS comes from the source file. The local solver reports matched stars and a held-out residual when it verifies its own fit. The preview describes the selected exposure's measured sky coverage. Achieving the same orientation or coverage on another night depends on the actual optical configuration and mount.

**Match photo framing** centres the draft on the WCS midpoint of the source raster and aligns the longer axes of the photo and intended field or mosaic. It measures the photo's angular extent along the WCS rows and columns and accounts for mirrored raster parity. If the corresponding axes already agree or either rectangle is square, the field top follows raster up toward decreasing array rows. The photo counts as square when its spans differ by at most one source pixel. To continue an earlier framing, match the photo, review the footprint, then save the composition before adding it to Mission Control. The action supports **Undo** and uses the normal save and revision workflow. It preserves the camera footprint, plus the region size and overlap of a mosaic. Source scale describes that photograph. Cropping or stacking does not change the selected camera's field of view.

Use **View** to choose **Celestial north**, **Match photograph**, or **Match composition**. The chart, layers, and manipulation controls use the same orientation and angular scale. Match photograph uses the last registered photo selected in the workspace, including its handedness, so you can compare against a different background. Match composition aligns to the requested top edge. The **Layers** panel shows the measured raster angle, scale and handedness. These viewing choices leave the composition unchanged. The requested angle cannot establish a future physical camera roll.

The library accepts uncompressed FITS up to 128 MiB, with bounded image dimensions and exactly one supported science image. It supports monochrome data, FITS with explicitly declared RGB axes, compatible full-size S30 Pro stacks and registered three-plane Siril FITS. Siril's native three-plane RGB files use red, green and blue plane order even when its optional Aladin colour tag is absent. For supported raw FITS with a verified stored-array Bayer phase, only the display preview is demosaiced. A file with ambiguous channel order or Bayer phase uses a monochrome preview. RGB previews use one black point and a linked stretch for all three channels. Embedded RGB profiles are carried into the preview for browser colour management. Uploaded originals can be downloaded unchanged. Links use the existing files, so keep their configured archive available. The library and the bounded preview cache work offline. Back up the profile's private `personal-sky` directory and any linked original archives. Survey-specific licences and credits still apply when an independently acquired survey background is used.

## Mosaic Architect

Choose **Mosaic** in **Composition mode** to place several camera panels over a larger region. Drag the region to move it, use the outer grips to resize it about its centre, or enter exact angular **Width** and **Height**. **Lock aspect ratio** keeps the region's proportions. The separate top handle changes the desired angle. **Undo edit** restores a prior edit and **Reset size** restores the starting dimensions at the current centre and angle. **Find field** fits the region when an edit takes it out of view. Sky zoom is independent of region dimensions and the estimated camera field.

Set the minimum **Overlap** as a percentage of the common strip width in the composition's tangent plane. The solver places individually oriented TAN footprints and verifies that their inner rectangles cover the entire requested region in the ideal camera model. It reports overlap on the axes shared by adjacent panels. This figure describes the strip width and cannot establish the fraction of interchangeable or stackable pixels. Choose a numbered panel on the chart or in **Inspect panel** to see its exact saved pointing and requested angle. Actual camera roll, usable detector edges, and whole-field obstruction clearance require separate measurements and can change the overlap or leave gaps. The requested angles do not command a rotator. A zero-overlap request provides no guaranteed registration reserve.

**Save composition** pins the region, generator, optical profile and every panel's position, angle and identity. A geometry change saves a new revision with new panel identities. Existing visits still point at the old revision. **Save as copy** starts a separate composition. The workspace refuses a layout it cannot certify, including regions whose corners exceed 15° from the centre or whose layout requires over 100 panels.

Choose **Plan this mosaic**, review the selected panels and set a shared integration goal in whole minutes. Open **Panel and capture settings** to adjust individual goals or pick a common filter and exposure. Refine individual capture settings in the Planning Desk. The total is the sum of the selected goals. Mission Control shows a roll-up for the saved mosaic revision and lists its individual panel visits. Allocate windows manually or use SMART Optimize, then explicitly save the schedule. SMART evaluates each panel centre and counts it as a separate scheduling target. It cannot infer useful optical coverage, guarantee accepted integration or execute the night. One panel can be observed explicitly through the existing visit workflow.

Back up the same private `picture-perfect` directory and browser plan workspace together. An exported plan still refers to the pinned field IDs in that profile.

## Workspace and separate windows

Use **Hide** in the composition inspector to give the chart the full workspace. **Composition** reopens the inspector. On smaller screens it opens as a sheet. Save, Save as copy when available, and Add to Mission Control remain together at the bottom. Survey and catalogue switches are beside the canvas. Open **Layers** for object, label and star controls and cache settings.

**Expand** enters browser fullscreen. **Pop out** opens a separate window with a copy of your draft, view, selected panel and background. Both windows keep their own edits and undo history. Saving checks the original revision against the latest saved revision. When another window saves first, open that revision from **Saved compositions** or use **Save as copy** to keep your edits separately. Resize or expand freely. The view keeps its angular scale until you zoom or choose **Find field** to fit the composition to the available space.

## Continue a photographic project

Open **Projects** from the observatory menu to review existing projects. To start a project, save a composition in Picture Perfect and choose **Projects → Create from saved composition**. Set independent
integration goals for each field or mosaic panel and filter. Use **Open pinned
framing** to return to the exact saved revision. Saving a new composition
revision leaves the project on its original geometry until you explicitly
adopt the new revision.

Choose **Continue project** to review each unfinished objective against the
visits already in your selected Mission Control plan. Check the night’s
visibility if you have a site and time window. Add selected visits as unscheduled
requests, then use the existing Allocate and SMART tools. Save the schedule in
Mission Control. Project history keeps its own record when a nightly plan changes.

Holodeck projects count accepted simulated exposure time from finalized linked
sessions. Extra time stays with its field and filter. Physical projects can
store goals, plan visits and assess geometric coverage. Historical exposures
still need scientific compatibility qualification before receiving goal credit.
A registered personal photograph can supply the preview and framing
independently of exposure history.

### Review historical exposures

In a physical project, choose **Import historical exposures**. Select the
pinned field and filter objective, a registered Recorded Sky archive, and FITS files. Use **Select all on this page**, **Select none**, or **Select whole archive**.
Uncheck individual files to exclude them. Inspection and the final recheck run
in batches and show progress. Reopen the project to resume an interrupted review.
Confirm the whole review once. One review supports up to 20,000 selected files. Existing files stay in
the archive. Keep the archive ID stable when relocating it. Archive locations
are the operator-configured entries in the JSON passed by
`--recorded-sky-config`. For a journaled capture, register its `exposures`
directory and retain its sibling `session.json`, `frames.jsonl` and
`SHA256SUMS` together in the original session directory.

The review distinguishes file checksums from matching unsigned-16 detector
samples. A renamed file or compatible re-export can reference the same
samples without adding an exposure. Verified duration comes from the
checksummed physical frame journal, with FITS cross-checks. Requested duration
and unmatched FITS timing claims remain separate. The ledger can show known
captured and accepted time and counts with unknown duration. Historical
exposures do not reduce a goal until all relevant scientific compatibility
requirements are qualified. Holodeck progress uses its separate ledger.

For an integrated stack, use **Personal FITS** to register it as a framing
reference. A reference image carries no exposure credit.

### Assess photographic coverage

Open **Photographic coverage** in a physical project. Choose **Assess archived
exposures** to check verified originals. A reviewed sample-identical copy can
supply registration when the original lacks a usable WCS. **Assess registered
reference** measures the photograph's footprint independently of filter goals
and exposure history. Choose **Show coverage** to open the pinned composition with its assessed coverage. Use **Coverage** to toggle the overlay and choose a filter, registered reference, or common overlap when available. **Layers** lets you hide the overlay.

Acquired area combines the assessed exposures for a filter. Common area is
their shared sky. Panel results use the assigned exposures and required
portion of the panel. Mosaic seam results consider cells within the overlap
of required panel regions. Thin overlaps can be unresolved. The overlay
distinguishes covered cells, areas outside assessed coverage and uncertain
boundary cells. Unassessed exposures are counted separately.

The calculation supports equatorial TAN and bounded TAN-SIP registration.
It uses pixel edges, finite image data, declared missing pixels and a supplied
`COVERAGE` mask when available. A stack's WCS describes its image grid. It
cannot establish the coverage or depth of the contributing exposures by itself.
Ranges describe uncertainty from geometric sampling and raster support, under
the recorded registration. An embedded WCS alone leaves absolute registration
error unassessed. A local solve reports empirical residuals. The results
establish geometric coverage only, with no inference of exposure duration,
integration depth, scientific compatibility or project completion.

### Follow a project in Workbench

Add **Photographic Project** from the Workbench instrument rail and choose an
active project. Workbench remembers the selection in this browser. Resize the
widget for a larger summary, or open **Panel and filter objectives** for the
individual requests. **Open framing** opens the exact composition pinned to the
project. **Project details** opens its full evidence view. **Continue project**
uses the reviewed Mission Control handoff in the matching observatory mode.

The widget labels Holodeck integration separately. A verified linked Holodeck
acquisition appears above the current selection, including when it belongs to
a different project. Its live accepted time is separate from finalized goal
progress. For physical projects, historical evidence may include accepted
exposures with unknown duration. Goal credit still requires qualification.
Measured area, including any registered reference area, is shown separately.
