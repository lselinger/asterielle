# Picture Studio and personal target galleries

Open **Explore Sky**, select an identity, then choose **Picture options →
Picture Studio**. The same picture preferences apply in Mission Control and
Workbench. Choose **Import photograph** and select a JPEG or PNG in the browser.
The file can be on the observatory computer or on the device running your
browser. The browser prepares the crop before sending it to the observatory.

1. Choose **Catalogue card · 16:9** for the Explore Sky photo tile, use another
   preset, or enter a freeform width-to-height ratio. Use the
   zoom and position sliders or drag the crop preview to reposition it. Rotate
   either way in 90° steps. **Reset framing** restores the source composition.
2. Review the preview and output dimensions. Adjust the optional JPEG quality
   and add a title or credits. Select **Retain uploaded original privately**
   if you want a separate copy of the source file stored on this observatory.
3. Choose **Add photograph**. The new entry becomes preferred. Open any entry
   to view it at catalogue resolution. **Download retained original** retrieves
   a source copy when you saved one.

Use **Make preferred** for one image, **Random this session** to choose once per
browser tab session, **Restore reference** for the bundled reference, or **No
image**. None of those choices deletes photographs. Open **Gallery settings**
to change the per-target limit, which starts at five. **Choose saved capture or
stack** in Picture Options adds a link to the existing saved image and its
integrity receipt. Opening Picture Studio also brings the previous saved-image
preference into an empty gallery. The original browser preference is retained
and still serves as a fallback before migration. The gallery preserves the
separate identities of personal framing targets and their catalogue parents.

Removing a link leaves its capture or stack intact. Removing an imported photo
deletes its catalogue renditions and any source copy retained with that entry.
The file on the device that uploaded it remains under that device's control.
A replaced entry keeps its identity and preferred selection.

![Picture Studio rotates and prepares an Iris Nebula crop and adds it to the selected target](images/convergence-picture-studio.gif)

*Holodeck walkthrough using the bundled Iris Nebula reference by N. Taylor Blanchard (Northrim), rotated in preview and cropped for catalogue display. [Source](https://commons.wikimedia.org/wiki/File:Iris_Nebula_NGC_7023.jpg) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).*

![The personalized Iris Nebula field in Explore Sky with its selected crop and J2000 coordinates](images/convergence-iris-personal-framing.webp)

*This personal Iris field keeps its own J2000 coordinates. The capture handoff from Planning Desk uses the saved centre of RA 21.08300 h, Dec +68.16956°.*

## Photo format and private storage

The browser applies EXIF orientation and converts display pixels through an sRGB
canvas. Transparent areas appear against black. Preparation preserves the chosen
aspect ratio, never upscales and uses a maximum 2048-pixel long edge. JPEG quality
defaults to 92. A separate thumbnail of up to 420 pixels is encoded from the same
prepared pixels. Both JPEGs are encoded once from the cropped canvas and omit
original EXIF, location fields, comments and other source metadata. Credits you
enter are stored separately. A retained source copy is byte-identical and can
still contain private metadata.

For catalogue-only imports, Picture Studio decodes still JPEG and PNG files locally
within the browser’s capabilities. It sends only the bounded crop, even when the
source is larger. Optional original retention accepts up to 40 MiB, 40 megapixels
and a 16,000-pixel edge. The prepared PNG is bounded before server decode. The limit can
be set from one to 50 photographs per target, subject to the current item count.
The private gallery has a 512 MiB stored-image budget and a 1,500-entry limit.
An authenticated remote browser transfers the prepared crop and any requested
original through the observatory connection. The application uses no external
image service.

The database lives at `target-gallery/photos.sqlite3` in the configured
observatory data directory. Include the private gallery in observatory backups.
Bundled references, original FITS, saved observations, pointing coordinates and
personal acquisition centres remain independently stored.

## Adding an authorized public reference

The public collection has a separate maintainer review. Personal gallery entries
stay private even if the owner adds attribution and a title.

1. Obtain the author's written permission for distribution, derivatives and the
   proposed licence. Confirm rights to the specific rendition and request public
   credit wording. Preserve the permission and original privately. Use a licence
   supported by the reference manifest and record the source and licence URLs.
2. Validate the field against the canonical Atlas identity using a plate
   solution, coordinates or authoritative publisher evidence. Describe whether
   the photograph represents the object field, a detail or an associated region.
   Preserve observing provenance and use the author's actual integration,
   equipment and passband information when available.
3. Prepare a cleared display copy independently of the private gallery. Review
   the delivered pixels, captions and metadata for private content. Register
   only the cleared JPEGs under `web/visual/targets/`, with a unique asset ID.
   Use `web/target-image-references.json` for canonical target ID, credit,
   licence, source, field scope, rendition changes, byte counts and SHA-256
   digests. Preserve separately credited existing photographs as alternatives.
4. Run the Celestial Atlas photograph checks and verify links, credit visibility
   and distribution contents. If adding a photographed identity, update the
   expected coverage count deliberately. Review that the package contains only
   the approved files and the corresponding licence/attribution records.
