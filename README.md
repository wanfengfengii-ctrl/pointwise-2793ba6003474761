# 溪桥口述史馆听册服务

采访档案提供带采样参数的原录。编辑员按样本帧选段，校样员逐段核对字节和出处，发行员发布听册。访客可跳段领取。交班员用实交原执核对缺段并固定结件。

## 运行

需要 Python 3.11 和标准库。以下命令在项目根目录运行。

```sh
python3 -B check_project.py
python3 -B -m publication.http demo
python3 -B -m publication.http init ./listening-data
python3 -B -m publication.http import-sample ./listening-data
python3 -B -m publication.http serve ./listening-data --port 8031
```

`demo` 在独立临时目录中启动环回 HTTP，展示旧版 `01 02 03` 和新版 `04 02 05` 的分段原执与固定结件。`import-sample` 只补登记缺失的样例原录。`sample.json` 同时给出演示所用的两个编排。已有原录及其样本参数保持原值。重复 `init` 保留已有档案、发行、交付和结件。`serve` 默认监听 `127.0.0.1:8031`，进程重新打开同一目录即可续办。

## 一班工作

1. 编辑员登记采访原录，取得回执和半开采样范围。
2. 编辑员提交版号及段位所选的原录区间，取得固定版件。
3. 校样员按版号与段位试听，提交该版全部验收段位。
4. 发行员选定校样通过的首版，得到发行原执。
5. 访客按听册号开会话，取得会话采用的版号和可领段位。
6. 访客可跳段领取。失答后可重投原号或查询其状态，已交的段保持原字节、版源和首执。
7. 发行员提交段位序列相同的勘误。当前版会话未领齐期间可待核，现行查询和新开会话仍取旧版。待处理交付领齐后，发行员可用原号推进。确认事务同时更新现行版和勘误结果。确认后开始开的会话取得新版，与确认交叠且已取得旧版的开会话可继续使用所取版件。
8. 交班员按会话核对，缺段时取得缺段清单，领齐时按段位签发。可在勘误或重开后按件号读回签发当时的各条实交。
9. 两名访客分别领了同一版的互补段位时，交班员可按合领号登记，待双方同意且两段实领不重叠、合起来覆盖全版，签一份合领件。合领的撤回与签发互斥，交付端掌撤回裁决、签发为截止点，详见 `JOINT.md`。

采样位置以帧为单位。帧宽为声道数乘每声道样本字节数。采样率 `rate` 为每秒帧数，`channels` 是声道数，`sample_width` 是每声道样本字节数。参数须为正整数，原录须非空且字节长度整除帧宽。`0 <= start < end <= N` 时切取 `[start × 帧宽,end × 帧宽)`，其中 `N` 是总帧数。两字节帧 `1011 2021 3031` 的 `[1,3)` 得到 `20213031`，出处仍是第 1 至第 3 帧的半开区间。服务直接复制录音字节，使用整数坐标，无时间换算或转码。段位是互异非负整数。传入顺序不改变段位绑定，读取版件和结件时按段位递增输出。

## HTTP 接口

POST 请求体为 JSON 对象，GET 使用查询参数。`data` 在所有 JSON 接口中用十六进制字符串传输。`origin` 含 `source_id`、`start`、`end`、`format` 和 `unit`，单位为 `frame`。表中字段为必填参数。

| 方法与路径 | 输入字段 | 结果 |
| --- | --- | --- |
| POST `/intake` | `source_id`, `data`, `format`（含 `rate`, `channels`, `sample_width`） | 原录号、登记原执和 `sample_range` |
| GET `/source` | `source_id` | 原录数据、采样参数和 `sample_range` |
| POST `/proof` | `edition_id`, `slots`（每项含 `slot`, `source_id`, `start`, `end`） | 冻结版及按段位排列的 `segments` |
| GET `/edition` | `edition_id` | 冻结版的完整段位清单 |
| GET `/audition` | `edition_id`, `slot` | 该段试听数据和出处 |
| POST `/approve` | `edition_id`, `slots`（该版的全部段位整数） | 保存该版校样确认 |
| POST `/publish` | `book_id`, `edition_id` | 听册首版及发行原执 |
| GET `/current` | `book_id` | `release` 为最后确认记录，未发行时为 `null` |
| POST `/correct` | `book_id`, `edition_id`, `request_id` | `pending` 或 `effective`，生效时附确认原执 |
| GET `/correction` | `request_id` | 已登记勘误的待核状态或固定生效结果 |
| POST `/open` | `book_id`, `session_id` | 会话号、听册号、取到的版号和应交段位 |
| POST `/claim` | `session_id`, `slot`, `request_id` | `delivered` 含数据、实际版号、出处和首执，或 `pending` |
| GET `/claim-status` | `request_id` | 查询绑定及结果，不推进领取 |
| GET `/deliveries` | `session_id` | 当前会话正式实交清单，按段位排序 |
| POST `/seal` | `session_id`, `request_id` | `missing` 含排序缺段，或 `sealed` 含 `packet_id` 和逐段 `lines` |
| GET `/read` | `packet_id` | 固定结件原件 |

例如登记三帧样本可向 `/intake` 提交 `{"source_id":"short","data":"010203","format":{"rate":8000,"channels":1,"sample_width":1}}`，随后向 `/proof` 提交 `{"edition_id":"short-v1","slots":[{"slot":0,"source_id":"short","start":1,"end":3}]}`。试听第 0 段应得到 `0203`。

正式结果返回 `200`。`pending` 和 `missing` 返回 `202`，无正式首执或结件号。错误响应含 `error`，非法字段、采样范围或段位返回 `400`，未知对象返回 `404`，已有标识改绑、未确认校样及同听册已有另一待核勘误返回 `409`。同一请求号按业务接口分别绑定。结件请求号不得改绑会话，缺段时可按原号继续核对。一个会话签发过后沿用其固定件号。重复领同一段也沿用首次正式交付的原执。

档案库保存原录、版件和校样，发行库保存现行及勘误，交付库保存会话及实交，结件库保存固定结果。各库由服务打开原路径恢复。正式交付提交后才发回包，交班从交付端读取同一份应交及实交快照。普通回归覆盖切片、反序编排、版号校样、失答与绑定后续办、勘误确认的恢复、缺段和旧件读回。
