# In-Cluster Checks

[![CI](https://github.com/RedHatInsights/incluster-checks/workflows/CI/badge.svg)](https://github.com/RedHatInsights/incluster-checks/actions)
[![License: 3-Clause BSD](https://img.shields.io/badge/License-BSD%203--Clause-blue.svg)](https://opensource.org/license/bsd-3-clause)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)

A generic framework for running health validation rules directly on OpenShift cluster nodes using `oc debug`.

## Key Advantages

- **Direct node access** - Rules run directly on cluster nodes via `oc debug`
- **Fast execution** - Parallel rule execution across multiple nodes
- **Relevant rules execution** - Only relevant rules run based on prerequisite checks
- **Easy debugging** - Full visibility into commands executed for each rule

<br>
Originally developed as part of Red Hat's Pendrive project, this framework has been extracted as open-source to benefit the broader OpenShift community.

Rules are organized by topic into domains (hardware, network, linux, storage).

## Installation

**Prerequisites:**
- Python >= 3.12
- pip (Python package installer)
- A process/thread limit of at least 2048 for the run (the Podman default `--pids-limit`).
  See [Process and thread limit](#process-and-thread-limit).

### Connected Environment

**Install the framework:**
```bash
pip install in-cluster-checks
```

Or if `pip` is not found, use:
```bash
python3 -m pip install in-cluster-checks
```

### Disconnected Environment

For environments without internet access:

1. **Download the package** on a connected machine:
   ```bash
   pip download in-cluster-checks --dest ./packages
   # Or: python3 -m pip download in-cluster-checks --dest ./packages
   ```

2. **Transfer the packages** to the disconnected environment

   Copy the entire `./packages` directory to the disconnected machine. You can place it anywhere, but note the location for the next step.

3. **Install from local packages**:
   ```bash
   # If packages are in the current directory:
   pip install --no-index --find-links=./packages in-cluster-checks

   # Or specify the full path to where you copied them:
   pip install --no-index --find-links=/path/to/packages in-cluster-checks

   # Using python3 -m pip:
   # python3 -m pip install --no-index --find-links=./packages in-cluster-checks
   ```

## Running in-cluster-checks

### Cluster Login
Ensure you're logged into your OpenShift cluster.

You can login by one of the following options:

#### Login with Username and Password:

Use the cluster API URL and your credentials.

```bash
oc login https://api.your-cluster.com:6443
```
#### Login Using a Kubeconfig File:

If you already have a kubeconfig file with credentials:
```bash
export KUBECONFIG=/path/to/kubeconfig
```

### Usage Examples
You can run in-cluster-checks with the following options:

```bash
# Run all checks. Use --output to save run results to ./cluster-checks.json
in-cluster-checks --output ./cluster-checks.json

# Run a specific rule (disables secret filtering)
in-cluster-checks --debug-rule "check_disk_usage"

# Run with debug logging
in-cluster-checks --log-level DEBUG

# Specify namespace for debug pods (default: default)
in-cluster-checks --namespace openshift-debug
```

To see all available options, run:
```bash
in-cluster-checks --help
```


**Notes:** 
- When using `--namespace`, ensure you have permissions to create debug pods in the specified namespace.

### Process and thread limit

A run starts many `oc` processes in parallel and needs a limit of at least **2048 processes/threads**.
in-cluster-checks sets `GOMAXPROCS=4` for these `oc` processes during the run. If `GOMAXPROCS` is
already set in your environment, that value is kept, and a high value (or `off`) makes the run need
far more than 2048; leave it unset.

Default limits:

| Where the run starts | Limit that applies | Default |
|---|---|---|
| Podman container (root, or rootless with cgroup v2 such as RHEL 9) | container `pids.max` (`--pids-limit`) | 2048 |
| Rootless Podman with cgroup v1 (RHEL 8 default) | `--pids-limit` is ignored; the user's `ulimit -u` applies | half of `kernel.threads-max` (scales with RAM, usually tens of thousands or more) |
| Directly on a host (pip install) | the user's `ulimit -u` and the user's systemd slice `TasksMax` | half of `kernel.threads-max`, and a share of it for `TasksMax` |
| Pod on OpenShift | kubelet `podPidsLimit` (for the whole pod) | 4096 |

`ulimit -u` and `TasksMax` count every process and thread of the user on the host, and concurrent runs
in the same container share its limit, so each concurrent run needs its own share.

#### How a low limit shows up

The run continues and exits with the usual code, but some results are missing:

- **Log:** `WARNING ... Could not start a new thread (can't start new thread); continuing with N thread(s).`
  The run uses fewer parallel threads, so it is slower.
- **JSON:** results of the affected nodes have:
  ```json
  "status": "skip",
  "message": "Unexpected error (details in the .json file)",
  "problem_type": "NOT_PERFORMED",
  "exception": "... BlockingIOError: [Errno 11] Resource temporarily unavailable"
  ```
  The rule's overall `status` can still be `pass` when other nodes passed, so check the node results.
  An `oc` process that cannot start its own threads fails with `runtime/cgo: pthread_create failed:
  Resource temporarily unavailable` and `SIGABRT`.
- If not even one thread can be started, the run fails with `RuntimeError: can't start new thread`.

To search the output:

```bash
grep -c -E "Errno 11|Resource temporarily unavailable|pthread_create failed|can't start new thread" cluster-checks.json
```

#### Check and raise the limit

**Podman container (cgroup v2):**

```bash
podman info --format 'cgroups={{.Host.CgroupsVersion}} rootless={{.Host.Security.Rootless}}'
# Limit and how often it was reached, while the container runs (replace <container>):
podman exec <container> cat /sys/fs/cgroup/pids.max /sys/fs/cgroup/pids.events
```

A `max` count above 0 in `pids.events` means the limit was reached. Raise it with `--pids-limit`
on `podman run` (for example `--pids-limit=4096`), or set `pids_limit` in `containers.conf`.

**Rootless Podman with cgroup v1 (RHEL 8):** `--pids-limit` is ignored (Podman prints a warning).
The limit is `ulimit -u` of the user:

```bash
podman run --rm --entrypoint sh <image> -c 'ulimit -u'   # limit inside the container
ps -L -u "$(id -u)" --no-headers | wc -l                 # threads the user already runs on the host
```

Raise it with `--ulimit nproc=4096:4096` on `podman run`. This works only up to the user's hard limit
(`ulimit -Hu`); above it, see the next item.

**Directly on a host:**

```bash
ulimit -u; ulimit -Hu                                  # soft and hard limit
systemctl show "user-$(id -u).slice" -p TasksMax       # systemd limit for the user
ps -L -u "$(id -u)" --no-headers | wc -l               # threads the user already runs
```

- Raise the soft limit for the current shell, up to the hard limit: `ulimit -u 4096`.
- Above the hard limit (requires root): create `/etc/security/limits.d/90-nproc.conf` with
  `<user> soft nproc 4096` and `<user> hard nproc 4096`, then log in again.
- If `TasksMax` is the lower one (requires root): `systemctl set-property user-<uid>.slice TasksMax=8192`.

A cgroup limit logs `fork rejected by pids controller` in `dmesg`; `ulimit -u` logs nothing.

**Pod on OpenShift:** the default `podPidsLimit` is 4096. Check it on the node that ran the pod:

```bash
oc debug node/<node-name> -- chroot /host grep -i podPidsLimit /etc/kubernetes/kubelet.conf
```

If it was lowered below 2048, raise it with a `KubeletConfig` (`spec.kubeletConfig.podPidsLimit`) for the
machine config pool. WARNING: the Machine Config Operator applies it by draining and rebooting the nodes of
the pool one by one; plan a maintenance window, and preview with `oc apply --dry-run=server -f <file>`.




## Contributing

Contributions are welcome! Please see our [CONTRIBUTING.md](CONTRIBUTING.md) for detailed guidelines on how to:
- Set up your development environment
- Add new rules and domains
- Write tests
- Submit pull requests

## Related Projects

- **Pendrive**: Red Hat's on-premise Insights validation tool (internal)
- **OpenShift**: Container orchestration platform

## Acknowledgments

This framework was extracted from Red Hat's Pendrive project. The core validation infrastructure is generic and contains no confidential logic, making it suitable for open-source release to benefit the wider OpenShift community.

## License
The 3-Clause BSD License

See [LICENSE](LICENSE) for full text.