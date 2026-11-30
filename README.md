# Shareboard

Copy text and images between your devices through a web page on your home server.
Python 3.8+ standard library only.

## Run

    python3 server.py

Then open `http://<server-ip>:8765` on any device.
Options: `--host`, `--port`, `--data`.

## HTTPS

    ./make-cert.sh
    systemctl --user restart shareboard   # or restart server.py

The app then serves only HTTPS, at `https://<hostname>.local:8765`. Each device
needs to trust the new certificate authority once. Download it from
`https://<hostname>.local:8765/ca.crt` (accept the warning this first time), check
that its SHA-256 fingerprint matches what the script printed, then:

- **iPhone/iPad:** open it in Safari, install the profile in Settings, then enable
  it under General > About > Certificate Trust Settings.
- **Android:** Settings > search "CA certificate" > install the file.
- **Windows:** open the file > Install Certificate > Local Machine > place it in
  "Trusted Root Certification Authorities".
- **macOS:** add it to Keychain Access, open it and set Trust to "Always Trust".
- **Firefox:** Settings > Certificates > View Certificates > Authorities > Import.
- **Linux (Chrome):** Settings > Manage certificates > Authorities > Import.

Run `./make-cert.sh` again to renew (every two years) and restart. Devices don't
need changes. If the server's name or IP addresses change, delete `data/tls/` and
repeat all the steps. Keep `data/tls/ca.key` private.

## Run at boot

    mkdir -p ~/.config/systemd/user
    cp shareboard.service ~/.config/systemd/user/
    systemctl --user daemon-reload
    systemctl --user enable --now shareboard
    loginctl enable-linger "$USER"   # keep it running when logged out

The service file expects the project at `~/github/shareboard`.

## Notes

- There is no password. Anyone who can reach the port can read, change and
  delete what's shared, so don't expose it to the internet or share secrets on untrusted networks.
- Without a certificate, traffic is plain HTTP.
- There is one shared text box. It saves as you type and the server pushes
  changes to other open pages immediately (Server-Sent Events). If two devices edit at once, the last save wins.
- The text is kept in `data/shared.txt`.
- Paste an image anywhere on the page to share it. PNG, JPEG, GIF and WebP up to
  20 MB, at most 50 images, kept in `data/images/`.
- Browsers only allow one-click image copying over HTTPS (or on `localhost`). Over
  plain HTTP the Copy button opens the image so you can right-click or long-press it.
