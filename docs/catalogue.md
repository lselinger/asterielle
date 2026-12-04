# Offline target library

Night Planner uses **133,103 plannable records** in a bundled, read-only SQLite
library. Normal searches stay on the local application service. The personal collection supports offline manual entry; no proprietary Seestar database is used.
Listing a target is not a visibility recommendation; all positions are J2000,
not current/apparent pointing coordinates.

The catalogue identity layer adds reviewed region discovery,
explicit designation conflicts and source-backed relationships in the same database.
Coordinate-withheld inventory entries are discoverable but are not planning targets.
All 13,476 earlier canonical records remain unchanged; old plans retain their IDs.

## Source audit and redistribution

| Imported source | Pinned version | Licence and attribution | Scope |
|---|---|---|---|
| [OpenNGC](https://github.com/mattiaverga/OpenNGC/tree/be3cd6c5498806a2fbb2f7e0452ef802dbb02be0) | `be3cd6c5498806a2fbb2f7e0452ef802dbb02be0` | CC BY-SA 4.0; Mattia Verga and OpenNGC contributors | Full NGC.csv and addendum.csv; source-declared duplicates/nonexistent objects handled separately |
| [AstroNexus HYG misc DSO](https://github.com/astronexus/HYG-Database/tree/c7f7f883fe678cc7680169a50ccd7dcc49b060ce/misc) | `c7f7f883fe678cc7680169a50ccd7dcc49b060ce` | **CC BY-SA 2.5**, per misc/LICENSE.html; AstroNexus/HYG contributors | 327 rows with primary or secondary M, C, Col or Mel identifiers; not the full 220K collection |
| [Wikidata structured data](https://www.wikidata.org/wiki/Wikidata:Licensing) | Revisions recorded per snapshot | CC0 1.0; Wikidata contributors | Four explicitly selected entities, not a catalogue-wide import |

| [HYG stellar catalogue](https://github.com/astronexus/HYG-Database/blob/c7f7f883fe678cc7680169a50ccd7dcc49b060ce/hyg/README.md) | v4.1, `c7f7f883fe678cc7680169a50ccd7dcc49b060ce` | CC BY-SA 4.0; David Nash / AstroNexus | 119,625 stellar rows, retaining identifiers and J2000 positions; Sol excluded |

The AstroNexus **misc** data licence differs from the HYG stellar database's
licence. Its retained README explains its source codes: miscellaneous material,
NGC 2000, Historically Corrected NGC, PGC, Collinder, Perek–Kohoutek and faint
clusters. Selection retains those original source codes in the input snapshot.
OpenNGC's guide retains field source-code definitions and credits for NED,
SIMBAD, HyperLEDA and other contributors. These are upstream licence declarations,
not an independent legal audit of every upstream observation or compilation.

The normalized, adapted data library is distributed under **CC BY-SA 4.0**;
[CC BY-SA 2.5 §4(b)](https://creativecommons.org/licenses/by-sa/2.5/legalcode) permits adaptations under later versions with the same elements. The original misc subset retains its 2.5 notice.
Record provenance retains each input's original licence, source identifier,
revision and URL. This does not choose a licence for application code.
Full licence texts are in `data/licenses/`; original source notices and compressed
snapshots are in `data/sources/`. The two uncompressed AstroNexus notice files
have trailing whitespace normalized; their substantive content is retained.
Attribution must accompany redistribution.
Changes include selection, identifier normalization, explicit cross-identification,
taxonomy mapping, coordinate conversion and indexing; no visibility data is added.

Wikidata snapshots: Q1148673 (Medusa Nebula), Q870674 (Coma Cluster), Q79182222
(LDN 1622), Q9185498 (Cederblad 214). Their exact revisions are in
[data/sources/manifest.json](../data/sources/manifest.json). Import requires explicit
J2000 (P6259), degree units and one RA/Dec value. These are community-maintained
catalogue statements, with original claims/references retained in the snapshots;
they have not been independently measured or qualified for pointing.

### Sources researched but excluded

- [Stellarium default DSO catalogue](https://github.com/Stellarium/stellarium/tree/master/nebulae/default)
  offers broad Sh2/Barnard/LBN/LDN/Collinder/Melotte/Abell coverage. Root GPL terms
  and many credited input catalogues do not establish a clear data-specific
  redistribution grant for the combined table. Do not incorporate without review.
- [Saguaro Astronomy Club downloads](https://www.saguaroastro.org/sac-downloads/)
  provide useful downloadable collections; an explicit redistribution licence was
  not established in this audit. Excluded.
- [CDS VizieR](https://vizier.cds.unistra.fr/) hosts the original Sharpless, Lynds,
  Barnard and Abell publications. Download access alone is not a redistribution
  licence. Publisher/catalogue-specific terms and provenance need review.
- Other GitHub mirrors and application code licences do not automatically license
  their input astronomical tables. No proprietary official-app catalogue was used.

## Coverage

Counts below are **canonical objects carrying a catalogue identifier**, including
explicit duplicate aliases. Counts overlap and are not counts of unique catalogue
numbers or a promise of completeness. NGC/IC component suffixes retain identity.

| Catalogue | Objects | Coverage / gap |
|---|---:|---|
| NGC | 8,098 | OpenNGC entries and explicit duplicate aliases |
| IC | 5,503 | OpenNGC entries and explicit duplicate aliases |
| Messier | 109 | 109 identifiers; M102 intentionally absent in the reviewed inputs |
| Caldwell | 109 | 109 objects; Double Cluster stays a composite distinct from its components |
| Collinder | 109 | Partial; explicit source cross-identifications and selected AstroNexus rows |
| Melotte | 12 | Partial |
| Sharpless Sh2 | 2 | Very sparse: Sh2-155 and Sh2-274 only |
| Barnard | 1 | B33 only |
| LBN | 95 | Cross-reference subset, not full Lynds catalogue |
| LDN | 1 | LDN 1622 only |
| Abell planetary nebulae | 0 | No explicit Abell PN identifiers imported; Medusa has other source identifiers |
| Abell galaxy clusters / ACO | 1 | ACO 1656 only |

**Sh2-171** now resolves from Sharpless 171 and both Teddy Bear spellings. It links
to NGC 7822 and Cederblad 214 without taking either object's coordinates. Question Mark,
Heart, Soul, Wizard, Lobster Claw and Squid are discoverable as distinct region or
framing records. Select a related target to use its own planning position. M102 is
a discovery-only disputed identification linked to NGC 5866; the catalogue retains
109 plannable Messier designations.

## Taxonomy and object counts

| Object type | Count |
|---|---:|
| Emission nebulae | 92 |
| Reflection nebulae | 38 |
| Planetary nebulae | 131 |
| Dark nebulae | 3 |
| Supernova remnants | 11 |
| Open clusters | 764 |
| Globular clusters | 208 |
| Galaxies | 10,521 |
| Galaxy clusters | 1 |
| Galaxy groups / pairs | 270 |
| Clusters with nebulosity | 67 |
| Stellar associations | 63 |
| Nebulae (unspecified) | 94 |
| Stars | 120,172 |
| Double stars | 244 |
| Asterisms | 0 |
| Unknown / unclassified | 422 |

Generic `Neb` remains unspecified nebula; `Cl+N` remains cluster with nebulosity.
`Other`, unrecognized types and nova classifications without an applicable type
stay unknown. Galaxy pairs/groups are separate from galaxy clusters. No type is
inferred from an identifier prefix. H II regions map to emission nebulae.

## Identity, coordinates and provenance

Canonical IDs preserve original OpenNGC keys (including all 12 previous targets).
Additional records use `ASTRO:<source-row-id>` and `WD:<entity-id>`. Aliases and
source identifiers remain separate from canonical identity. Bare Abell numbers
remain ambiguous; `Abell PN` and `ACO` / `Abell GC` are distinct search namespaces.
Case, spacing, punctuation, common prefix variants and zero padding normalize.
Names/aliases and identifiers are indexed; exact identifier matches rank first.

Historical library version 2 records `normalization_version: 2`. Version 3 adds
explicit bare “Sharpless 129” spelling while retaining prior namespaces. Signed coordinate-form LBN/LDN
names retain latitude sign and decimal components in a separate key namespace from
integer catalogue numbers. Optional `G`, case and redundant leading/trailing zeroes
normalize without rounding. For example, `LBN 118.11+04.78` finds Ced 214, whereas
`LBN 118.11-04.78` and integer `LBN 118110478` do not. Incomplete decimal coordinate
forms are kept opaque. These are identifier tokens, not computed sky coordinates.
Trusted source callers can explicitly qualify Cederblad `C` or Sharpless `S` through
`normalize_identifier(..., namespace="cederblad" / "sh2")`; bare `S` is never globally
promoted, and the existing default `C` Caldwell convention remains compatible.
The rebuilt index changes no canonical IDs, object data, provenance or plan schema.


Only OpenNGC's explicit, unambiguous `Dup` references produce redirects. No
position-based merging occurs. AstroNexus primary IDs take precedence for explicit
cross-matching; a conflicting secondary cross-reference is retained as a related
object with a conflict explanation, not turned into a false identity alias. A
composite such as Caldwell 14 is distinct from NGC 869 and NGC 884. Unresolved
cross-matches remain source-specific records. See manifest exclusions/redirects.

OpenNGC sexagesimal coordinates are validated and converted to hours/degrees.
AstroNexus radians are converted using its documented units. Its radius/semi axes
are doubled into angular diameters, with absent minor dimensions left null.
Wikidata quantities require degree units and explicit epoch. Dimensions are
optional, source-defined and not a camera framing/visibility prediction. Original
compressed rows, coordinate strings where available and per-field source codes
remain available for reproducibility.

## Build and update procedure

```sh
python3 scripts/build_library.py
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s tests -p '*browser*.py' -v
```

The build is entirely offline and uses Python's standard library and SQLite FTS5
trigram support (SQLite 3.34+). It verifies SHA-256 of decompressed source snapshots,
builds a fresh database and replaces only generated repository assets. The checked-in
SQLite file is about 85 MiB, with a compact identity manifest. Search uses a
trigram index, bound parameters, bounded pages and read-only immutable connections.
The database is catalogue content; user plans remain in browser storage.

For an update: review the new source/version, licence and notices first; download
only the reviewed files; record exact URLs, revisions and hashes in the source
manifest; retain compressed inputs and notices; review classifications, identifier
conflicts and exclusions; rebuild; inspect count/coordinate/identity changes and run
all tests. For AstroNexus, `python3 scripts/select_astronexus.py /path/to/dso.csv`
reproduces the pinned subset from a separately obtained full upstream CSV and
rejects a different upstream hash. No script automatically accesses the network. SQLite build version is recorded in
the generated manifest: byte reproducibility applies to the same SQLite engine;
other engine versions must preserve logical content, with page layout allowed to differ.

Do not remove or silently remap previously issued canonical IDs during future
updates. Resolve retirements through an explicit, tested migration retaining the
original plan backup. This release leaves storage schema v1 and all previous IDs
unchanged; unknown imports still fail safely. The legacy 12-object `/catalogue.json`
and `scripts/build_catalogue.py` remain unchanged for compatibility and tests.

## Remaining work

Obtain explicit dataset redistribution terms for full Sh2, Barnard, LBN, LDN and
both Abell catalogues; improve Collinder/Melotte coverage; resolve region overlaps
with documented relationships; review source mistakes and taxonomy with astronomy
expertise. No instrument, apparent-position calculation or hardware testing has
been performed or is required to browse this library. Hardware pointing must never
use this catalogue without separate authorized coordinate/frame qualification.


## Completion research and search interpretation

Follow-up licensing and original-record research
identifies CC0 reference assertions, NASA/HEASARC rights metadata, publisher/table
clearance and original Barnard transcription as practical routes. It qualifies the
initial blanket “licence not established” findings without importing any new source.
The historical design records examples
and independent presence, designation, position and rights states. These are research
and design outputs; the current UI/API does not yet expose this richer distinction.


## Personal targets and online lookup

In **Discover** or **Explore Sky**, open **Missing a target? Add it manually**.
Enter independently verified J2000 RA in decimal hours, declination in degrees
and a coordinate source. The manual path works offline.

Existing personal targets, including previously saved Wikidata records, keep
their IDs and provenance in the private `personal-targets.json` file. Browser-local
plans/favourites and the personal collection have separate backup paths.

Interactive Wikidata lookup is retired. SIMBAD and Horizons remain deferred.
Mars and other moving objects need time-dependent positions. No network request
occurs from a catalogue search. Existing ESA/Hubble reference images remain
available under their separate image notices; no new outlines are bundled.

## Reference photographs and catalogue extent

Planner target review and the individual Night Choreographer timeline use the
same offline reference manifest. A card requests the small publisher rendition.
**View larger** requests a separately pinned rendition when one is bundled.
Full credits, licence and original source are visible beside each photograph.
Each record distinguishes an object field, a detail, or an associated region.
Reference photos preserve publisher orientation and colour and are displayed
separately from sky geometry.

The optional **Catalogue extent** diagram uses the OpenNGC major and minor axes
and position angle, with north up and east left, plus an angular scale bar.
A noncircular extent needs a recorded position angle. Records with insufficient
dimensions show no ellipse. The diagrams describe approximate catalogue extent.
Irregular nebula outlines await independently established rights and provenance.

`python3 scripts/reference_images.py validate` verifies the stock assets
offline. `fetch` restores a missing rendition using the exact reviewed
publisher URL and verifies bytes and SHA-256 before installation. ESO and
ESA/Hubble observation releases use their CC BY 4.0 notices and per-asset
credits. DSS-derived additions were excluded from the pilot.
