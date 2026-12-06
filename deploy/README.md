# Running the selector inside Prometheus

The paper first measures the codecs offline, on a sample of series. This folder takes the per-chunk XOR2/ALP selector into a real Prometheus server. The selector lives in a fork of Prometheus v3.16.0 (branch `alp-selector`), which is a separate repository. The fork adds:

- the `EncALP` chunk encoding;
- the selector, which runs on level 1 compactions behind `--enable-feature=alp-selector`;
- the `prometheus_tsdb_alp_selector_*` metrics;
- three tools: `rwreplay`, `alpreplay` and `alprewrite`.

Nothing here changes the production server. The data comes from closed TSDB blocks, which are copied read-only from production and measured on a separate development VM.

## The development VM (`terraform/`)

Terraform creates one Ubuntu 24.04 VM on the lab's OpenStack. It reads the credentials from the `OS_*` variables of an OpenStack RC file. The key pair, network and security groups must already exist in the project. `variables.tf` has the defaults.

```bash
source <project>-openrc.sh
terraform -chdir=deploy/terraform init
terraform -chdir=deploy/terraform plan -var flavor_name=general.xlarge -out tfplan
terraform -chdir=deploy/terraform apply tfplan
```

The VM used in the paper has 8 vCPUs, 16 GB of RAM and a 20 GB disk.

## The servers on the VM (`dev/`)

`dev/push.sh` builds the fork and the tools for linux/amd64. It copies them to `/opt/poi` on the VM with the configs, and then runs `dev/setup.sh` there. `setup.sh` downloads the official 2.45.0 and 3.16.0 releases, checks their SHA-256 sums and installs four systemd services. The `FORK` variable points to the fork's checkout.

```bash
deploy/dev/push.sh <VM address>
```

| Port | Service | Binary | Head chunks |
|------|---------|--------|-------------|
| 9090 | `prometheus-v245` (A) | official 2.45.0, the version in production | XOR |
| 9091 | `prometheus-v316` (B) | official 3.16.0 | XOR2 |
| 9092 | `prometheus-alp` (C) | the fork, with `--enable-feature=alp-selector` | XOR2, then the selector |
| 9093 | `prometheus-monitor` | official 3.16.0 | scrapes A, B and C |

All four listen on 127.0.0.1 only. The servers scrape no targets: data reaches them by remote write (`rwreplay`) or as copied blocks. The monitor keeps the CPU, memory and selector metrics of A, B and C apart from the data under comparison.

## Measuring a production block

A closed block from production is the best data source. It holds every series, with the bytes that production actually stores. The steps:

1. Copy one closed block with `rsync` from the production data directory. Production only serves the read. If the VM has no route to production, the copy goes through a machine that reaches both.
2. Run `alprewrite` on the VM. It rewrites the block four times. Each rewrite goes through the same compactor code, so the differences come from the encodings alone.
   - `control`: the chunks copied as they are.
   - `xor2`: each XOR chunk re-encoded as XOR2 with the same boundaries. This is what 3.16 with XOR2 head chunks stores for the same samples.
   - `xor2-alp`: the XOR2 chunks through the selector.
   - `xor-alp`: the original XOR chunks through the selector.
3. Check the report. The tool reads each rewrite next to the original and stops if any series, chunk boundary or sample differs. It reports chunk counts and bytes per encoding, the size of the chunk files, the index and the whole block, and the selector time. It also writes the bytes per metric name to `per-metric.csv`.

```bash
/opt/poi/bin/alprewrite -block /opt/poi/prod-blocks/<block ULID> -out /opt/poi/alprewrite
```

## Read time and query latency (`dev/measure/`)

Two more tools measured the read cost in Section 5 of the paper. Both ran on the VM with the dev services stopped, on block `01M8HHM92ZZARYN0ZBTGVMWCWW`.

- `promql_latency.py` is the exact script behind the latency table. Three servers of the same fork binary each serve one variant of the block (`control`, `xor2`, `xor2-alp`) on 127.0.0.1:9301 to 9303. The script runs every rule expression as a 6 h range query in random windows and random variant order, warm and cold (it drops the page cache with `sudo` before each cold query), and hashes each answer. Its input `rules.txt` holds the production rule expressions, so it stays out of git with `prod/`.
- `readprof.go` reads every sample of a block through `tsdb.NewBlockChunkQuerier`, like the full read of `alprewrite`, and reports time, allocations and encoding switches. Build it as a `main` package against the fork. The paper uses its default mode and `-perenc` (one iterator per encoding). The `-alpcopy` mode needs a copy of the fork's `tsdb/chunkenc` in a local `alpfast` package, which is not kept here; remove that mode to build without it.

## Files kept out of the repository

`prod/` holds the configuration, targets and rules read from the production API. It has internal host names, so it stays out of git, together with the build output in `dev/dist/` and the Terraform state.
