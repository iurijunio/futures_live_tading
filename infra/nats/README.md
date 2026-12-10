# Local NATS

This config starts a local NATS server with JetStream enabled. The `nats-server` binary is a native
executable and is not committed to this repository.

On Linux (x86-64), install a pinned release and put the binary on your `PATH`:

```sh
VERSION=v2.15.3
curl -fsSLO "https://github.com/nats-io/nats-server/releases/download/${VERSION}/nats-server-${VERSION}-linux-amd64.tar.gz"
tar -xzf "nats-server-${VERSION}-linux-amd64.tar.gz"
sudo install -m 755 "nats-server-${VERSION}-linux-amd64/nats-server" /usr/local/bin/nats-server
nats-server --version
```

Run from the repository root so the relative store path resolves under `var/`:

```sh
nats-server -c infra/nats/nats.conf
```

The client port is `4222` and the monitoring port is `8222`, both bound to `127.0.0.1`. JetStream
writes its state to `var/nats/jetstream`, which is git-ignored. Delete `var/` to reset local state.
