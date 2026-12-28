# Offline pointing support

**Experimental Alpha.6.** The Linux release archives include the offline pointing engine and accept observer-supplied indexes. Use the instructions for the build and profile you will take into the field. Alpha.4 uses near-target verification.

On a Linux bundle that includes the offline pointing engine, three additional index files let Observe identify a field outside the near-target search. You can prepare them ahead of time and use them offline. The telescope can stay disconnected during setup.

1. On a connected computer, download [index-4108.fits](https://data.astrometry.net/4100/index-4108.fits), [index-4109.fits](https://data.astrometry.net/4100/index-4109.fits) and [index-4110.fits](https://data.astrometry.net/4100/index-4110.fits) from Astrometry.net. Together they take about 169 MB.
2. Put the three files in a folder named `pointing-index` inside the Asterielle profile you use for observing. Use `./launch --check` to see the selected profile, or pass your normal `--config-dir` to each command. The folder should contain only those three regular files, with their original filenames. It stays with the profile when you extract a new Asterielle bundle.
3. Run `./launch --check-pointing` with that same profile. It verifies each file’s size and SHA-256 and loads the bundled engine. A successful check reports **Offline pointing ready**. If the check names a missing or altered file, replace that file with a clean download from the publisher and repeat the check.

If you share the indexes across profiles, set `ASTERIELLE_POINTING_INDEX` to the absolute path to a dedicated folder containing those files. Use the same setting during preflight and normal launching. Asterielle opens the files read-only and leaves their retention to you. There is no background download.

Public bundles that include the engine do not redistribute the three indexes. Obtain them directly from their publisher under its [data terms](https://astrometry.net/doc/readme.html#license). Engine availability depends on the bundle. Check readiness before the observing session.

Near-target verification works without the optional data. If a near-target solve fails and the broader solver is unavailable or reaches its time limit, Observe keeps the pointing exposure for review. Start any further pointing attempt only after checking equipment ownership, current idle state and clearance. Optical Sync requires a fresh, verified optical solution. A successful offline check establishes software readiness. Follow the [field guidance](field-guides/first-light.md) for supervised telescope operation.

## Solver attribution and citation

The portable pointing engine uses the independently developed [astrometry-net-engine](https://github.com/vkoupr/astrometry-net-engine) wrapper and the Astrometry.net engine. The bundled `astrometry_net_engine-1.0.0.tar.gz` source archive contains the version's `CITATION.cff` at its root. The upstream project's [citation file](https://github.com/vkoupr/astrometry-net-engine/blob/main/CITATION.cff) and [Astrometry.net paper](https://doi.org/10.1088/0004-6256/139/5/1782) give the requested scholarly citations. Some installed wheel copies of the upstream attribution README do not include that relative citation file beside the README; the matching source archive supplies it. Licences and original attribution remain in the bundle and [project notices](../NOTICE.md).
