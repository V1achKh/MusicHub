# Measured results / результаты стенда

Every row below is the median across all successful repetitions; ranges retain the minimum and maximum. Missing samples are not estimates. Query quantiles apply to individual operations, not batch durations. Read the limitations in ../README.md.

| Tracks | Workload | Workers/delay ms | Language | n | work ms (min…max) | process wall ms | CPU ms | peak KiB | p95 µs |
|---:|:---|:---|:---|---:|---:|---:|---:|---:|---:|
|10000|hash|1/0|go|3|217.36 (208.71…252.69)|222.82|228.32|6228|—|
|10000|hash|1/0|python|3|259.13 (194.53…328.83)|374.75|369.46|16404|—|
|10000|hash|1/0|rust|3|240.58 (211.02…275.83)|247.06|246.06|4260|—|
|10000|upload|1/0|go|3|312.16 (299.97…337.71)|318.41|323.43|6464|312104|
|10000|upload|1/0|python|3|341.02 (287.60…626.00)|413.66|400.05|16624|335041|
|10000|upload|1/0|rust|3|310.90 (306.32…736.13)|316.23|312.33|4344|310574|
|10000|upload|2/0|go|3|900.83 (263.60…919.62)|924.44|1570.57|6584|900772|
|10000|upload|2/0|python|3|534.33 (282.67…1809.78)|613.17|1110.79|16788|531978|
|10000|upload|2/0|rust|3|1334.37 (279.34…2990.41)|1341.26|2563.37|4372|1333711|
