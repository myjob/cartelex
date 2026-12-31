 `2026-12-04


# Runbook: catching SSD write spikes on job-dev

Dec 4, 2026 · @Craft

## What detects what

`smartd` alone cannot detect a write peak: [its NVMe directives](https://man.archlinux.org/man/extra/smartmontools/smartd.conf.5.en) include none for Data Units Written or write rate. This runbook pairs it with a small watcher that runs every 5 minutes on job-dev, the machine with two M.2 SSDs.

|   |   |   |
|---|---|---|
|Signal|Detected by|Default trigger|
|Drive critical warning, new error log entries|smartd|any|
|Drive temperature|smartd|80 °C (logged from 70 °C)|
|Write burst, per drive|watcher|over 50 MB/s averaged since the last run (15 GB in 5 min)|
|Sustained writing, per drive|watcher|over 5 MB/s averaged across 1 h (18 GB)|
|Log flood, e.g. a faulty GPU driver|watcher|over 600 journal lines per minute|

The log check matters because a flooding driver can stay well below both write thresholds. Spikes shorter than 5 minutes are averaged over the interval.

## 1. Install and take a baseline

Run everything on job-dev. `--no-install-recommends` avoids pulling in a mail server.

```bash
hostname                      # expect: job-dev
sudo apt update
sudo apt install --no-install-recommends smartmontools libnotify-bin sysstat iotop-c jq
smartctl --version | head -1
sudo smartctl --scan
ls -l /dev/disk/by-id/ | grep nvme
for d in /dev/nvme0 /dev/nvme1; do echo "== $d"; sudo smartctl -i -H -A $d; done
```

Both drives should report `PASSED`. Note each serial number, `Data Units Written` and `Percentage Used`. One data unit is 512,000 bytes. `nvme0` and `nvme1` can swap between boots, so identify drives by serial.

## 2. Configure alerts and smartd

One alert script serves both smartd and the watcher. It writes to the journal at critical priority and raises a desktop notification.

```bash
sudo tee /usr/local/sbin/storage-alert >/dev/null <<'EOF'
#!/bin/sh
# Called by nvme-write-watch (message as $1) and by smartd (-M exec, SMARTD_* variables).
msg=${1:-${SMARTD_MESSAGE:-storage alert}}
logger -t storage-alert -p daemon.crit -- "$msg"
for u in $(loginctl list-users --no-legend | awk '{print $2}'); do
  systemd-run --quiet --collect --user --machine="$u@.host" \
    notify-send -u critical "Storage alert" "$msg" 2>/dev/null || true
done
EOF
sudo chmod 755 /usr/local/sbin/storage-alert
```

Replace the active smartd configuration. This version monitors NVMe drives only, so add lines for any SATA disks.

```bash
sudo cp /etc/smartd.conf /etc/smartd.conf.orig
sudo tee /etc/smartd.conf >/dev/null <<'EOF'
# health, error log, temperature (log at 70 C, alert at 80 C)
DEVICESCAN -d nvme -H -l error -W 0,70,80 -m root -M exec /usr/local/sbin/storage-alert
EOF
echo 'smartd_opts="--interval=600"' | sudo tee -a /etc/default/smartmontools
sudo systemctl enable smartmontools
sudo systemctl restart smartmontools
journalctl -u smartmontools -b -n 30 --no-pager
```

The log should show both NVMe drives added to monitoring. smartd then checks them every 10 minutes.

## 3. Install the write watcher

The watcher reads each drive's `Data Units Written` through `smartctl`, compares it with earlier samples, and counts journal lines. When a limit is crossed it adds the five busiest writing processes, sampled over 10 seconds. The same alert repeats at most once an hour.

```bash
sudo tee /usr/local/sbin/nvme-write-watch >/dev/null <<'EOF'
#!/usr/bin/env python3
"""Alert on NVMe write peaks and journal floods. Run as root from a systemd timer."""
import collections, glob, json, os, re, subprocess, time

env = os.environ.get
STATE = env("STATE_FILE", "/var/lib/nvme-write-watch/state.json")
ALERT = env("ALERT_CMD", "/usr/local/sbin/storage-alert")
BURST = float(env("BURST_MBPS", "50"))          # average since previous run
SUSTAINED = float(env("SUSTAINED_MBPS", "5"))   # average over WINDOW
WINDOW = int(env("WINDOW_SEC", "3600"))
LINES = float(env("JOURNAL_LINES_PER_MIN", "600"))
COOLDOWN = int(env("COOLDOWN_SEC", "3600"))
UNIT = 512_000  # one NVMe "data unit" = 1000 x 512 bytes


