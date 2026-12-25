# Measured results / результаты стенда

Every row below is the median across all successful repetitions; ranges retain the minimum and maximum. Missing samples are not estimates. Query quantiles apply to individual operations, not batch durations. Read the limitations in ../README.md.

| Tracks | Workload | Workers/delay ms | Language | n | work ms (min…max) | process wall ms | CPU ms | peak KiB | p95 µs |
|---:|:---|:---|:---|---:|---:|---:|---:|---:|---:|
|10000|hash|1/0|go|3|270.06 (266.23…282.37)|280.65|267.27|8696|—|
|10000|hash|1/0|python|3|276.43 (276.19…285.71)|490.55|386.41|21340|—|
|10000|hash|1/0|rust|3|272.06 (267.64…408.99)|282.78|264.20|6740|—|
|10000|upload|1/0|go|3|475.17 (470.45…791.52)|487.21|433.90|8704|475117|
|10000|upload|1/0|python|3|531.06 (472.57…807.66)|741.20|517.68|21624|523642|
|10000|upload|1/0|rust|3|450.69 (439.67…536.39)|461.23|383.77|6944|449957|
|10000|upload|2/0|go|3|715.38 (591.28…881.18)|727.81|1203.58|8860|715173|
|10000|upload|2/0|python|3|616.61 (581.76…725.64)|846.20|949.04|21752|609003|
|10000|upload|2/0|rust|3|1040.67 (656.82…1064.61)|1051.75|1509.33|6960|1040172|
