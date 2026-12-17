# Open Asterielle on a computer or phone

Start Asterielle on your observatory computer with **launch** from the extracted portable folder. Open the displayed address, normally `http://127.0.0.1:8765/`. **Local Only (default)** is for the browser on that computer and does not require a LAN access code. Asterielle runs on the observatory computer even when you use a phone as a client.

## Set up private HTTPS access

1. On the observatory computer, open **Settings → Network Access**. Under **How would you like to access Asterielle?**, choose **LAN HTTPS (recommended)**. Keep **Selected network only** and choose the Wi-Fi or Ethernet address shared with the computer or phone you want to use.

   ![Network Access in Settings with the LAN HTTPS choice and Generate local HTTPS certificate](images/lan-provision.png)

   *Earlier settings layout with an example address. The current certificate controls are in Security & trust. Choose your observatory computer's address from the list.*

2. Choose **Review certificate and trust** to open **Security & trust**, then select **Generate local HTTPS certificate**. Certificate changes require Local Only on the observatory computer. Select **Download public CA certificate** on the observatory computer. Transfer this public file through a trusted channel such as USB. On each client, compare the certificate's SHA-256 fingerprint with the one in Settings before [trusting it](#trust-the-public-ca-on-a-client). Keep all private keys on the observatory computer.

   ![Earlier public CA download and SHA-256 fingerprint controls](images/lan-public-ca.png)

   *Earlier settings layout with a disposable example certificate. The current controls are in Security & trust. Verify the fingerprint from your own installation.*

3. Return to **Network access** and select **Review network changes → Save for next restart**. Note the proposed HTTPS address. Finish observing and disconnect from owned equipment before stopping and restarting Asterielle normally. Saving settings does not restart the app or the telescope. Changing the scheme, address or port changes browser-local storage. Export browser-local plans and favourites before moving to another address if you need them there.

   ![Save network settings for next restart and the restart-required message](images/lan-save.png)

   *Earlier settings layout. Use Review network changes and Save for next restart in the current interface. The proposed address becomes active after Asterielle restarts successfully.*

4. On the observatory computer, open a terminal in the extracted folder and run `./bin/asterielle access-code` as the account running Asterielle. An installed management command can use `asterielle access-code`. Use the same profile options as the launcher if you started with a custom profile. The code changes on each LAN start. Keep it private.
5. On the client, open the saved **HTTPS** address. Enter the current **Access code** and choose **Sign in**. Use **Navigate → Pocket Observatory** where shown, or open `/pocket` on the same HTTPS address for the phone-oriented view. **Remember this private browser for 30 days** or **Remember this private phone for 30 days** may be offered on HTTPS. Only use it on a private device. **Sign out of this browser** is in Security & trust.

   ![Portrait HTTPS sign-in with an empty Access code field](images/lan-sign-in.png)

   *Fresh Chromium client after trusting the disposable example CA. The access code field is blank.*

The observatory computer and client must be on the same trusted network. Keep telescope control off the public internet. Leave port forwarding, UPnP, public reverse proxies and public firewall access disabled for this service.

## Trust the public CA on a client

Verify that the downloaded public certificate's fingerprint matches Settings before enabling trust. The public CA lets the client verify your Asterielle installation. Asterielle cannot tell whether a client has enabled trust and does not modify any device's trust store.

- **Linux and Raspberry Pi.** Open the browser's certificate settings, locate Authorities or custom trusted certificates, and import the verified public CA for website identification. Browser stores can differ from system stores. [Ubuntu trust store guide](https://ubuntu.com/server/docs/how-to/security/install-a-root-ca-certificate-in-the-trust-store/).
- **Android.** Open Security & privacy → More security settings → Encryption & credentials → Install a certificate → CA certificate. Menus vary, and some apps ignore user-installed CAs. [Google certificate guide](https://support.google.com/pixelphone/answer/2844832).
- **iPhone and iPad.** Follow the device's certificate profile installation process and Apple's guidance for enabling SSL/TLS trust in Certificate Trust Settings after verifying the certificate. [Apple certificate trust guide](https://support.apple.com/en-us/102390).
- **Windows.** Install the verified public certificate for Current User under Trusted Root Certification Authorities. Managed computers may restrict trust changes. [Microsoft certificate stores](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/certificate-stores).
- **macOS.** Import the verified public CA into the login keychain and review website trust in Keychain Access. [Apple import guide](https://support.apple.com/guide/keychain-access/kyca2431/mac).

These instructions describe platform trust options. The release qualification does not cover every phone, operating system or browser variation.

## Troubleshoot and renew

- For an HTTPS certificate warning, correct the address or certificate in local Settings, and check the client CA fingerprint and trust. Do not proceed through a warning. HTTPS fails closed rather than falling back to HTTP.
- If the observatory computer's address changes, select the new interface/address and choose **Renew certificate for selected address**. Normal renewal keeps the same CA. Save and restart when the system is idle. Replacing the authority requires every client to verify and trust the replacement.
- Certificate generation, renewal and import require **Local Only** on the observatory computer. If you are signed in remotely, save Local Only for the next safe restart, then open Settings locally. Imported certificates must cover the selected address and match their private key.
- Ordinary access sessions expire and are reset by a restart. A previously remembered HTTPS browser can retain its separate time-limited trust grant. Sign out before handing over a device.
- On retirement, remove the installation's CA from client trust stores. Keep any private profile or key backup secure. The portable distribution does not carry private keys.

## Advanced sharing and recovery

**LAN HTTP (unencrypted)** requires an explicit warning acknowledgement. Authentication remains necessary, but the access code, cookies and telescope requests are exposed to observation or alteration by a network peer. It is a separate choice for a trusted private network, never a fallback for a broken HTTPS connection. **All networks (advanced)** broadens the listening interfaces and requires an additional acknowledgement. `0.0.0.0` identifies a listening bind, not a URL.

For a changed or unavailable interface, start the idle portable server with `./launch --bind 127.0.0.1` for an explicit local-only recovery session. Save the repaired settings and restart with your usual launcher. Backend sites and profiles remain in user data. If your installation uses an existing certificate, import its matching chain and server key from local Settings. The app only offers the public CA for download.

### Source checkout and diagnostics

Source-checkout commands belong to development. See [Build from source](portable-release-build.md). Routine users can use the portable launcher and Settings. The server's optional verbose HTTP diagnostics record request status and the TCP peer. Keep operational logs private. There is no built-in ACME issuer or public hosting option.

[Back to Quick Start](quick-start.md)
