<template>
  <section class="page crew-page" data-testid="crew-view" data-module="crew_lock">
    <header class="page-head">
      <div>
        <h2>班组可兑现排期锁定</h2>
        <p class="page-desc">
          把供应商报价里的布场班组人数兑现为可到场的人力承诺：承诺持久保存，
          供应商报价入口与排期统筹入口刷新后人数、资质一致，重叠时段产能与剩余名额自动对平。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="crew-refresh" :disabled="loading" @click="reload">
          {{ loading ? '刷新中…' : '刷新两个入口数据' }}
        </button>
        <button class="btn" type="button" data-testid="crew-reset" @click="resetScenario">重置 A/B 演示场景</button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>
    <p v-else-if="notice" class="crew-banner" :class="notice.ok ? 'ok' : 'bad'" data-testid="crew-notice" role="status">
      {{ notice.text }}
    </p>

    <div v-if="state" class="crew-layout">
      <!-- 1. 承诺一致性 -->
      <article class="panel" data-testid="commitment-panel">
        <div class="panel-head">
          <h3>布场人力承诺（报价 → 有效承诺同项锁定）</h3>
          <span v-if="current" class="badge badge-ok" data-testid="current-commitment-badge">
            {{ current.code }} · 第{{ current.version }}版 · {{ current.headcount }}人有效
          </span>
        </div>
        <div class="commit-grid">
          <div class="commit-box quote-box">
            <h4>报价来源（供应商报价）</h4>
            <dl>
              <div><dt>班组 / 供应商</dt><dd>{{ team?.name }} · {{ team?.vendor_name }}</dd></div>
              <div><dt>报价单号</dt><dd>{{ team?.quote_no }}</dd></div>
              <div><dt>报价班组人数</dt><dd><strong>{{ team?.quoted_headcount }}</strong> 人</dd></div>
              <div><dt>报价服务时段</dt><dd>{{ team?.window_start }} ~ {{ team?.window_end }}</dd></div>
              <div><dt>报价现场资质</dt><dd>{{ team?.qualifications.join('、') }}</dd></div>
            </dl>
          </div>
          <div class="commit-arrow">→</div>
          <div class="commit-box promise-box">
            <h4>当前有效承诺（可兑现）</h4>
            <dl v-if="current">
              <div><dt>能到场搭建人数</dt><dd><strong data-testid="current-headcount">{{ current.headcount }}</strong> 人</dd></div>
              <div><dt>承诺服务时段</dt><dd>{{ current.window_start }} ~ {{ current.window_end }}</dd></div>
              <div><dt>承诺现场资质</dt><dd>{{ current.qualifications.join('、') }}</dd></div>
              <div><dt>承诺成员名单</dt><dd>{{ (current.members ?? []).map((m) => m.name).join('、') || '按人数确认' }}</dd></div>
            </dl>
            <p v-else class="muted">暂无有效承诺</p>
          </div>
        </div>

        <form class="correct-form" data-testid="correct-form" @submit.prevent="submitCorrect">
          <label>
            <span>供应商更正能到场人数（如 8 → 6）</span>
            <input v-model.number="correctHead" type="number" min="1" max="99" data-testid="correct-headcount" required />
          </label>
          <label class="wide">
            <span>更正说明</span>
            <input v-model="correctReason" type="text" data-testid="correct-reason" placeholder="例如：实际核实能到场 6 人，8 人更正为 6 人" />
          </label>
          <button class="btn primary" type="submit" data-testid="correct-submit" :disabled="busy || !current">录入缩减人力</button>
        </form>

        <table class="data-table history-table">
          <thead><tr><th>承诺编号</th><th>版本</th><th>人数</th><th>服务时段</th><th>资质</th><th>状态</th><th>说明</th></tr></thead>
          <tbody>
            <tr v-for="cmt in state.commitments" :key="cmt.id" :data-testid="`commitment-row-${cmt.id}`">
              <td>{{ cmt.code }}</td>
              <td>v{{ cmt.version }}</td>
              <td>{{ cmt.headcount }}</td>
              <td>{{ cmt.window_start }} ~ {{ cmt.window_end }}</td>
              <td>{{ cmt.qualifications.join('、') }}</td>
              <td><span class="badge" :class="cmt.status === '有效' ? 'badge-ok' : cmt.status === '已更正' ? 'badge-warn' : 'badge-muted'">{{ cmt.status }}</span></td>
              <td class="wrap">{{ cmt.reason || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </article>

      <!-- 2. 场景对账 -->
      <article class="panel" data-testid="reconciliation-panel">
        <div class="panel-head"><h3>场景对账：开工 / 改排 / 旧承诺用人 / 剩余名额</h3></div>
        <div class="recon-cards">
          <div class="recon-card can">
            <h4>谁能开工（已持可施工回执）</h4>
            <ul>
              <li v-for="item in state.reconciliation.can_start" :key="item.code" data-testid="console-can-start">
                <strong>{{ item.code }}</strong> {{ item.name }}
                <span class="muted">回执 {{ item.receipt_no }} · {{ item.window_start.slice(5) }}~{{ item.window_end.slice(11) }}</span>
              </li>
              <li v-if="!state.reconciliation.can_start.length" class="muted">暂无</li>
            </ul>
          </div>
          <div class="recon-card resched">
            <h4>哪笔还可改排</h4>
            <ul>
              <li v-for="item in state.reconciliation.reschedulable" :key="item.code" data-testid="console-reschedulable">
                <strong>{{ item.code }}</strong> <span class="badge badge-bad">{{ item.status }}</span>
                <span v-for="reason in item.shortage_reasons" :key="reason" class="error-text block">· {{ reason }}</span>
              </li>
              <li v-if="!state.reconciliation.reschedulable.length" class="muted">没有待改排申请</li>
            </ul>
          </div>
          <div class="recon-card old">
            <h4>旧承诺里实际用了谁</h4>
            <ul>
              <li v-for="old in state.reconciliation.old_commitments" :key="old.commitment_id" data-testid="console-old-usage">
                <strong>{{ old.code }}</strong>（{{ old.headcount }}人，{{ old.status }}）
                <span class="chip" v-for="u in old.actual_users" :key="u.member_id + u.at">
                  {{ u.name }}<em>{{ u.via }}</em>
                </span>
                <span v-if="!old.actual_users.length" class="muted">无签到记录</span>
              </li>
              <li v-if="!state.reconciliation.old_commitments.length" class="muted">更正后这里会列出旧承诺的实际签到/替班人员</li>
            </ul>
          </div>
        </div>
        <table class="data-table">
          <thead><tr><th>申请</th><th>施工窗口</th><th>承诺容量</th><th>重叠已锁</th><th>剩余名额</th><th>承诺一致性</th></tr></thead>
          <tbody>
            <tr v-for="slot in state.reconciliation.remaining_slots" :key="slot.application_code" data-testid="console-remaining-row">
              <td><strong>{{ slot.application_code }}</strong></td>
              <td>{{ slot.window_start }} ~ {{ slot.window_end }}</td>
              <td>{{ slot.capacity }}（{{ slot.commitment_code }}）</td>
              <td>{{ slot.overlap_locked }}</td>
              <td><strong :class="slot.remaining < 0 ? 'error-text' : 'ok-text'">{{ slot.remaining }}</strong></td>
              <td>
                <span class="badge badge-ok" v-if="tripleFor(slot.application_code)">同项承诺一致</span>
                <span class="badge badge-muted" v-else>—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </article>

      <!-- 3. 布置申请与回执操作 -->
      <article class="panel" data-testid="applications-panel">
        <div class="panel-head">
          <h3>布置任务申请与可施工回执（排期统筹确认）</h3>
          <button class="btn ghost" type="button" data-testid="open-create-app" @click="showCreateApp = !showCreateApp">
            {{ showCreateApp ? '收起登记' : '登记新布置任务' }}
          </button>
        </div>

        <form v-if="showCreateApp" class="create-app-form" data-testid="create-app-form" @submit.prevent="submitCreateApp">
          <input v-model="newApp.code" placeholder="申请编号（如 APP-D）" data-testid="new-app-code" />
          <input v-model="newApp.name" placeholder="任务名称" required data-testid="new-app-name" />
          <label><span>开始</span><input v-model="newApp.start" type="datetime-local" required data-testid="new-app-start" /></label>
          <label><span>结束</span><input v-model="newApp.end" type="datetime-local" required data-testid="new-app-end" /></label>
          <label><span>需人数</span><input v-model.number="newApp.headcount" type="number" min="1" value="6" data-testid="new-app-headcount" /></label>
          <button class="btn primary" type="submit" data-testid="new-app-submit">同时提交申请</button>
        </form>

        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>申请</th><th>任务</th><th>施工时段</th><th>需求/资质</th><th>状态</th><th>回执 / 锁定</th><th>统筹动作</th></tr>
            </thead>
            <tbody>
              <tr v-for="app in state.applications" :key="app.id" :data-testid="`app-row-${app.code}`" :data-status="app.status">
                <td><strong>{{ app.code }}</strong><br /><span class="muted">{{ app.submitted_at?.slice(5, 16) }}</span></td>
                <td class="wrap">{{ app.name }}</td>
                <td>{{ app.window_start }}<br />~ {{ app.window_end }}
                  <span v-if="app.rescheduled" class="badge badge-warn">已改排（原 {{ app.original_window?.start }} ~ {{ app.original_window?.end }}）</span>
                </td>
                <td>{{ app.required_headcount }} 人<br /><span class="muted">{{ app.required_qualifications.join('、') || '无' }}</span></td>
                <td><span class="badge" :class="appStatusClass(app.status)" data-testid="app-status">{{ app.status }}</span></td>
                <td class="wrap">
                  <template v-if="app.receipt">
                    <span class="ok-text">{{ app.receipt.no }}</span><br />
                    <span class="muted">{{ app.receipt.commitment_code }} · 锁 {{ app.lock_id }}</span>
                  </template>
                  <span v-else class="muted">等可施工回执</span>
                </td>
                <td class="row-actions">
                  <button class="link" type="button" :data-testid="`check-${app.code}`" @click="doCheck(app.code)">核对产能</button>
                  <button class="link" type="button" :data-testid="`confirm-${app.code}`"
                          :disabled="busy || app.status === '可施工' || app.status === '已开工'"
                          @click="doConfirm(app.code)">确认排期</button>
                  <button v-if="app.status === '不足改排'" class="link" type="button"
                          :data-testid="`restore-${app.code}`" @click="doRestore(app.code)">恢复原申请</button>
                  <button v-if="app.status === '不足改排' || app.status === '待回执'" class="link" type="button"
                          :data-testid="`reschedule-${app.code}`" @click="openReschedule(app)">安排新窗口</button>
                  <button class="link" type="button" :data-testid="`attend-${app.code}`" @click="selectAttendance(app.code)">签到台账</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </article>

      <!-- 4. 签到 / 替班 / 回签台账 -->
      <article class="panel" data-testid="attendance-panel">
        <div class="panel-head">
          <h3>现场签到 · 替班 · 重复回签</h3>
          <label class="attend-select">选择已锁定申请：
            <select v-model="attendCode" data-testid="attend-select">
              <option v-for="app in lockedApps" :key="app.code" :value="app.code">{{ app.code }} · {{ app.name }}（{{ app.status }}）</option>
            </select>
          </label>
        </div>

        <template v-if="selectedApp && selectedLock">
          <div class="occupancy-bar" data-testid="occupancy">
            锁定工位 <strong>{{ occupancy.locked_slots }}</strong> · 已实际签到/替班
            <strong class="ok-text">{{ occupancy.filled_slots }}</strong> · 尚未施工空位
            <strong :class="occupancy.vacant_slots ? 'warn-text' : ''">{{ occupancy.vacant_slots }}</strong>
          </div>

          <div class="attend-grid">
            <div>
              <h4>工位台账（已开工人员的实际签到保留）</h4>
              <table class="data-table">
                <thead><tr><th>工位</th><th>计划人员</th><th>状态</th><th>实际到场</th></tr></thead>
                <tbody>
                  <tr v-for="slot in selectedLock.slots ?? []" :key="slot.slot_no" :data-testid="`slot-${slot.slot_no}`">
                    <td>{{ slot.slot_no }}</td>
                    <td>{{ slot.planned_name || '未定' }}<span class="muted" v-if="slot.planned_member_id">（{{ slot.planned_member_id }}）</span></td>
                    <td><span class="badge" :class="slotStateClass(slot.state)">{{ slot.state }}</span></td>
                    <td>{{ slot.actual_name || '—' }}<span class="muted" v-if="slot.actual_member_id">（{{ slot.actual_member_id }}）</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="attend-forms">
              <form class="mini-form" data-testid="checkin-form" @submit.prevent="submitCheckin">
                <h4>实际签到</h4>
                <label><span>签到人员</span>
                  <select v-model="signMember" data-testid="checkin-member">
                    <option value="">请选择</option>
                    <option v-for="p in personOptions" :key="p.member_id" :value="p.member_id">{{ p.name }}（{{ p.member_id }}）</option>
                  </select>
                </label>
                <button class="btn primary" type="submit" data-testid="checkin-submit" :disabled="busy">签到（重复签到幂等）</button>
              </form>

              <form class="mini-form" data-testid="resign-form" @submit.prevent="submitResign">
                <h4>重复回签</h4>
                <label><span>回签人员（须已有首次签到）</span>
                  <select v-model="resignMember" data-testid="resign-member">
                    <option value="">请选择</option>
                    <option v-for="p in signedPersonOptions" :key="p.member_id" :value="p.member_id">{{ p.name }}（{{ p.member_id }}）</option>
                  </select>
                </label>
                <button class="btn" type="submit" data-testid="resign-submit" :disabled="busy">回签（不占新人力）</button>
              </form>

              <form class="mini-form" data-testid="substitute-form" @submit.prevent="submitSubstitute">
                <h4>替班（只补尚未施工的人员）</h4>
                <label><span>空缺工位 / 原人员</span>
                  <select v-model="subTarget" data-testid="sub-target">
                    <option value="">请选择尚未施工工位</option>
                    <option v-for="slot in vacantSlots" :key="slot.slot_no" :value="String(slot.slot_no)">
                      工位{{ slot.slot_no }} · 原计划 {{ slot.planned_name || '未定' }}
                    </option>
                  </select>
                </label>
                <label><span>替班人员姓名</span><input v-model="subName" type="text" data-testid="sub-name" placeholder="如 赵替班" /></label>
                <label><span>替班人员编号 / 资质（逗号分隔）</span>
                  <input v-model="subQuals" type="text" data-testid="sub-quals" :placeholder="selectedApp.required_qualifications.join('、')" />
                </label>
                <button class="btn primary" type="submit" data-testid="sub-submit" :disabled="busy">登记替班</button>
              </form>
            </div>
          </div>

          <h4>签到/回签/替班流水</h4>
          <table class="data-table">
            <thead><tr><th>单号</th><th>时间</th><th>人员</th><th>类型</th><th>工位</th><th>说明</th></tr></thead>
            <tbody>
              <tr v-for="ck in appCheckins" :key="ck.id" :data-testid="`checkin-${ck.id}`">
                <td>{{ ck.code }}</td><td>{{ ck.at }}</td>
                <td>{{ ck.member_name }}（{{ ck.member_id }}）</td>
                <td><span class="badge" :class="ck.kind === '替班' ? 'badge-warn' : ck.kind === '回签' ? 'badge-muted' : 'badge-ok'">{{ ck.kind }}</span></td>
                <td>{{ ck.slot_no ?? '—' }}</td><td class="wrap">{{ ck.note || '—' }}</td>
              </tr>
              <tr v-if="!appCheckins.length"><td colspan="6" class="empty-state">暂无签到记录</td></tr>
            </tbody>
          </table>

          <details class="events-detail">
            <summary>申请流转事件</summary>
            <ul>
              <li v-for="(ev, i) in selectedApp.events ?? []" :key="i">{{ ev.at }} · {{ ev.action }}：{{ ev.detail }}</li>
            </ul>
          </details>
        </template>
        <p v-else class="muted">还没有已锁定（已确认排期）的申请；先在上方对 A/B 执行确认排期。</p>
      </article>
    </div>

    <!-- 安排新窗口弹窗 -->
    <div v-if="reschedApp" class="modal-backdrop" data-testid="reschedule-modal" @click.self="reschedApp = null">
      <form class="modal" @submit.prevent="submitReschedule">
        <h3>为 {{ reschedApp.code }} 安排新的施工窗口</h3>
        <p class="muted">原窗口 {{ reschedApp.original_window?.start }} ~ {{ reschedApp.original_window?.end }} 会保留在申请上。</p>
        <label class="create-field"><span>新开始时间</span>
          <input v-model="rsStart" type="datetime-local" data-testid="resched-start" required />
        </label>
        <label class="create-field"><span>新结束时间</span>
          <input v-model="rsEnd" type="datetime-local" data-testid="resched-end" required />
        </label>
        <label class="create-field"><span>改排原因</span>
          <input v-model="rsReason" type="text" data-testid="resched-reason" placeholder="如：重叠时段班组人力不足，改到不重叠窗口" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="reschedApp = null">取消</button>
          <button class="btn primary" type="submit" data-testid="resched-submit" :disabled="busy">安排并重新核对</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  checkApplication,
  checkinApplication,
  confirmApplication,
  correctCommitment,
  getCrewState,
  rescheduleApplication,
  resignApplication,
  resetCrewScenario,
  restoreApplication,
  submitCrewApplication,
  substituteApplication,
  type CrewApplication,
  type CrewState,
} from '@/api/crew-lock'

const state = ref<CrewState | null>(null)
const loading = ref(false)
const busy = ref(false)
const errorMessage = ref('')
const notice = ref<{ ok: boolean; text: string } | null>(null)

const correctHead = ref(6)
const correctReason = ref('')

const showCreateApp = ref(false)
const newApp = ref({ code: '', name: '', start: '', end: '', headcount: 6 })

const attendCode = ref('APP-C')
const signMember = ref('')
const resignMember = ref('')
const subTarget = ref('')
const subName = ref('')
const subQuals = ref('')

const reschedApp = ref<CrewApplication | null>(null)
const rsStart = ref('')
const rsEnd = ref('')
const rsReason = ref('')

const team = computed(() => state.value?.teams[0] ?? null)
const current = computed(() => state.value?.reconciliation.current_commitment ?? null)

const lockedApps = computed(() =>
  (state.value?.applications ?? []).filter((app) => app.lock_id != null || ['可施工', '已开工'].includes(app.status)),
)

const selectedApp = computed(() =>
  state.value?.applications.find((app) => app.code === attendCode.value) ?? null,
)
const selectedLock = computed(() =>
  state.value?.locks.find((lock) => lock.id === selectedApp.value?.lock_id)
  ?? state.value?.locks.find((lock) => lock.application_code === attendCode.value && lock.status === '生效')
  ?? null,
)
const appCheckins = computed(() =>
  (state.value?.checkins ?? [])
    .filter((ck) => ck.application_id === selectedApp.value?.id)
    .sort((a, b) => a.id - b.id),
)
const occupancy = computed(() => {
  const slots = selectedLock.value?.slots ?? []
  const filled = slots.filter((s) => s.actual_member_id).length
  return {
    locked_slots: selectedLock.value?.headcount ?? slots.length,
    filled_slots: filled,
    vacant_slots: Math.max(0, (selectedLock.value?.headcount ?? slots.length) - filled),
  }
})
const personOptions = computed(() => {
  const map = new Map<string, { member_id: string; name: string }>()
  for (const m of team.value?.members ?? []) map.set(m.member_id, { member_id: m.member_id, name: m.name })
  for (const slot of selectedLock.value?.slots ?? []) {
    if (slot.planned_member_id && slot.planned_name) map.set(slot.planned_member_id, { member_id: slot.planned_member_id, name: slot.planned_name })
    if (slot.actual_member_id && slot.actual_name) map.set(slot.actual_member_id, { member_id: slot.actual_member_id, name: slot.actual_name })
  }
  return [...map.values()]
})
const signedPersonOptions = computed(() => {
  const map = new Map<string, { member_id: string; name: string }>()
  for (const ck of appCheckins.value) {
    if (ck.kind === '签到' || ck.kind === '替班') map.set(ck.member_id, { member_id: ck.member_id, name: ck.member_name })
  }
  return [...map.values()]
})
const vacantSlots = computed(() => (selectedLock.value?.slots ?? []).filter((slot) => !slot.actual_member_id))

function appStatusClass(status: string): string {
  if (status === '可施工' || status === '已开工') return 'badge-ok'
  if (status === '不足改排') return 'badge-bad'
  if (status === '已撤回') return 'badge-muted'
  return 'badge-warn'
}
function slotStateClass(stateText: string): string {
  if (stateText === '已签到' || stateText === '已替班') return 'badge-ok'
  return 'badge-warn'
}
function tripleFor(code: string): boolean {
  const entry = state.value?.reconciliation.entries.find((item) => item.code === code)
  if (!entry) return false
  return (state.value?.reconciliation.triple_consistency?.locks ?? [])
    .some((lock) => lock.application_code === code && lock.triple_consistent)
}

async function reload() {
  loading.value = true
  errorMessage.value = ''
  try {
    state.value = await getCrewState()
    if (current.value && correctHead.value === 6 && !correctReason.value) {
      // 首次加载把更正框默认成当前人数，便于直接改成更小数字
    }
    if (!attendCode.value && lockedApps.value.length) attendCode.value = lockedApps.value[0].code
    if (!lockedApps.value.some((app) => app.code === attendCode.value) && lockedApps.value.length) {
      attendCode.value = lockedApps.value[0].code
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : '班组锁定数据读取失败'
  } finally {
    loading.value = false
  }
}

async function exec(action: () => Promise<{ ok: boolean; message: string }>, successReload = true) {
  busy.value = true
  notice.value = null
  try {
    const result = await action()
    notice.value = { ok: result.ok, text: result.message }
    if (successReload) await reload()
  } catch (err) {
    notice.value = { ok: false, text: err instanceof Error ? err.message : '操作失败' }
  } finally {
    busy.value = false
  }
}

async function resetScenario() {
  busy.value = true
  try {
    state.value = await resetCrewScenario()
    notice.value = { ok: true, text: '已恢复内置 A/B 叙事场景：C1 承诺 8 人有效，A/B 均待回执；可直接把人数更正为 6。' }
    correctHead.value = 6
    attendCode.value = 'APP-C'
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : '重置失败'
  } finally {
    busy.value = false
  }
}

function submitCorrect() {
  if (!current.value) return
  void exec(() => correctCommitment(current.value!.id, Number(correctHead.value), correctReason.value || undefined))
}

function doCheck(code: string) {
  void exec(async () => {
    const result = await checkApplication(code)
    return { ok: result.ok !== false && result.can_confirm !== false, message: result.message as string }
  })
}
function doConfirm(code: string) {
  void exec(() => confirmApplication(code))
}
function doRestore(code: string) {
  void exec(() => restoreApplication(code))
}
function selectAttendance(code: string) {
  attendCode.value = code
  document.querySelector('[data-testid="attendance-panel"]')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function openReschedule(app: CrewApplication) {
  reschedApp.value = app
  rsStart.value = app.window_start.replace(' ', 'T')
  rsEnd.value = app.window_end.replace(' ', 'T')
  rsReason.value = ''
}
function submitReschedule() {
  if (!reschedApp.value) return
  const code = reschedApp.value.code
  void exec(async () => {
    const result = await rescheduleApplication(code, rsStart.value.replace('T', ' '), rsEnd.value.replace('T', ' '), rsReason.value || undefined)
    if (result.ok) reschedApp.value = null
    return result
  })
}

function submitCreateApp() {
  if (!newApp.value.code || !newApp.value.name || !newApp.value.start || !newApp.value.end) {
    notice.value = { ok: false, text: '请填写申请编号、任务名称与完整施工时段' }
    return
  }
  void exec(async () => {
    const result = await submitCrewApplication({
      code: newApp.value.code,
      name: newApp.value.name,
      team_id: team.value?.id ?? 1,
      window_start: newApp.value.start.replace('T', ' '),
      window_end: newApp.value.end.replace('T', ' '),
      required_headcount: Number(newApp.value.headcount) || 1,
      required_qualifications: current.value?.qualifications ?? [],
    })
    if (result.ok) {
      showCreateApp.value = false
      newApp.value = { code: '', name: '', start: '', end: '', headcount: 6 }
    }
    return result
  })
}

function submitCheckin() {
  if (!signMember.value || !selectedApp.value) return
  void exec(() => checkinApplication(selectedApp.value!.code, { member_id: signMember.value }))
}
function submitResign() {
  if (!resignMember.value || !selectedApp.value) return
  void exec(() => resignApplication(selectedApp.value!.code, resignMember.value))
}
function submitSubstitute() {
  if (!subTarget.value || !subName.value || !selectedApp.value) {
    notice.value = { ok: false, text: '请选择尚未施工工位并填写替班人员姓名' }
    return
  }
  const quals = subQuals.value.split(/[，,、]/).map((s) => s.trim()).filter(Boolean)
  void exec(() => substituteApplication(selectedApp.value!.code, {
    slot_no: Number(subTarget.value),
    substitute: { member_id: `SUB-${Date.now()}`, name: subName.value, qualifications: quals.length ? quals : selectedApp.value!.required_qualifications },
  }))
}

onMounted(reload)
</script>

<style scoped>
.crew-layout { display: flex; flex-direction: column; gap: 16px; }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; }
.panel-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.panel-head h3 { margin: 0; font-size: 17px; }
.muted { color: var(--muted); font-size: 12.5px; }
.ok-text { color: #176b3a; }
.warn-text { color: #8a5a12; }
.block { display: block; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-ok { background: #e3f3e8; color: #176b3a; }
.badge-warn { background: #fdf3e0; color: #8a5a12; }
.badge-bad { background: #fde7e4; color: #b42318; }
.badge-muted { background: #eef1f4; color: #5b6675; }
.crew-banner { border-radius: 8px; padding: 10px 14px; font-size: 13.5px; }
.crew-banner.ok { background: #eaf6ee; color: #176b3a; }
.crew-banner.bad { background: #fdeceb; color: #b42318; }
.commit-grid { display: grid; grid-template-columns: 1fr 32px 1fr; gap: 10px; align-items: stretch; }
.commit-arrow { display: grid; place-items: center; font-size: 22px; color: #708c70; }
.commit-box { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; background: #fcfdfc; }
.promise-box { background: #f3f8f4; border-color: #b9d3c2; }
.commit-box h4 { margin: 0 0 8px; font-size: 13.5px; color: #344e40; }
.commit-box dl { margin: 0; display: grid; grid-template-columns: 110px 1fr; gap: 4px 10px; font-size: 13px; }
.commit-box dt { color: var(--muted); }
.commit-box dd { margin: 0; }
.correct-form { display: flex; gap: 12px; align-items: flex-end; flex-wrap: wrap; margin: 14px 0; padding: 12px; background: #f7f9f7; border: 1px dashed var(--border); border-radius: 10px; }
.correct-form label, .create-app-form label, .mini-form label, .attend-select { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.correct-form input, .create-app-form input, .mini-form input, .mini-form select, .attend-select select { border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; min-width: 120px; }
.correct-form label.wide { flex: 1; min-width: 220px; }
.history-table { margin-top: 4px; }
.wrap { white-space: normal; min-width: 160px; }
.recon-cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin-bottom: 14px; }
@media (max-width: 1100px) { .recon-cards { grid-template-columns: 1fr; } .commit-grid { grid-template-columns: 1fr; } .commit-arrow { transform: rotate(90deg); } }
.recon-card { border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; background: #fcfdfc; }
.recon-card h4 { margin: 0 0 6px; font-size: 13.5px; }
.recon-card ul { margin: 0; padding-left: 16px; font-size: 12.5px; line-height: 1.8; }
.chip { display: inline-block; margin: 2px 4px 0 0; padding: 1px 8px; border-radius: 999px; background: #e6ede7; color: #163e32; font-size: 12px; }
.chip em { font-style: normal; color: #8a5a12; margin-left: 4px; }
.create-app-form { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; padding: 12px; margin-bottom: 12px; background: #f7f9f7; border: 1px dashed var(--border); border-radius: 10px; }
.create-app-form input[type='text'] { min-width: 150px; }
.occupancy-bar { background: #eef4ef; border: 1px solid #cddccf; border-radius: 8px; padding: 10px 14px; font-size: 14px; margin-bottom: 12px; }
.occupancy-bar strong { font-size: 16px; margin: 0 2px; }
.attend-grid { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); gap: 14px; }
@media (max-width: 1100px) { .attend-grid { grid-template-columns: 1fr; } }
.attend-forms { display: flex; flex-direction: column; gap: 10px; }
.mini-form { border: 1px solid var(--border); border-radius: 10px; padding: 12px; background: #fcfdfc; display: flex; flex-direction: column; gap: 8px; }
.mini-form h4 { margin: 0; font-size: 13.5px; }
.events-detail { margin-top: 12px; font-size: 12.5px; color: var(--muted); }
.events-detail ul { line-height: 1.8; }
</style>
