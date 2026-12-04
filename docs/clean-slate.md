# Installation layout and management

Keep versioned release directories under the user installation prefix, an optional systemd user unit under the XDG configuration directory, and an executable in the user’s PATH. The application keeps its configuration, state, logs and data in the existing XDG storage model. The per-profile storage manifest can retain external image locations.

The management command uses a Linux Unix socket tied to the configuration directory. The backend accepts requests from its own OS user and never writes the access code to its operational log. The management stop path closes admission to incoming browser requests before checking cached acquisition and telescope ownership. With an active or uncertain state, it asks the user to resolve that state from the application. The command does not control a telescope.

Standalone start runs in the current terminal. Stop can be requested in another terminal. Restart is supported for the configured systemd user service, which retains the configured launch arguments. Managed production migration retains the previous release and settings as rollback.
