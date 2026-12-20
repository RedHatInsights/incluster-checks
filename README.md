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
- A process/thread limit of at least 2048 for the run.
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

A run needs a limit of at least **2048 processes/threads**. It peaks at roughly 450–550, so up to 3 runs fit
in a limit of 2048 when started in the same container; separate containers each have their own limit. In a
container, the limit is the container's `--pids-limit`; directly on a host, the user's `ulimit -u`; on
OpenShift, the node's `podPidsLimit`.

To check the limit:

```bash
# Inside the container (cgroup v2)
cat /sys/fs/cgroup/pids.max

# Directly on a host, or rootless Podman on cgroup v1
ulimit -u

# OpenShift (replace <node-name> with a node name)
oc debug node/<node-name> -- chroot /host grep -i podPidsLimit /etc/kubernetes/kubelet.conf
```

If the limit is reached, the run continues with partial results and exits with the usual code:

- The log has a `Partial results` warning after the results summary, and the run ends with
  `Checks completed with partial results` instead of `Checks completed successfully`. From Pendrive, the
  warning is in `pendrive.log`.
- In the JSON, affected node results have `"status": "skip"`, and their `exception` contains
  `[Errno 11] Resource temporarily unavailable`, `can't start new thread` or `pthread_create failed`. Other
  affected results keep their status, but it may be based on incomplete data (e.g. a FAIL because a command
  could not start); their `rule_log` has `A process or thread could not be created for: <command>` or the
  data collector's error.

If not even one thread can be started, the run fails with `RuntimeError: can't start new thread` and exits
with code 1.

If the limit is lower than 2048, set it to 2048, for example with `--pids-limit=2048` on `podman run`. With
rootless Podman on cgroup v1 (RHEL 8), `--pids-limit` is ignored and the user's `ulimit -u` applies instead;
if it is lower than 2048, it can only be raised by root in `/etc/security/limits.d`. Other environments, such
as Docker, CI runners, systemd services or Kubernetes, have their own limits; make sure the run has at least
2048 processes/threads available.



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