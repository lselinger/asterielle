# Asterielle v0.1.0-alpha.3

Alpha.3 adds Picture Perfect and Photographic Projects to the local observatory workflow. Frame a target on the offline sky chart, save a composition, and recall its exact geometry. Plan mosaics one panel at a time with Mission Control. Projects keep panel and filter objectives, saved composition revisions, and explicitly linked visits together.

- Picture Perfect can match framing to a registered personal FITS reference. The local S30 Pro solver is optional and requires compatible images with approximate pointing.
- SMART can propose observing windows for review before the schedule is saved. Planning does not start acquisition.
- Holodeck supports simulator rehearsals, with project progress credited only for eligible linked and finalized simulated receipts. Historical physical evidence and measured photographic coverage remain separate from simulated goal credit.
- The offline Knowledge Base includes fourteen observer guides and two outdoor field guides. The Showcase includes selected captures and the provenance of recorded, simulated and photographic material.

## Install or upgrade

Choose the Linux x86-64 archive or the Linux ARM64 archive for 64-bit Raspberry Pi OS. The portable release requires glibc 2.34 or newer and includes its own Python runtime. Verify the archive with SHA256SUMS, extract it into a new directory, then use `./launch --check` and `./launch`. Open the printed local address. See [Quick Start](quick-start.md#start-asterielle) and the [first-night guide](getting-started/first-night.md).

Alpha.2.1 and Alpha.3 use identical catalogues. Keep the prior installation, back up the profile and browser workspace, and follow the [upgrade and rollback instructions](open-skies.md#acquisition-centres-and-upgrade-behavior). An existing historical centre receipt stays with your profile.

## Qualification boundaries

The supported equipment path uses the owner-enabled onboard Alpaca service. The earlier Alpha.1.2.2 qualification covered the Seestar S30 Pro in Alt/Az indoors on x86-64 and Raspberry Pi ARM64. Alpha.3 real-sky observing, physical pointing and tracking performance, camera roll, usable optical coverage, physical photographic continuation and physical project attribution require separate qualification. Planned mosaic footprints and requested orientation describe the composition. Holodeck uses simulated data, and Recorded Sky plays back archived data.

See [LICENSE](../LICENSE), [NOTICE](../NOTICE.md) and [catalogue credits](../CATALOGUE-CREDITS.md). The upstream sources companion is available alongside the two portable archives and application source.
