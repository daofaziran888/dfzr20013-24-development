# 班组可兑现排期锁定（Crew Realizable Schedule Lock）

供应商报价里的“布场班组报价”过去无法兑现到实际排期。本特性在现有
FastAPI + Vue 3 工作台之上新增一个跨模块领域：供应商用**布场人力承诺**
确认能到场的搭建人数；排期统筹在“确认排期”时核对同一项有效承诺的
人数 / 服务时段 / 现场资质，并按班组重叠时段产能开具**可施工回执**、
生成排期锁定；现场侧保留实际签到、支持只补未施工工位的替班与幂等回签；
班组不足时申请可恢复并改排新窗口。

所有数据保存在 SQLite（`modules` 表中的 `crew_*` 集合，单事务跨集合写入），
刷新页面或重启服务后，供应商报价入口与排期统筹入口读到的班组人数、资质、
剩余名额完全一致。

## 入口

- 前端专用控制台：导航「班组排期锁定」→ `/crew-lock`
  （`frontend/src/views/CrewLockView.vue`），包含承诺更正、A/B 申请确认、
  对账看板、签到/替班/回签台账。
- 供应商报价页 `/vendor_quote` 内嵌「供应商报价入口」面板
  （`frontend/src/components/CrewEntryPanel.vue`），可直接录入/更正承诺人数。
- 排期统筹页 `/rehearsal_schedule` 内嵌「排期统筹入口」面板，可逐笔核对/确认/恢复。
- 原有通用动作接口也已打通（带参 `values`）：
  - `POST /api/vendor_quote/4/actions` `{"action":"更正人力承诺","values":{"headcount":6}}`
  - `POST /api/rehearsal_schedule/5/actions` `{"action":"确认排期"}`
    （种子节点 4/5 分别通过 `crew_application_code=APP-A/APP-B` 关联）

## 数据模型（持久化集合）

| 集合 | 含义 | 关键内容 |
| --- | --- | --- |
| `crew_teams` | 班组与报价快照 | 编号、供应商、来源报价单、**报价班组人数**、报价服务时段、现场资质、报价名册 |
| `crew_commitments` | 布场人力承诺版本 | 版本号、**能到场人数**、服务时段、资质、到场名单、状态 `有效/已更正/已撤回`、来源报价引用 |
| `crew_applications` | 布置任务排期申请（A/B/C…） | 编号、任务名、窗口、需求人数/资质、状态、绑定承诺与锁定、可施工回执、原窗口、事件流 |
| `crew_locks` | 排期锁定与工位台账 | 锁定人数、窗口、绑定承诺三元组快照、`slots` 工位（计划/实际/状态） |
| `crew_checkins` | 签到流水 | `签到/替班/回签`、人员、工位、替代对象、时间、幂等标记 |

状态流转：

```text
申请：待回执 ──确认通过──▶ 可施工（开具可施工回执 + 锁定）──首次签到──▶ 已开工
          │                         ▲
          └──确认产能/一致性不通过──▶ 不足改排 ──恢复原申请──▶ 待回执
                                  └──安排新窗口──▶ 重新核对（通过则可施工）
承诺：有效 ──更正（8→6）──▶ 旧承诺「已更正」(保留全部使用记录)；新承诺 v2「有效」
```

## HTTP 接口

