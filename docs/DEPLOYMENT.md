# Running and deploying Linkroom

## Configuration

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | Public HTTP(S) origin used in returned short links. Omit paths and query strings. |
| `DATABASE_PATH` | `data/linkroom.sqlite3` in Python, `/data/linkroom.sqlite3` in containers | SQLite file. Its parent must be writable so SQLite can create its WAL and shared-memory files. |
| `TEAM_API_KEY` | Empty | When set, every stats request requires an exact `X-Team-Key` value. Creation and redirects remain available. |

Docker Compose reads an optional local `.env` file. Copy `.env.example` to `.env` if you need overrides. The plain Python launcher reads shell environment variables. Set the key in your shell or secret manager, keep it out of URLs, and use HTTPS on a shared deployment.

The default Compose port is bound to loopback. Localhost links open on the same machine. External deployment also needs a reachable host, a public origin and appropriate TLS/proxy configuration.

## Docker persistence test

Run from the repository root on a machine with Docker Compose and Python 3.11+:

```sh
docker compose up -d --build --wait
python scripts/demo.py --base-url http://localhost:8000 --receipt receipt.json
docker compose down
docker compose up -d --wait
python scripts/demo.py --base-url http://localhost:8000 --verify receipt.json
```

The image runs under UID 10001 and uses a writable data directory. The same Docker image is loaded into the Kubernetes cluster below.

## Kubernetes on a local kind cluster

Prerequisites are a running Docker engine, kind, kubectl, and a cluster with a default StorageClass. The kind default configuration supplies a local storage provisioner. Stop the Compose service before port-forwarding to the same host port.

```sh
docker build -t linkroom:local .
kind create cluster --name linkroom-demo
kind load docker-image linkroom:local --name linkroom-demo
kubectl --context kind-linkroom-demo apply -k deploy/k8s
kubectl --context kind-linkroom-demo -n linkroom rollout status deployment/linkroom --timeout=180s
kubectl --context kind-linkroom-demo -n linkroom port-forward service/linkroom 8000:80
```

Leave the port-forward running and open http://localhost:8000. In a second terminal, create a record and capture its expected state:

```sh
python scripts/demo.py --base-url http://localhost:8000 --receipt kind-receipt.json
kubectl --context kind-linkroom-demo -n linkroom rollout restart deployment/linkroom
kubectl --context kind-linkroom-demo -n linkroom rollout status deployment/linkroom --timeout=180s
```

When the old pod exits, restart the port-forward from the first terminal. Then verify:

```sh
python scripts/demo.py --base-url http://localhost:8000 --verify kind-receipt.json
```

| Object | Configuration |
| --- | --- |
| Deployment | One replica, `Recreate` strategy, unprivileged container, read-only root filesystem, resource requests and limits |
| Service | `ClusterIP`, port 80 to container port 8000 |
| PersistentVolumeClaim | 1 GiB, `ReadWriteOnce`, mounted at `/data` |
| Health checks | Liveness checks the process. Readiness queries the links table. |
| Optional Secret | `linkroom-team` in namespace `linkroom`, with key `api-key`. Restart the Deployment after adding or rotating it. |

If a pod stays pending, inspect `kubectl --context kind-linkroom-demo -n linkroom describe pvc linkroom-data` and `kubectl --context kind-linkroom-demo get storageclass`. If it cannot pull the image, confirm it was built and loaded into this named cluster using the same tag. A pod replacement retains its volume. Deleting the kind cluster discards its local data.

## Continuous integration

The GitHub Actions workflow runs on pushes, pull requests and manual dispatches. It runs the API suite on Python 3.11 and 3.12, the live HTTP walkthrough, Chromium tests at two widths, then a separate Docker/Compose and kind deployment job. The deployment job recreates the Compose container and the Kubernetes pod and checks saved receipts. It uses an isolated runner and ephemeral cluster.
