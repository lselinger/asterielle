# Asterielle portable — private qualification

Extract each version into its own directory. Keep the archive and its SHA-256
file private. Use the archive matching the host's 64-bit Linux userspace
(`x86_64` or `aarch64`) with glibc 2.34 or later and a regular, unprivileged
user. The server requires no desktop environment. Use a browser on the
server or a separate trusted device.

1. Run `./launch --check` in the extracted directory. It checks the bundled
   runtime, decoder and profile without touching the telescope or installing
   anything.
2. Run `./launch`. Open the printed localhost URL, then choose Simulator.
   See the included LAN access guide for the existing HTTPS setup.
3. Use Ctrl+C to stop from the terminal after ending imaging and disconnecting.
   Do not stop or change versions during a hardware operation. SIGTERM also
   enters the normal server shutdown when running under a user service.

The default profile is under your XDG directories. To use an existing profile,
pass `--config-dir /absolute/path/to/profile` consistently to all versions.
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

A new install has no telescope authorization or browser/HTTPS identity.
Expose the onboard Alpaca interface from your own Seestar and add the endpoint
for ordinary discovery and eligible onboard operations. Signed native controls
require a device-trusted private credential under your own control. This
candidate includes no credential and does not enroll a signer on the scope.
An independently supported enrollment/provisioning workflow remains open.

The bundled decoder is built from FFmpeg 8.0.1 for the required RTSP profiles.
Review all notices and provenance before considering redistribution. The
decorative art and application licence remain under review.

For a Linux desktop launcher, use the extracted bundle's `web/pocket/icon-512.png`
as its icon. Point the launcher at `launch` and use the name **Asterielle**.

For local management from the extracted directory use `./bin/asterielle --help`.
For an installed release, link that command into `~/.local/bin`. Use
`asterielle status` and `asterielle access-code` from the same operating-system
account as the backend. The browser code lives in memory and changes on restart.
`asterielle logs` shows the current lifecycle events. For a foreground profile,
`asterielle stop` from another terminal checks for active work and telescope
ownership. An optional systemd user service named `asterielle.service` adds
`start` and `restart` using its configured launch arguments. To manage an
explicit standalone profile, pass `--config-dir` before the command.