前缀：`/api/crew-lock`（下划线别名 `/api/crew_lock` 同构；两者与通用资源路由
`/api/{module}` 共存且优先匹配）。业务规则不满足时返回 HTTP 200 与
`{"ok": false, "message": "...", ...}`，与平台既有动作回执约定一致；
资源不存在的 GET 返回 404。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /state` | 两个入口共用的完整快照（含 reconciliation） |
| `GET /reconciliation?team_id=` | 对账：`can_start` / `reschedulable` / `old_commitments.actual_users` / `remaining_slots` / 三元组一致性 |
| `POST /reset` | 恢复内置 A/B 叙事场景（验收/演示可重复执行） |
| `GET /teams` / `POST /teams` | 班组报价快照登记 |
| `GET /commitments?team_id=&status=` | 承诺版本列表 |
| `POST /commitments` | 录入/确认人力承诺（`team_id, headcount, window_start?, window_end?, qualifications?, member_ids?`） |
| `POST /commitments/{id}/correct` | **更正到场人数（8→6）**：旧承诺置已更正并保留，生成下一版有效承诺 |
| `POST /commitments/{id}/withdraw` | 撤回承诺（存在生效锁定时拒绝） |
| `GET /applications?team_id=&status=` | 申请列表 |
| `POST /applications` | 提交布置申请（两个任务可同时提交，事务串行化） |
| `GET /applications/{code或id}` | 申请详情 + 签到流水 |
| `POST /applications/{code}/check` | 只核对不落锁：重叠产能、资质、时段一致性预检 |
| `POST /applications/{code}/confirm` | **排期统筹确认排期**：校验同一项有效承诺 + 重叠产能，通过则建锁定、开回执；不通过置「不足改排」 |
| `POST /applications/{code}/restore` | 班组不足后**恢复原申请**（保留原窗口） |
| `POST /applications/{code}/reschedule` | **安排新施工窗口**（`window_start,window_end,reason,auto_confirm`），默认随即重新确认 |
| `POST /applications/{code}/start` | 标记开工 |
| `GET /locks` / `GET /checkins?application_id=` | 锁定与签到查询 |
| `POST /applications/{code}/checkin` | 实际签到；同一人重复签到幂等，不重复占人力 |
| `POST /applications/{code}/resign` | 重复回签：只留痕，按已有工位记录，不新增占用（工位满员也可回签） |
| `POST /applications/{code}/substitute` | 替班：`target_slot_no` 或 `target_member_id` + `substitute{member_id,name,qualifications}`；目标工位已实际签到/开工则拒绝 |

时间格式支持 `YYYY-MM-DD HH:MM`、`YYYY-MM-DDTHH:MM`、`YYYY-MM-DD`；
时段按半开区间 `[start, end)` 比较，**端点相接不算重叠**，
因此不重叠时段可复用同一批人。

## 内置叙事场景（随库种子初始化）

- 班组 `CREW-HJ-01` 宏匠布场一班，来自报价单 `VEND-20261205-01`
  （`vendor_quote` id=4）：报价 **8 人**、服务时段
  `2026-12-05 08:00~18:00`、资质 `高空作业证/低压电工证`，名册 W01–W08。
- 旧承诺 `CMT-HJ01-V1`（v1，8 人，有效）。
- 任务 A `APP-A` 主仪式厅搭建 `08:00~14:00` 需 6 人（关联
  `rehearsal_schedule` id=4 / `REHE-A`）。
- 任务 B `APP-B` 迎宾区布置 `10:00~16:00` 需 6 人（关联
  `rehearsal_schedule` id=5 / `REHE-B`）。A/B 在 `10:00~14:00` 重叠，
  两份申请初始均为「待回执」。
- 已开工的 `APP-C`（2026-12-01 预搭建）锁定在旧承诺 C1 下 4 个工位，
  W01/W02/W03 已实际签到，工位 4（W04）尚未施工。

推荐验收顺序（与需求叙述一致）：

1. 对 `APP-C` 做重复回签（占用不变）、把 W04 替班给 W09（补空位）、
   尝试替班已签到的 W01（被拒绝，实际签到保留）。
2. A 尚无回执时，`POST /commitments/1/correct {"headcount":6}`
   → C1 已更正并保留用人记录，`CMT-HJ01-V2`（6 人）成为唯一有效承诺。
3. `POST /applications/APP-B/confirm` → 成功，回执 `SG-APP-B-*`，重叠窗口锁定 6 人。
4. `POST /applications/APP-A/confirm` → 失败：
   `重叠时段已锁定 6 人，本任务还需 6 人，合计 12 人，超过承诺能到场的 6 人`，
   A 置「不足改排」且无回执。
5. `GET /reconciliation`：`can_start` 含 APP-B；`reschedulable` 仅 APP-A；
   `old_commitments[C1].actual_users` 为 W01/W02/W03 签到 + W09 替班；
   B 窗口剩余名额 0。
6. `POST /applications/APP-A/restore` 恢复原申请；再
   `POST /applications/APP-A/reschedule` 改到 `16:00~18:00`
   （与 B 的 `10:00~16:00` 端点相接、不重叠，且在承诺时段内）→ A 取得回执。

## 验证

```bash
cd backend
.venv/bin/python -m pytest tests/ -q          # 7 个验收测试（含完整叙事/回归）
./run.sh &                                     # 启动 :8000
.venv/bin/python scripts/crew_scenario_http.py http://127.0.0.1:8000
```

`scripts/crew_scenario_http.py` 仅用标准库，会先 reset 场景再执行 18 项核对，
任一断言失败以非零码退出。前端 `cd frontend && npm run build`
（含 `vue-tsc` 严格类型检查）通过；Playwright 浏览器冒烟覆盖了
`/crew-lock`、`/vendor_quote`、`/rehearsal_schedule` 三个页面的完整交互。