def drives():
    for path in sorted(glob.glob(env("NVME_GLOB", "/sys/class/nvme/nvme*"))):
        dev = "/dev/" + os.path.basename(path)
        out = subprocess.run(["smartctl", "-j", "-i", "-A", dev],
                             capture_output=True, text=True).stdout
        try:
            d = json.loads(out)
            yield (dev, d["serial_number"],
                   d["nvme_smart_health_information_log"]["data_units_written"])
        except (ValueError, KeyError):
            print(f"{dev}: no SMART data from smartctl", flush=True)


def journal_talkers(since, until):
    cmd = ["journalctl", "-q", "-o", "json", "--output-fields=SYSLOG_IDENTIFIER",
           f"--since=@{int(since)}", f"--until=@{int(until)}"]
    count = collections.Counter()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as p:
        for line in p.stdout:
            try:
                count[str(json.loads(line).get("SYSLOG_IDENTIFIER", "?"))] += 1
            except ValueError:
                pass
    return count


def proc_writes():
    result = {}
    for d in glob.glob("/proc/[0-9]*"):
        try:
            with open(d + "/io") as f:
                n = int(re.search(r"^write_bytes: (\d+)", f.read(), re.M)[1])
            with open(d + "/comm") as f:
                result[d[6:]] = (f.read().strip(), n)
        except (OSError, TypeError):
            continue
    return result


def top_writers(seconds=10):
    a = proc_writes()
    time.sleep(seconds)
    b = proc_writes()
    rows = sorted(((n - a[p][1], c, p) for p, (c, n) in b.items() if p in a), reverse=True)
    return ", ".join(f"{c}[{p}] {delta / seconds / 1e6:.1f} MB/s"
                     for delta, c, p in rows[:5] if delta > 0) or "none seen in 10 s"


def main():
    try:
        with open(STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    history = state.setdefault("drives", {})
    sent = state.setdefault("alerted", {})
    now = time.time()
    alerts = []

    for dev, serial, units in drives():
        h = history.get(serial, [])
        if h and (units < h[-1][1] or now <= h[-1][0]):
            h = []
        if h:
            t, u = h[-1]
            rate = (units - u) * UNIT / (now - t) / 1e6
            print(f"{dev} {serial}: {rate:.2f} MB/s over {now - t:.0f} s, "
                  f"lifetime {units * UNIT / 1e12:.2f} TB", flush=True)
            if rate > BURST:
                alerts.append((f"burst-{serial}", f"{dev} ({serial}) write burst {rate:.0f} MB/s"))
        h.append([now, units])
        while len(h) > 1 and now - h[1][0] >= WINDOW:
            h.pop(0)
        t, u = h[0]
        if now - t >= WINDOW:
            avg = (units - u) * UNIT / (now - t) / 1e6
            if avg > SUSTAINED:
                alerts.append((f"sustained-{serial}",
                               f"{dev} ({serial}) sustained writes {avg:.1f} MB/s over {(now - t) / 60:.0f} min"))
        history[serial] = h

    last = state.get("last_run")
    with open("/proc/uptime") as f:
        booted = now - float(f.read().split()[0])
    if last and booted < last < now:  # skip the first run after a boot
        talkers = journal_talkers(last, now)
        per_min = sum(talkers.values()) / ((now - last) / 60)
        print(f"journal: {per_min:.0f} lines/min", flush=True)
        if per_min > LINES:
            top = ", ".join(f"{k} {v}" for k, v in talkers.most_common(3))
            alerts.append(("journal", f"journal flood {per_min:.0f} lines/min (top: {top})"))
    state["last_run"] = now

    due = [(k, m) for k, m in alerts if now - sent.get(k, 0) >= COOLDOWN]
    if due:
        msg = "; ".join(m for _, m in due) + " | top writers: " + top_writers()
        print("ALERT: " + msg, flush=True)
        subprocess.run([ALERT, msg], check=True)
        sent.update({k: now for k, _ in due})

    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE + ".tmp", "w") as f:
        json.dump(state, f)
    os.replace(STATE + ".tmp", STATE)


if __name__ == "__main__":
    main()
EOF
sudo chmod 755 /usr/local/sbin/nvme-write-watch
```

Add the service and timer:

```bash
sudo tee /etc/systemd/system/nvme-write-watch.service >/dev/null <<'EOF'
[Unit]
Description=NVMe write peak and journal flood check

[Service]
Type=oneshot
EnvironmentFile=-/etc/default/nvme-write-watch
StateDirectory=nvme-write-watch
ExecStart=/usr/local/sbin/nvme-write-watch
EOF

