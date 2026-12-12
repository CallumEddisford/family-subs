# Security and privacy

Family Subs is designed for one administrator on a trusted computer or home network. It is not a hardened multi-tenant Internet service.

- The dashboard requires a password, stored as salted PBKDF2-HMAC-SHA256 (600,000 iterations). Session tokens are random; only their hashes are stored. Cookies use HttpOnly and SameSite=Strict, and Secure when the request uses HTTPS.
- First-run setup needs the one-time secret printed by the local launcher. Password recovery requires local filesystem access. Login attempts are rate limited.
- Write endpoints check a custom request header and same-origin Host. The UI has a restrictive content security policy and escapes media metadata.
- Plex/provider credentials and cached dialogue are stored **unencrypted** in the local SQLite database and backups. POSIX permissions restrict access; Windows inherits user ACLs. Run as a dedicated low-privilege user and protect backups.
- The authenticated folder browser lists accessible directory names on the server. Folder checks create and remove temporary files in the selected directory. Both actions require the same authenticated, same-origin protection as settings changes.
- A dashboard administrator can configure executable paths and writable media roots. Treat dashboard access as administrative access to the service account, not a read-only Plex viewer account.
- **Combine files** sends the two selected files to your Family Subs server. The app processes them in memory without saving the inputs, creating a job or contacting a provider. If using a reverse proxy, allow request bodies up to 16 MB and check its buffering and logging settings.
- Translation sends subtitle text to the configured endpoint. Enabled subtitle providers receive search details such as the title, year, IMDb identifier, season and episode, along with their own configured API keys. OpenSubtitles also receives the video hash and optional account credentials. SubDL downloads start anonymously. If authentication is required, Family Subs can retry with your SubDL key on a verified download path at `dl.subdl.com`. SubSource downloads authenticate only to its fixed API host. Plex receives requests on its configured server. Media audio and video stay local. There is no application telemetry.
- Subtitle archives are read in memory with size and member-count limits. Ambiguous SRT selections, unsafe archive paths and unverified download hosts are rejected. No archive files are extracted to disk.
- Provider requests do not automatically follow redirects or inherit proxy settings. Error messages omit upstream bodies and credentials. A provider may still charge for a request whose response is lost before caching.

Do not expose plain HTTP through router port forwarding. Use a trusted VPN, or configure a maintained HTTPS reverse proxy with appropriate network restrictions. Preserve the public Host header. Uvicorn only trusts forwarded headers from loopback by default; do not grant arbitrary clients permission to spoof them. Set any proxy trust deliberately for your deployment.

If reporting a vulnerability, do not put tokens, passwords, media filenames or private logs into a public issue. Use the repository host's private vulnerability reporting when enabled. Otherwise, contact the maintainer privately through the channel where you obtained this source.
