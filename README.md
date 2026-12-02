# 婚庆策划执行平台

策划师、新人、供应商三方协作完成婚礼方案的提案设计、预算审核、流程编排和现场执行调度，确保每个环节按时落地。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/crew_lock.py 班组可兑现排期锁定专用接口（/api/crew-lock，含 /api/crew_lock 别名）
│   ├── app/crew/             班组锁定领域：规则、场景种子、CrewLockService
│   ├── app/services/<key>.py    每个模块独立领域逻辑（vendor_quote / rehearsal_schedule 已接入班组承诺动作）
│   ├── app/services/base.py     共享服务骨架
│   ├── app/store.py          内存数据仓库 + SQLite 持久化（支持多集合原子事务）
│   ├── tests/               班组锁定验收测试（pytest）
│   ├── scripts/crew_scenario_http.py  需求叙事的端到端 HTTP 验收脚本
│   ├── crew_lock_API.md      班组锁定接口与场景说明
│   └── app/seed.py          通用 18 模块示例数据
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台（供应商报价/排期统筹页内嵌班组面板）
│   ├── src/views/CrewLockView.vue      班组可兑现排期锁定控制台（/crew-lock）
│   ├── src/components/CrewEntryPanel.vue 两个业务入口共用的承诺核对面板
│   ├── src/api/crew-lock.ts            班组锁定接口封装
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 婚礼方案 | `proposal` | 方案书 | 婚礼主题、场地类型、宾客规模 |
| 场地面审 | `venue` | 场地记录 | 场地名称、可用档期、容纳人数 |
| 供应商报价 | `vendor_quote` | 报价单 | 供应商名称、服务品类、单价明细 |
| 流程彩排 | `runway` | 彩排记录 | 彩排日期、参与人员、环节时长 |
| 费用管控 | `cost_control` | 支出记录 | 费用项目、预算额度、实际支出 |
| 宾客名册 | `guest_list` | 宾客信息 | 宾客姓名、关系分类、席位安排 |
| 仪式流程 | `ceremony_flow` | 流程环节 | 环节名称、预定时间、负责人选 |
| 餐饮桌次 | `catering` | 宴席方案 | 菜单套餐、桌数安排、忌口清单 |
| 布置工程 | `decoration` | 布置方案 | 设计效果、材料清单、搭建日期 |
| 礼服试穿 | `dress_fitting` | 试穿记录 | 礼服款式、尺码修改、试穿日期 |
| 妆发造型 | `makeup` | 造型方案 | 化妆师、发型设计、试妆日期 |
| 摄影录像 | `photo_video` | 拍摄计划 | 摄影师、拍摄清单、取景地点 |
| 演出节目 | `entertainment` | 节目单 | 节目类型、表演时长、演员名单 |
| 婚车调度 | `transport` | 车辆安排 | 车辆型号、司机安排、接送路线 |
| 应急预案 | `emergency` | 应急方案 | 风险场景、备选方案、联系人 |
| 排期统筹 | `rehearsal_schedule` | 时间节点 | 任务名称、开始时间、截止时间 |
| 合同管理 | `contract` | 服务合同 | 签约方、服务内容、合同金额 |
| 善后收尾 | `post_wedding` | 收尾记录 | 归还事项、结算金额、完成日期 |

## 班组可兑现排期锁定（新增跨模块能力）

供应商报价的布场班组人数可兑现为持久化的「布场人力承诺」，排期统筹确认排期时
按同一项有效承诺的人数/服务时段/现场资质与班组重叠时段产能开具可施工回执，
并覆盖 8→6 更正、A/B 重叠任务、剩余名额对账、实际签到、替班与重复回签、
不足改排与恢复原申请等规则。完整接口与叙事步骤见
[`backend/crew_lock_API.md`](backend/crew_lock_API.md)。

- 前端入口：导航「班组排期锁定」(`/crew-lock`)；`供应商报价` 与 `排期统筹`
  两个模块页内嵌同一数据源的核对面板，刷新后人数、资质、剩余名额一致。
- 后端领域代码：`backend/app/crew/`（规则、种子场景、服务），路由
  `backend/app/routers/crew_lock.py`，前缀 `/api/crew-lock`（`/api/crew_lock` 别名）。
- 验收：`cd backend && .venv/bin/python -m pytest tests/ -q`，
  或启动服务后 `.venv/bin/python scripts/crew_scenario_http.py`。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
