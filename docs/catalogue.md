# Offline target library

Celestial Atlas includes 133,447 actionable astronomical identities, 419,060 normalized search keys and 145 targets with reference photographs. The catalogue is available offline. Personal framing and photos stay separate from the scientific records and bundled references. See [Open Skies data sources and redistribution terms](open-skies.md).

The Convergence candidate uses the [Open Skies catalogue arrangement](open-skies.md).
The earlier editions described below retain their historical source inventories. The
current distribution contains a separate CDS/SIMBAD-derived SQLite database.

Night Planner uses **133,447 plannable records** in a bundled, read-only SQLite
library. Normal searches stay on the local application service. The personal collection supports offline manual entry; no proprietary Seestar database is used.
Listing a target is not a visibility recommendation; all positions are J2000,
not current/apparent pointing coordinates.

The catalogue identity layer adds reviewed region discovery,
explicit designation conflicts and source-backed relationships across the bundled databases.
Ordinary search returns fixed positions accepted by planning and observing. Exact aliases may offer multiple choices. An unmatched catalogue code does not fall through to a similar code.
Previously supported targets retain their IDs.

## Celestial Atlas coverage

All 133,103 Alpha.1.2.2 identities remain available. For centres revised by Open Skies, upgrade migration preserves supported historical values in the local profile. The shorthand S 171 was removed for Cederblad 214 while retaining both distinct objects and their relationship. Atlas adds 336 targets and makes eight former historical identities actionable.
The bundled library has 145 photographic subjects with individually supplied
credits and licences. Missing imagery, visibility or optical framing information
does not affect target admission.

* **Teddy Bear** offers the Cepheus Sh2-171 field and IC 1795 in Cassiopeia.
  **Flying Bat** and **Giant Squid** remain separate even though they overlap.
* **Sadr Region** uses the historical Sh2-108 emission-field reference from
  [Sharpless Table 1](https://articles.adsabs.harvard.edu/pdf/1959ApJS....4..257S#page=4).
  IC 1318 retains its earlier centre and identity. **Cosmic Question Mark**
  uses the great-circle midpoint of the printed Sh2-170 and Sh2-171 positions.
  These reductions treat the paper’s 1900 equatorial positions as FK4 B1900
  and precess to FK5 J2000. The Question Mark centre is a photographic framing
  choice for the broad Cepheus field. [Photographic field identification](https://apod.nasa.gov/rjn/apod/ap211013.html)
* **M102** offers NGC 5866 and NGC 5457 as separate choices. The disputed
  historical identity has no standalone position. [Hubble Messier catalogue](https://science.nasa.gov/mission/hubble/science/explore-the-night-sky/hubble-messier-catalog/messier-102/) · [HEASARC Messier catalogue](https://heasarc.gsfc.nasa.gov/W3Browse/catalog/messier.html)

The earlier Atlas research input uses the source-specific decisions in
[Catalogue credits](../CATALOGUE-CREDITS.md) and the
[Atlas rights manifest](../data/sources/atlas.json). The Wikidata CC0
structured claims retain their references. This permits use of the reviewed
selection under Wikidata’s stated terms with the source lineage disclosed.
The current package includes the separate, indexed Open Skies derivative and its pinned construction inputs. It omits the earlier electronic comparison datasets. A concentrated
set of 1,177 additions attributed to the CDS/Lynds compilation is held privately
pending a compatible bulk grant or independently sourced positions. The original
published LDN entry remains. Individual short names and published factual
measurements have distinct provenance. An upstream referrer is not the grantor of
a separate dataset licence. [Wikidata licensing](https://www.wikidata.org/wiki/Wikidata:Licensing) · [HEASARC Lynds documentation](https://heasarc.gsfc.nasa.gov/W3Browse/nebula-catalog/ldn.html)

Rebuild the data in a development checkout with
`python3 -B scripts/build_atlas.py PATH_TO_QUALIFIED_ATLAS_II_ARCHIVES`.
The build checks the three input ZIP hashes, records the rights hold, rebuilds
the search index, checks SQLite integrity and verifies every bundled image
against its digest. Catalogue-wide validation lives in
[`tests/test_celestial_atlas.py`](../tests/test_celestial_atlas.py).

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

The normalized, adapted base library is distributed under **CC BY-SA 4.0**. The [Open Skies derivative](open-skies.md) is supplied under ODbL 1.0.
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

## Catalogue use and historical research

Explore Sky distinguishes direct designations, ambiguous names and related
objects. Planning and observing use the saved J2000 acquisition centre.
Coordinate and apparent-position review is part of the pointing workflow.
Catalogue inclusion does not qualify a telescope or establish site clearance.
See [Explore Sky and Mission Control](convergence.md) and the
[equipment limits](alpha-1.2.2.md).

Earlier research evaluated full Sharpless, Barnard, Lynds and Abell imports
and historical cross-identifications. The shipped selection and its terms are
documented in the [Open Skies catalogue notes](open-skies.md) and the source
registers. Proposed research additions should not be read as shipped coverage.

## Personal targets and online lookup

In **Explore Sky**, select **Create personal target**. From an existing target, select **Adjust framing**.
Enter independently verified J2000 RA in decimal hours, declination in degrees
and a coordinate source or description. The manual path works offline.
To frame an existing object, select its identity in Discover, then choose
**Create photographic framing**. Name the framing and adjust the prefilled
centre. Save it and add the separate personal entry to a plan or find it in
Observe. Each saved framing has its own immutable target ID and retains its
parent reference. Saving another composition creates a new entry, so existing
plans keep their acquisition centre.

Existing personal targets, including previously saved Wikidata records, keep
their IDs and provenance in the private `personal-targets.json` file. Browser-local
plans/favourites and the personal collection have separate backup paths.

Interactive Wikidata lookup is retired. SIMBAD and Horizons remain deferred.
Mars and other moving objects need time-dependent positions. No network request
occurs from a catalogue search. Existing ESA/Hubble reference images remain
available under their separate image notices; no new outlines are bundled.

## Reference photographs and catalogue extent

[Picture Studio](picture-studio.md) manages private imports and personal galleries.
The bundled references retain their own provenance and licences.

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

The Atlas test checks the names, subject IDs, licence links and hashes for
all bundled JPEGs. Reference renditions from ESO, ESA/Hubble, NOIRLab, Sloan and
individual Commons contributors retain their own item-level licences and
provenance. Images load locally on demand. A detail view or processed survey
composite can differ substantially from a telescope’s field or appearance.
