# Asterielle portable — private qualification

Extract each version into its own directory. Keep the archive and its SHA-256
file private. Use the archive matching the host's 64-bit Linux userspace
(`x86_64` or `aarch64`) with glibc 2.34 or later and a regular, unprivileged
user. The server requires no desktop environment. Use a browser on the
server or a separate trusted device.

1. Run `./launch --check` in the extracted directory. It checks the bundled
   runtime and profile without touching the telescope or installing
   anything.
   For wide-field recovery, follow [Offline pointing support](docs/offline-pointing.md)
   and check the same profile before a field session.
2. Run `./launch`. Open the printed localhost URL, then choose Simulator.
   See the included LAN access guide for the existing HTTPS setup.
3. Use Ctrl+C to stop from the terminal after ending imaging and disconnecting.
   Do not stop or change versions during a hardware operation. SIGTERM also
   enters the normal server shutdown when running under a user service.

The default profile is under your XDG directories. To use an existing profile,
pass `--config-dir /absolute/path/to/profile` consistently to all versions.
[Save the browser workspace](docs/open-skies.md#back-up-and-restore-the-planner-workspace) before switching versions. Follow the [Open Skies upgrade instructions](docs/open-skies.md#acquisition-centres-and-upgrade-behavior) to check whether your version needs historical centre preservation.

Run upgrades side by side. Extract the new version, run its preflight, then
stop the idle old instance and start the new version on the same profile and
browser origin. To roll back, stop the idle new instance and run the previous
version from its own directory. Always keep a private backup before changing
versions. Browser-local layouts depend on retaining the browser and origin.

To opt into a user service, run `./launch --print-service` with the same
profile and listener arguments you use for a foreground launch. Review the
generated unit and save it under a new name in your user unit directory.
Then explicitly reload and start or enable that unit with `systemctl --user`.
Printing the unit creates no files and starts no process. On a headless server,
startup before login also requires a user manager configured for lingering.
Use an explicit, reviewed First Light launch only within the established
attended operating envelope. The existing flags are passed to the server.
Run `./launch --help` for launcher options and server arguments.

A new install starts with an empty equipment profile. Enable Seestar Alpaca
on your telescope, then use the Telescope Setup guide to discover and remember
it. Connect from Observe or Workbench. Browser access and optional HTTPS
are managed separately in the observatory settings.
