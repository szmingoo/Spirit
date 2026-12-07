Optional local network CA certificates

If your network uses an HTTPS debugging proxy, export its already-trusted root
certificate from your operating system as a PEM-encoded `.crt` file here before
building the backend image. Docker installs these certificates into the system
trust store. Do not add private keys or disable TLS certificate verification.

Machine-specific `.crt` files are ignored by Git. An ordinary network needs no
additional certificate files.
