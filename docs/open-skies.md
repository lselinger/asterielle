# Open Skies catalogue

Asterielle searches two offline SQLite databases through the same catalogue interface.
`data/library.sqlite` contains 133,102 entries under CC BY-SA 4.0.
`data/open-skies.sqlite` contains 345 entries with their existing catalogue IDs.
The latter database is a derivative of CDS/SIMBAD, prepared under ODbL 1.0, with
ESA Gaia and separately credited historical and survey coordinates. The standard
installation includes both complete databases and requires no catalogue download.
Individual photographs retain their own licences.

## Attribution and database access

Credit CDS/SIMBAD, Strasbourg, France, and Wenger et al. (2000), *A&AS* 143, 9.
The database was adapted by selecting and corroborating designations, choosing
explicit field centres, propagating or transforming supplied measurements,
preserving Asterielle IDs and indexing the result. The complete machine-readable
derivative, including its search indexes and source references, is supplied as `data/open-skies.sqlite`. Downstream
derivatives and produced works carry the applicable ODbL notices. See the
[ODbL 1.0 text](../data/licenses/ODbL-1.0.txt), [SIMBAD terms](https://simbad.cfa.harvard.edu/simbad/),
[CDS terms](https://cds.unistra.fr/legals/) and [Wenger et al.](https://doi.org/10.1051/aas:2000332).

This work uses data from the European Space Agency (ESA) mission Gaia, processed
by the Gaia Data Processing and Analysis Consortium (DPAC). Funding for DPAC
was provided by national institutions, particularly those participating in the
Gaia Multilateral Agreement. See [Gaia credit and citation instructions](https://gea.esac.esa.int/archive/documentation/GDR2/Miscellaneous/sec_credit_and_citation_instructions/),
[Gaia mission](https://doi.org/10.1051/0004-6361/201629272),
[DR2](https://doi.org/10.1051/0004-6361/201833051) and [VizieR I/345](https://doi.org/10.26093/cds/vizier.1345)
for the historical lineage.

The [source inventory](../data/sources/open-skies.json) documents scope, permissions
and retrieval hashes. [Per-field inputs](../data/sources/open-skies-records.json)
identify the source measurements, numerical conventions
and source-specific credits. They carry the same applicable data terms. The original
BY-SA catalogue, program and reference photographs have separate terms. See
[Catalogue credits](../CATALOGUE-CREDITS.md).

## Rebuild and inspect

From the source tree, run `python3 scripts/build_open_skies.py /path/to/new-output`
to rebuild the complete ODbL SQLite database from the pinned selected field inputs.
The same Python and SQLite versions reproduce its bytes. Other versions can be
validated against the contents and inventory. For independent inspection,
`sqlite3 data/open-skies.sqlite "SELECT id, record FROM objects LIMIT 5"` reads
records without Asterielle or the other database.

With the archived Convergence SQLite input at the SHA-256 specified in the inventory,
pass `--baseline /path/to/pre-split/library.sqlite` to also rebuild the BY-SA file.
That operation removes the replaced rows and their derived indexes and rewrites
the database. The source includes the resulting complete BY-SA file so using it
requires no access to the archived candidate. The online source queries and pinned
retrievals document where the offline construction inputs came from.

The reduced directions are pinned at their reviewed precision. Historical
directions use FK4 with both equinox and observation epoch set to the recorded
Besselian year, transformed to FK5 J2000. Gaia DR2 uses the catalogued ICRS
reference epoch and both proper-motion components, propagated to J2000.0.
The radio fields use the named Galactic longitude and latitude transformed to
ICRS. SIMBAD directions use the published ICRS position, and Coma uses its
independently tabulated J2000 reference. The build converts angular RA in
degrees to hours at source preparation and carries the approved decimal
hours and degrees through SQLite without display rounding. See the
[per-field inputs](../data/sources/open-skies-records.json) for each convention.

## Acquisition centres and upgrade behavior

### Alpha.2.1 to Alpha.3 and other unchanged catalogue upgrades

1. In the old version, finish observing, stow and disconnect. [Back up the exact browser workspace](#back-up-and-restore-the-planner-workspace) in the browser
   that holds your plans. Stop Asterielle while it is idle, back up the
   observatory profile and keep the old installation.
2. Verify and extract the new archive to a separate directory. Alpha.2.1 and
   Alpha.3 have byte-identical `data/library.sqlite` and `data/open-skies.sqlite`.
   For this transition, skip the historical centre command below. Keep any
   existing `previous-catalogue-centres.json` receipt in your profile.
3. Run `./launch --check`, then `./launch` from the new directory. If you used
   `--config-dir` before, pass the same path to both commands. Keep your
   existing listener options and browser address. Open Planning Desk in the
   same browser profile and verify the saved plan before observing.

Alpha.3 to Alpha.4 also uses identical catalogue files. Keep the same profile and browser origin and follow the backup, separate extraction and rollback steps above.

The same approach applies when you have verified that both catalogue files
are unchanged. An unchanged catalogue cannot recover a centre missing from
an older plan. If Asterielle reports that an original centre is unavailable,
keep that entry blocked and follow the historical recovery guidance below.

### Preserving historical acquisition centres

The reviewed defaults for Barnard 10, Sh2-247 and the whole Rosette complex
can differ from the centres used by older plans. For affected legacy ID-only
entries that still need their original centres, use the **supported original
catalogue** from the release that established those centres. Keep that
extraction alongside the new one. From the new directory, with the
observatory stopped, run the following command against the same profile.

```sh
./launch --preserve-catalogue-centres /absolute/path/to/previous-release --config-dir /absolute/path/to/profile
```

For a default XDG profile, omit `--config-dir` and use the same XDG environment
for both versions. The command verifies a supported original catalogue and
writes an atomic private receipt to the profile. A pinned digest verifies the
complete identity and coordinate map on write and read. It does not start a service.
Running the same migration again leaves the receipt intact. Retain the previous
release and a browser plan backup until qualification is complete.

Published Alpha 1.2, Alpha 1.2.1 and Alpha 1.2.2 share the same source catalogue
and contribute the five affected centres present in those editions. The frozen
Convergence and interim Open Skies review builds can supply all 296. The
browser origin and existing saved data remain the same. Legacy ID-only entries
use the locally retained centre even after restart.

If the command cannot verify the input catalogue, keep the original release
and any existing receipt. Recover from a supported original. An affected
entry remains blocked for planning and capture while its original centre is
unavailable. If you intend to reframe the target, choose a new centre
explicitly in the app. If a receipt is corrupt, keep a private copy outside
the active profile and follow the recovery guidance. The command leaves any
rejected receipt in place. Personal framing coordinates and historical
captures stay in their existing stores. Fresh installations need no migration
step and contain no historical compatibility dataset.

### Back up and restore the planner workspace

Before upgrading, save the exact browser workspace from the browser profile and
observatory address you normally use. In Chromium or Chrome, open DevTools
→ **Console** on the observatory tab and run:

```js
copy(JSON.stringify(localStorage.getItem('openseestar.planner')))
```

Paste the copied value into a private text file and keep it unchanged. It is a
JSON-quoted string, including the outer quotes, or the literal `null` if you
had no saved workspace. It can contain private observing sites and notes.
This snapshot covers the planner workspace. Keep the existing profile backup
for server-side settings and other data.

To roll back, stop the idle new version and launch the intact prior
version with the original profile and browser address. An entry created
after upgrading can make the older planner open read-only, even if the target
exists in both releases. You can restore the snapshot from DevTools regardless
of the planner's read-only state.

1. Close other tabs and detached windows for this observatory. Keep one tab
   open on the original address in the same browser profile.
2. Run the backup command again and save the current value in a **different**
   private file. This preserves all post-upgrade plan changes for the newer
   version.
3. In the console, enter the following command. Replace the entire
   `PRE_UPGRADE_VALUE` placeholder with the contents of your pre-upgrade
   file, including the outer quotes. If that file contains `null`, enter
   `localStorage.removeItem('openseestar.planner')` instead.

   ```js
   localStorage.setItem('openseestar.planner', PRE_UPGRADE_VALUE)
   ```

4. Reload Planning Desk and verify the original plans and favourites. This
   operation changes only the primary planner key. The browser's existing
   `openseestar.planner.backup` key is preserved. Plan import adds copies and
   does not replace this key.

Plans or changes saved after upgrading will be absent from the restored
workspace. Keep the separate newer snapshot and the validated local receipt
if you plan to return to the newer version.

The Barnard 344 original atlas gives B1875 declination +39°50′ on page 25. A later
transcription gives +38°50′. The original reduces to about 20:16:12.21,
+40°13′02.9″ at J2000 and corroborates the selected SIMBAD centre at 20:16:12,
+40°13′00″. See the [original Barnard page](https://repository.gatech.edu/entities/archivalmaterial/3ccb2df3-c1b5-467b-beb0-9e1d11993eca).

The Ced 214 and Sharpless 171 records remain separate and retain their
containment relationship. The previous `S 171` equivalent designation for
Ced 214 was removed. The 1,177 Lynds research entries remain withheld.

## Release rights review

The proposed licensing arrangement requires confirmation of database independence,
earlier comparison-assisted selection and the scope of the SIMBAD grant for individual
contributors. The technical build and source credits do not establish that clearance.
