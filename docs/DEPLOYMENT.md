# Running and deploying Linkroom

## Configuration

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | Public HTTP(S) origin used in returned short links. Omit paths and query strings. An international domain is stored in its punycode form. Short-link URLs on this site are rejected as destinations, so links can't loop. |
| `DATABASE_PATH` | `data/linkroom.sqlite3` in Python, `/data/linkroom.sqlite3` in containers | SQLite file. Its parent must be writable so SQLite can create its WAL and shared-memory files. |
| `TEAM_API_KEY` | Empty | When set, every stats request requires an exact `X-Team-Key` value. Creation and redirects remain available. |

Docker Compose reads an optional local `.env` file. Copy `.env.example` to `.env` if you need overrides. The plain Python launcher reads shell environment variables. Set the key in your shell or secret manager, keep it out of URLs, and use HTTPS on a shared deployment.

The default Compose port is bound to loopback. Localhost links open on the same machine. External deployment also needs a reachable host, a public origin and appropriate TLS/proxy configuration.

## Docker persistence test

Run from the repository root on a machine with Docker Compose and Python 3.11+:

```sh
docker compose up -d --build --wait
python scripts/demo.py --base-url http://127.0.0.1:8000 --receipt receipt.json
docker compose down
docker compose up -d --wait
python scripts/demo.py --base-url http://127.0.0.1:8000 --verify receipt.json
```

The image runs under UID 10001 and uses a writable data directory. The same Docker image is loaded into the Kubernetes cluster below.

The commands use `127.0.0.1` because on Windows `localhost` resolves to IPv6 first, which adds about 2 seconds to each scripted request. Use `docker compose down -v` to delete the volume and start with an empty database.

## Kubernetes on a local kind cluster

Prerequisites are a running Docker engine, kind, kubectl, and a cluster with a default StorageClass. The kind default configuration supplies a local storage provisioner. Stop the Compose service before port-forwarding to the same host port.

```sh
docker build -t linkroom:local .
kind create cluster --name linkroom
kind load docker-image linkroom:local --name linkroom
kubectl --context kind-linkroom apply -k deploy/k8s
kubectl --context kind-linkroom -n linkroom rollout status deployment/linkroom --timeout=180s
kubectl --context kind-linkroom -n linkroom port-forward service/linkroom 8000:80
```

Leave the port-forward running and open http://localhost:8000. In a second terminal, create a record and capture its expected state:

```sh
python scripts/demo.py --base-url http://127.0.0.1:8000 --receipt kind-receipt.json
kubectl --context kind-linkroom -n linkroom rollout restart deployment/linkroom
kubectl --context kind-linkroom -n linkroom rollout status deployment/linkroom --timeout=180s
```

When the old pod exits, restart the port-forward from the first terminal. Then verify:

```sh
python scripts/demo.py --base-url http://127.0.0.1:8000 --verify kind-receipt.json
```

| Object | Configuration |
| --- | --- |
| Deployment | One replica, `Recreate` strategy, unprivileged container, read-only root filesystem, resource requests and limits |
| Service | `ClusterIP`, port 80 to container port 8000 |
| PersistentVolumeClaim | 1 GiB, `ReadWriteOnce`, mounted at `/data` |
| Health checks | Liveness checks the process. Readiness queries the links table. |
| Optional Secret | `linkroom-team` in namespace `linkroom`, with key `api-key`. Restart the Deployment after adding or rotating it. |

### Team key on Kubernetes

```sh
kubectl --context kind-linkroom -n linkroom create secret generic linkroom-team --from-literal=api-key=<your-key>
kubectl --context kind-linkroom -n linkroom rollout restart deployment/linkroom
```

The dashboard asks for the key the first time someone opens insights. Scripts send it in the `X-Team-Key` header. `scripts/demo.py` sends it automatically when the `TEAM_API_KEY` environment variable is set.

### Clean up

```sh
kind delete cluster --name linkroom
```

### Troubleshooting

If a pod stays pending, inspect `kubectl --context kind-linkroom -n linkroom describe pvc linkroom-data` and `kubectl --context kind-linkroom get storageclass`. If it cannot pull the image, confirm it was built and loaded into this named cluster using the same tag. A pod replacement retains its volume. Deleting the kind cluster discards its local data.

## Continuous integration

The GitHub Actions workflow runs on pushes, pull requests and manual dispatches. It runs the API suite on Python 3.11 and 3.12, the live HTTP walkthrough, Chromium tests at two widths, and a separate Docker Compose and kind deployment job. The deployment job recreates the Compose container and the Kubernetes pod and checks saved receipts. It uses an isolated runner and ephemeral cluster.