sudo tee /etc/systemd/system/nvme-write-watch.timer >/dev/null <<'EOF'
[Unit]
Description=Run nvme-write-watch every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
AccuracySec=10s

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now nvme-write-watch.timer
sudo systemctl start nvme-write-watch.service
systemctl list-timers nvme-write-watch.timer --no-pager
journalctl -u nvme-write-watch -n 20 --no-pager
```

The first run only stores a sample. Rates appear from the second run on, and the 1-hour check starts after an hour of samples.

## 4. Test the three alert paths

**smartd:** `-M test` sends one test alert per drive at startup.

```bash
sudo sed -i 's/-m root -M exec/-m root -M test -M exec/' /etc/smartd.conf
sudo systemctl restart smartmontools
sleep 5; journalctl -t storage-alert -n 5 --no-pager
sudo sed -i 's/ -M test//' /etc/smartd.conf
sudo systemctl restart smartmontools
```

**Write burst:** this writes 8 GiB. It trips the 50 MB/s limit if it finishes within about 2.5 minutes. Your home directory needs that much free space on an NVMe drive.

```bash
sudo systemctl start nvme-write-watch
dd if=/dev/urandom of="$HOME/write-test.bin" bs=1M count=8192 oflag=direct status=progress
sudo systemctl start nvme-write-watch
rm "$HOME/write-test.bin"
journalctl -t storage-alert -n 3 --no-pager
```

**Log flood:**

```bash
sudo systemctl start nvme-write-watch
seq 20000 | logger -t floodtest
sleep 15
sudo systemctl start nvme-write-watch
journalctl -t storage-alert -n 3 --no-pager
```

Each path should produce a `storage-alert` line and a desktop notification. A repeat of the same test within an hour stays silent.

## 5. When an alert fires

1. Read the alert. It names the drive or the noisiest log source, plus the top writing processes.
    
    ```bash
    journalctl -t storage-alert --since -1d --no-pager
    ```
    
2. Find who is writing now.
    
    ```bash
    sudo iotop -oPa            # accumulated per process, q to quit
    sudo pidstat -d 5 6        # six samples of 5 s
    ```
    
3. Find who is logging.
    
    ```bash
    journalctl --since -10min -o json --output-fields=SYSLOG_IDENTIFIER \
      | jq -r .SYSLOG_IDENTIFIER | sort | uniq -c | sort -rn | head
    journalctl --disk-usage
    sudo du -xsh /var/log/* | sort -h | tail
    ```
    
4. If the source is `kernel`, check the GPU and PCIe.
    
    ```bash
    journalctl -k --since -1h -g 'NVRM|Xid|nvidia|AER|pcieport' --no-pager | tail -n 40
    nvidia-smi
    cat /proc/driver/nvidia/version
    dkms status
    ```
    

|   |   |   |
|---|---|---|
|Finding|Likely cause|Action|
|Repeating `NVRM` or `Xid` lines|GPU driver or GPU fault|save `sudo nvidia-bug-report.sh`, reboot, then change driver version if it returns|
|Repeating `AER` or `pcieport` lines|PCIe link errors from some device|match the PCI address with `lspci -nn`|
|`jbd2` or `kworker` on top|flushing on behalf of another process|read the accumulated list in `iotop`|
|`systemd-journal` and `rsyslogd` on top|log flood|fix the source from step 3|

To limit how much disk the journal can occupy during a flood, cap its size. This does not slow the writes, and `/var/log/syslog` and `kern.log` grow separately.

```bash
sudo mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=2G\n' | sudo tee /etc/systemd/journald.conf.d/size.conf
sudo systemctl restart systemd-journald
```

## 6. Tune after one week

The default limits are starting points, not measurements of job-dev. List the highest values seen, then set limits above your normal workload. Model downloads, backups and image builds can legitimately exceed them.

```bash
journalctl -u nvme-write-watch --since -7d -o cat | grep 'MB/s' | sort -k3 -gr | head
journalctl -u nvme-write-watch --since -7d -o cat | grep '^journal:' | sort -k2 -gr | head

sudo tee /etc/default/nvme-write-watch >/dev/null <<'EOF'
BURST_MBPS=50
SUSTAINED_MBPS=5
JOURNAL_LINES_PER_MIN=600
EOF
```

Changes apply at the next run.

## Remove

```bash
sudo systemctl disable --now nvme-write-watch.timer
sudo rm /etc/systemd/system/nvme-write-watch.{service,timer} /usr/local/sbin/nvme-write-watch
sudo rm -rf /var/lib/nvme-write-watch /etc/default/nvme-write-watch
sudo cp /etc/smartd.conf.orig /etc/smartd.conf
sudo rm /usr/local/sbin/storage-alert
sudo systemctl restart smartmontools
sudo systemctl daemon-reload
```

The watcher was tested with simulated drives and journal output, not on job-dev. smartd, the systemd units and the notifications are untested until you run section 4.