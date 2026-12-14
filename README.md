# 会员积分 API · JMeter 性能压测与连接池优化

> 6 档梯度并发 × 2000 个账号参数化 × MySQL 连接池优化前后对比

![JMeter](https://img.shields.io/badge/JMeter-5.6.3-F39C12)
![MySQL](https://img.shields.io/badge/MySQL-8.0.46-4479A1?logo=mysql&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![Benchmark](https://img.shields.io/badge/benchmark-12%20runs-146C43)

**GitHub：** <https://github.com/ting-git055/jmeter-points-performance>

## 一句话结论

在本机实测中，优化前（每个请求新建 MySQL 连接）10 → 100 线程的 TPS 一直停在
**42–46**，平均响应从 **201.5 ms** 涨到 **2174.3 ms**；200 / 300 线程出现
**99.21% / 99.43%** 的错误，TPS 数值只是连接被拒后的快速失败。
换成 **24 个连接的 MySQL 连接池**后，25 并发 TPS 从 **45.4** 提升到 **2194.5**
（约 **48 倍**），平均响应从 **507.9 ms** 降到 **10.4 ms**；200 并发从 99.21% 错误
变为 **0% 错误、1132 TPS**。300 并发仍有 **66.07%** 错误，系统极限在 200–300 并发
之间。

> 被测服务是性能测试用可运行版本（非生产系统），所有结果均来自本仓库在本文环境下
> 的真实执行；结果文件见 [results/](results/)。

## 项目背景

这是一个针对“会员积分系统”登录与积分查询接口的性能测试项目：

* 用 JMeter 参数化 2000 个账号，模拟“登录 → 查询积分”的真实用户链路；
* 设计 6 档梯度并发，观察吞吐、响应时间与错误率随并发的拐点；
* 对比“每请求新建 MySQL 连接”与“连接池复用”两组配置（主对比监听队列固定 128）；
  另做一组监听队列 5 的补充实验；
* 通过 JTL 原始采样、错误样本与响应时间分析定位瓶颈，再复测验证优化效果。

被测服务为 Python 标准库 HTTP 服务 + MySQL 8.0，接口与数据规模是性能测试场景的
可运行重建版本；功能缺陷开关全部关闭，本次压测聚焦 `POST /api/login` 和
`GET /api/points` 两个读接口。

## 系统与压测架构

```mermaid
flowchart LR
    J[JMeter 5.6.3<br/>6 档并发 + CSV 参数化] -->|HTTP / JSON| S[会员积分 API<br/>Python ThreadingHTTPServer]
    S -->|每请求新建连接 / 连接池 24| D[(MySQL 8.0<br/>2001 条会员数据)]
    J -->|JTL + JMeter 日志| A[analyze.py<br/>TPS / 平均 / P90 / 错误率]
    S -->|应用日志| A
    A --> R[perf_summary.json / .csv]
    A --> C[comparison charts]
```

| 组件 | 说明 |
|---|---|
| 被测服务 | `sut/app.py`，Python 3.11 标准库 + PyMySQL |
| 数据库 | MySQL 8.0.46，本机 3307 端口；1 个管理员 + 2000 个测试账号 |
| 中间件 | `ThreadingHTTPServer`；模式由 `SUT_MODE` 控制 |
| 压测工具 | Apache JMeter 5.6.3（非 GUI） |
| 账号参数化 | `jmeter/accounts.csv`，2000 行，`shareMode=all`、循环复用 |
| 结果分析 | `scripts/analyze.py`（JTL 解析）、`scripts/make_charts.py` |

### 两组配置

| 配置 | MySQL 连接方式 | HTTP 监听队列 |
|---|---|---|
| baseline（优化前） | 每个请求新建连接，请求结束关闭 | 128 |
| optimized（优化后） | 启动时预热 24 个连接、循环复用（`queue.Queue(maxsize=24)`） | 128 |

> 主对比把监听队列固定为 128，**只改变连接方式**，避免监听队列本身的差异掩盖连接池
> 的影响。监听队列默认值 5 的补充实验见
> [附录：监听队列默认 5 的影响](#附录监听队列默认-5-的影响)。

## 压测设计

| 参数 | 取值 |
|---|---|
| 并发线程数 | 10、25、50、100、200、300 |
| 加压时间 | 5 s（线性启动） |
| 持续时长 | 30 s |
| 账号数 | 2000 个（CSV 参数化） |
| 单次迭代 | 1 次登录 + 1 次积分查询（2 个 HTTP 请求） |
| 结果断言 | 响应体包含 `"code": 0` |
| 隔离策略 | 每一档开始前重启 SUT；JMeter JTL 每次删除后重新写入 |
| 统计口径 | TPS = 两个接口请求总数 / 实际压测时长；平均 / P90 / P95 / P99 基于所有请求 |

**有效吞吐口径：** 错误率超过 5% 的档位，TPS 不作为业务吞吐能力（可能是连接被拒后的
快速失败）。这些点保留在完整数据与错误率图中，但不会画进 TPS / 延迟曲线。

## 实测环境

| 项目 | 配置 |
|---|---|
| 测试机 | 13th Gen Intel Core i5-13500H（12 核 16 线程） |
| 内存 | 15.7 GB |
| 操作系统 | Windows 11 家庭版 中文版（10.0.26200） |
| Python | 3.11.8 |
| MySQL | 8.0.46（本机 3307；2001 个会员） |
| JMeter | 5.6.3（非 GUI） |
| Java | 21.0.11 LTS |
| 压测网络 | 127.0.0.1（压测机与被测服务同机） |
| 实测时间 | 2026-12-14 22:57 – 23:04（UTC+8） |

> 测试机与被测服务同机，CPU、内存和数据库共享；结果是该场景、该环境下的相对对比，
> 不是生产容量承诺。原始 JTL 与日志体积超过 100 MB，未入库；运行
> `scripts/run_benchmark.py` 可重新生成。

## 实测结果

完整逐档数据：[`results/perf_summary.csv`](results/perf_summary.csv) ·
[`results/perf_summary.json`](results/perf_summary.json) ·
执行清单：[`results/run_manifest.json`](results/run_manifest.json)。

### 优化前（每请求新建 MySQL 连接）

| 并发 | 请求数 | TPS | 平均响应 | P90 | P95 | 错误率 |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1373 | 45.9 | 201.5 ms | 280.0 ms | 307.4 ms | 0.00% |
| 25 | 1357 | 45.4 | 507.9 ms | 728.4 ms | 798.8 ms | 0.00% |
| 50 | 1303 | 43.4 | 1060.1 ms | 1558.4 ms | 1799.6 ms | 0.00% |
| 100 | 1279 | 42.4 | 2174.3 ms | 2981.0 ms | 3901.8 ms | 0.00% |
| 200 | 145043 | 4489.5* | 37.4 ms | 1.0 ms | 1.0 ms | 99.21% |
| 300 | 169890 | 5210.4* | 31.9 ms | 2.0 ms | 2.0 ms | 99.43% |

`*` 200 / 300 并发下 99% 以上的请求在连接阶段被拒绝（Connection refused），TPS 是
失败响应的速度，不是业务吞吐。

### 优化后（连接池 24）

| 并发 | 请求数 | TPS | 平均响应 | P90 | P95 | 错误率 |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 68266 | 2290.3 | 3.9 ms | 6.0 ms | 6.0 ms | 0.00% |
| 25 | 65411 | 2194.5 | 10.4 ms | 15.0 ms | 17.0 ms | 0.00% |
| 50 | 62928 | 2116.6 | 21.7 ms | 32.0 ms | 37.0 ms | 0.00% |
| 100 | 46001 | 1549.4 | 59.4 ms | 107.0 ms | 138.0 ms | 0.00% |
| 200 | 33560 | 1132.0 | 163.6 ms | 282.0 ms | 354.0 ms | 0.00% |
| 300 | 74399 | 2514.2* | 106.8 ms | 253.0 ms | 360.0 ms | 66.07% |

`*` 300 并发下出现 Connection refused 和少量 500 错误；TPS 同样不能作为有效业务吞吐。

### 优化前后对比

| 并发 | 优化前 TPS | 优化后 TPS | TPS 提升 | 优化前平均响应 | 优化后平均响应 | 错误率变化 |
|---:|---:|---:|---:|---:|---:|---|
| 10 | 45.9 | 2290.3 | ×49.9 | 201.5 ms | 3.9 ms | 0.00% → 0.00% |
| 25 | 45.4 | 2194.5 | ×48.3 | 507.9 ms | 10.4 ms | 0.00% → 0.00% |
| 50 | 43.4 | 2116.6 | ×48.8 | 1060.1 ms | 21.7 ms | 0.00% → 0.00% |
| 100 | 42.4 | 1549.4 | ×36.5 | 2174.3 ms | 59.4 ms | 0.00% → 0.00% |
| 200 | —* | 1132.0 | — | — | 163.6 ms | 99.21% → 0.00% |

![性能对比图](results/charts/performance_overview.png)

> 图中错误率超过 5% 的档位不绘制 TPS / 响应时间曲线；完整数据见 CSV / JSON。

### 关键观察

* **优化前吞吐被建连速度锁死。** 10 → 100 并发，TPS 基本停在 42–46；平均响应从
  201.5 ms 线性涨到 2174.3 ms。100 并发 ÷ 2.174 s ≈ 46 请求/秒，与实测 42.4 TPS
  接近，说明系统已饱和，增加线程只是把请求排进更长的队列。
* **200 / 300 并发的“高 TPS”是假象。** 99% 以上请求在连接阶段被拒，响应极快
  （P90 1–2 ms），但业务没有成功处理请求。
* **连接池带来数量级提升。** 25 并发 TPS 45.4 → 2194.5（约 48 倍），平均响应
  507.9 ms → 10.4 ms；200 并发从 99.21% 错误降到 0%，1132 TPS。
* **300 并发仍是上限。** 优化后 300 并发仍有 66.07% 错误，并出现少量 500；说明
  单机、单进程、单 MySQL 实例下，200–300 并发是该环境的极限区间。

## 瓶颈定位与优化

### 证据

1. **吞吐平台与响应时间线性上升。** 优化前 10 → 100 并发，TPS 从 45.9 到 42.4
   基本不变，平均响应从 201.5 ms 涨到 2174.3 ms；增加并发没有增加吞吐。
2. **200 / 300 并发错误样本。** JTL 中主要为
   `Connect to 127.0.0.1:18080 ... failed: Connection refused`，以及由登录失败
   引发的 `"code": 0` 断言失败。
3. **代码路径。** 优化前每个请求都执行 `new MySQL connection`，请求结束时关闭；
   单次登录 + 积分查询要建立多次连接。MySQL 的建连速率成为吞吐上限，线程堆高
   后监听队列溢出，连接被拒。
4. **Little's Law 粗验。** 100 并发时 100 线程 ÷ 2.174 s ≈ 46 请求/秒，和实测
   42.4 TPS 处于同一量级，符合“饱和后排队变长”的表现。

### 优化实现

* **连接池：** 启动时预热 24 个 MySQL 连接（`queue.Queue(maxsize=24)`），请求从池中
  取出、用完放回；连接失效时重建。
* **监听队列：** 优化版同时将 `ThreadingHTTPServer.request_queue_size` 设为 128
  （补充实验见附录）。
* **公平对比：** 主对比把 baseline 的监听队列也固定为 128，只改变连接方式。
* **执行方式：** 每档开始前重启 SUT，清理连接池、监听队列与 TIME_WAIT 残留；
  每个 JTL 重新写入，避免追加污染。

### 复盘

* 先找“吞吐平台”，再看响应时间与错误率，比只看最高 TPS 更有价值。
* “TPS 突然变高 + 延迟突然变低”通常是快速失败，必须先看错误率再判断吞吐。
* 连接池不是万能的：300 并发仍然超过当前实现的处理极限，需要进一步做多进程部署、
  MySQL 连接数与监听队列评估，或引入异步 IO / 连接池上限治理。
* 同机压测会争抢 CPU / 内存，结果只适合同环境横向对比，不应外推为生产容量。

## 附录：监听队列默认 5 的影响

为了隔离连接池，主对比把监听队列固定为 128。但 Python `ThreadingHTTPServer` 的
`request_queue_size` 默认是 5；用 baseline（每请求新建连接）再跑一组默认队列 5，
可以观察到队列本身的影响：

| 并发 | 请求数 | TPS | 平均响应 | 错误率 |
|---:|---:|---:|---:|---:|
| 10 | 1421 | 47.5 | 194.7 ms | 0.00% |
| 25 | 1373 | 45.8 | 503.0 ms | 0.00% |
| 50 | 13520 | 450.3* | 101.1 ms | 90.49% |
| 100 | 178605 | 5925.8* | 11.9 ms | 99.44% |
| 200 | 194990 | 6470.1* | 11.4 ms | 99.54% |
| 300 | 68153 | 2280.7* | 31.4 ms | 98.97% |

`*` 大量 Connection refused，TPS 不代表有效吞吐。该组结果对应
`SUT_MODE=baseline` + `LISTEN_BACKLOG=5`；10 / 25 并发与主对比基本一致，
说明队列问题从 50 并发开始暴露。数据文件：
[`results/appendix_backlog5_summary.json`](results/appendix_backlog5_summary.json)。

> 这组实验说明：只看连接池不够，监听队列太小也会在高并发下直接拒绝连接。主对比中把
> 队列固定为 128，是为了先把“连接池”这个变量单独测清楚；两项配置一起上线时，才能
> 覆盖更完整的并发场景。

## 复现

### 依赖

* Python 3.11+
* MySQL 8（本仓库默认 `127.0.0.1:3307`、用户 `root`、空密码、库 `vip_member`；
  可用 `DB_HOST` / `DB_PORT` / `DB_USER` / `DB_PASSWORD` / `DB_NAME` 覆盖）
* Apache JMeter 5.6.x、Java 17+（本次使用 5.6.3 + Java 21）

```bash
python -m pip install -r requirements.txt
```

### 1. 初始化数据库与账号

```bash
python db/init_db.py
```

会创建会员表、写入 2001 条会员（1 个管理员 + 2000 个测试账号）并生成
`jmeter/accounts.csv`。

### 2. 执行 12 组压测

```bash
python scripts/run_benchmark.py --jmeter-home /path/to/apache-jmeter-5.6.3
```

Windows 示例：

```powershell
python scripts/run_benchmark.py --jmeter-home "D:/dsh_lab/apache-jmeter-5.6.3"
```

脚本会依次启动 baseline、optimized 两组各 6 个档位，每档前重启 SUT，生成
`results/jtl/` 与 `results/logs/`（均为 gitignored，JTL 单文件可达几十 MB）。

### 3. 汇总结果与生成图表

```bash
python scripts/analyze.py
python scripts/make_charts.py
```

### 4. 可选：复现监听队列 5 的补充实验

```powershell
$env:LISTEN_BACKLOG = "5"
python scripts/run_benchmark.py --jmeter-home "D:/dsh_lab/apache-jmeter-5.6.3" --modes baseline --results-dir results/backlog5
```

## 相关文档

* [测试计划](docs/测试计划.md)
* [完整性能测试报告](docs/性能测试报告.md)
* [逐档结果 CSV](results/perf_summary.csv)
* [逐档结果 JSON](results/perf_summary.json)
* [执行清单](results/run_manifest.json)

## 目录结构

```text
.
├── sut/                       # 被测服务（baseline / optimized）
│   ├── app.py
│   └── config.json
├── db/
│   └── init_db.py             # 建库、造数、生成 2000 行账号 CSV
├── jmeter/
│   ├── points-api.jmx         # 6 档压测脚本（属性化线程 / 时长 / CSV）
│   └── accounts.csv
├── scripts/
│   ├── run_benchmark.py       # 12 组压测编排（每档重启 SUT）
│   ├── analyze.py             # JTL → perf_summary.json / csv
│   └── make_charts.py         # 对比图表
├── results/
│   ├── perf_summary.json
│   ├── perf_summary.csv
│   ├── run_manifest.json
│   ├── appendix_backlog5_summary.json
│   └── charts/
├── docs/
│   ├── 测试计划.md
│   └── 性能测试报告.md
├── requirements.txt
└── README.md
```

## 项目亮点

* **压测设计：** 6 档梯度并发、2000 个账号 CSV 参数化、30s 持续、每档重启 SUT，
  并明确区分“有效吞吐”和“连接被拒导致的假高 TPS”。
* **瓶颈定位：** 用吞吐平台、响应时间、Little's Law、JTL 错误样本和代码路径，定位到
  每请求新建 MySQL 连接的建连瓶颈。
* **优化闭环：** 实现连接池 24 + 监听队列 128，前后复测对比；补充实验单独验证监听
  队列 5 → 128 的影响。
* **结果可复现：** 一键执行、JTL 汇总脚本、CSV/JSON 原始数据、对比图表与完整报告。
* **分析意识：** 主动指出同机压测、单 MySQL 实例、30s 短时压测和 300 并发残余错误
  的边界，不把局部结果外推为生产容量。

## 已知限制

* 压测机与被测服务同机，CPU、内存、网络与 MySQL 共享，结果不是生产容量。
* 30 秒/档为短时压测，不是长时间稳定性（Soak）或分布式压测。
* 只覆盖登录 + 积分查询两个读接口；消费、退款、兑换等写接口未纳入本轮。
* MySQL 为单机默认配置，未做连接池外的数据库参数调优；300 并发仍有 66.07% 错误。
* 原始 JTL / JMeter 日志体积大，未纳入版本库；已在 `results/` 保留汇总结果、
  运行清单与图表，运行 `scripts/run_benchmark.py` 可重新生成。
* 被测服务与数据是性能测试用版本，不代表真实生产系统或真实用户数据。

## License

MIT © 2026 Zhao Jiating
