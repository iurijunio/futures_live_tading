# Local NATS

This config starts a local NATS server with JetStream enabled. The `nats-server` binary is a native
executable and is not committed to this repository. Install it from the GitHub releases page and
put it on your `PATH`: <https://github.com/nats-io/nats-server/releases>.

Run from the repository root so the relative store path resolves under `var/`:

```sh
nats-server -c infra/nats/nats.conf
```

The client port is `4222` and the monitoring port is `8222`, both bound to `127.0.0.1`. JetStream
writes its state to `var/nats/jetstream`, which is git-ignored. Delete `var/` to reset local state.
