# Measured benchmark

Platform: macOS-26.5-arm64-arm-64bit-Mach-O; Python 3.14.0.
UTC: 2026-12-15T13:05:43.598287+00:00. 5 sequential samples; 16 MiB/file; 4 concurrent uploads.
All nodes share one computer and disk. Loopback TCP without TLS. These are demonstration measurements, not LAN or production capacity claims.

| Replicas | Upload MiB/s | Download MiB/s | Upload latency s | Download latency s | Concurrent upload MiB/s |
|---|---:|---:|---:|---:|---:|
| 1 | 58.89 | 151.52 | 0.272 | 0.106 | 232.92 |
| 3 | 74.95 | 161.65 | 0.213 | 0.099 | 102.27 |

RF3 / RF1 mean upload latency: 0.79×.

| Recovery measurement | Seconds |
|---|---:|
| failure detection seconds | 3.275 |
| fallback download seconds | 0.095 |
| missing replica recovery seconds | 1.819 |
| rebalance seconds | 2.042 |

Final physical distribution after adding node4 (includes replica copies):

| Node | Objects | Bytes |
|---|---:|---:|
| node1 | 6 | 100663296 |
| node2 | 7 | 117440512 |
| node3 | 8 | 134217728 |
| node4 | 6 | 100663296 |
