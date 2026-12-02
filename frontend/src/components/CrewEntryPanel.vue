<template>
  <section class="crew-entry" :data-entry="moduleKey" data-testid="crew-entry-panel">
    <header class="crew-entry-head">
      <div>
        <h3>班组可兑现排期锁定 · {{ moduleKey === 'vendor_quote' ? '供应商报价入口' : '排期统筹入口' }}</h3>
        <p class="crew-entry-sub">
          两个入口共用同一份已持久化的布场人力承诺：刷新后班组人数、服务时段、现场资质一致，剩余名额自动对平。
          <RouterLink class="link" to="/crew-lock">进入班组锁定工作台 →</RouterLink>
        </p>
      </div>
      <button class="btn" type="button" data-testid="crew-entry-refresh" @click="reload">刷新核对</button>
    </header>

    <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    <p v-else-if="notice" class="crew-notice" :class="notice.ok ? 'ok' : 'bad'" role="status">{{ notice.text }}</p>

    <div v-if="state" class="crew-grid">
      <article class="crew-card" data-testid="crew-consistency">
        <div class="crew-card-title">
          <span>{{ team?.name }}（{{ team?.code }}）</span>
          <span class="badge" :class="current ? 'badge-ok' : 'badge-warn'">
            {{ current ? `有效承诺 ${current.code} · v${current.version}` : '无有效承诺' }}
          </span>
        </div>
        <dl class="crew-facts">
          <div><dt>报价班组人数</dt><dd>{{ team?.quoted_headcount ?? '—' }} 人（报价单 {{ team?.quote_no }}）</dd></div>
          <div><dt>当前能到场人数</dt><dd><strong data-testid="crew-current-headcount">{{ current?.headcount ?? '—' }}</strong> 人</dd></div>
          <div><dt>服务时段</dt><dd>{{ current ? `${current.window_start} ~ ${current.window_end}` : '—' }}</dd></div>
          <div><dt>现场资质</dt><dd>{{ (current?.qualifications ?? team?.qualifications ?? []).join('、') || '—' }}</dd></div>
        </dl>
        <p class="crew-rule">人数 / 服务时段 / 现场资质均快照自同一项有效承诺，锁定时逐笔校验一致。</p>

        <!-- 供应商入口：录入/更正缩减人力（8 → 6） -->
        <form v-if="moduleKey === 'vendor_quote'" class="crew-form" data-testid="vendor-correct-form" @submit.prevent="submitCorrect">
          <label>
            <span>更正后能到场人数</span>
            <input v-model.number="newHeadcount" type="number" min="1" max="99" data-testid="vendor-correct-headcount" required />
          </label>
          <label class="grow">
            <span>更正说明</span>
            <input v-model="correctReason" type="text" placeholder="如：供应商核实 8 人更正为 6 人" />
          </label>
          <button class="btn primary" type="submit" data-testid="vendor-correct-submit" :disabled="busy || !current">
            {{ busy ? '提交中…' : '录入更正承诺' }}
          </button>
        </form>

        <!-- 排期统筹入口：逐笔核对/确认 -->
        <div v-else class="crew-app-actions">
          <div v-for="app in scheduleApps" :key="app.code" class="crew-app-row" :data-app="app.code">
            <div class="crew-app-info">
              <strong>{{ app.code }}</strong>
              <span>{{ app.name }}</span>
              <span class="muted">{{ app.window_start }} ~ {{ app.window_end }} · 需 {{ app.required_headcount }} 人</span>
            </div>
            <span class="badge" :class="statusClass(app.status)" data-testid="crew-app-status">{{ app.status }}</span>
            <span class="crew-btns">
              <button class="link" type="button" :data-testid="`entry-check-${app.code}`" @click="doCheck(app.code)">核对</button>
              <button class="link primary-link" type="button" :data-testid="`entry-confirm-${app.code}`"
                      :disabled="busy || app.status === '可施工' || app.status === '已开工'"
                      @click="doConfirm(app.code)">确认排期</button>
              <button v-if="app.status === '不足改排'" class="link" type="button"
                      :data-testid="`entry-restore-${app.code}`" @click="doRestore(app.code)">恢复原申请</button>
            </span>
          </div>
        </div>
      </article>

      <article class="crew-card">
        <div class="crew-card-title"><span>剩余名额与回执核对</span></div>
        <table class="data-table crew-mini-table">
          <thead>
            <tr><th>申请</th><th>窗口</th><th>承诺容量</th><th>重叠已锁</th><th>剩余</th><th>可施工回执</th></tr>
          </thead>
          <tbody>
            <tr v-for="slot in state.reconciliation.remaining_slots" :key="slot.application_code"
                :data-testid="`remaining-${slot.application_code}`">
              <td>{{ slot.application_code }}</td>
              <td>{{ slot.window_start.slice(5) }}~{{ slot.window_end.slice(11) }}</td>
              <td>{{ slot.capacity }}</td>
              <td>{{ slot.overlap_locked }}</td>
              <td><strong :class="slot.remaining < 0 ? 'error-text' : ''">{{ slot.remaining }}</strong></td>
              <td>{{ receiptOf(slot.application_code) || '—' }}</td>
            </tr>
          </tbody>
        </table>
        <div class="crew-recon-lists">
          <div>
            <h4>谁能开工</h4>
            <p v-if="!state.reconciliation.can_start.length" class="muted">暂无已回执任务</p>
            <ul>
              <li v-for="item in state.reconciliation.can_start" :key="item.code" data-testid="can-start-item">
                {{ item.code }} · {{ item.name }} <span class="muted">（{{ item.receipt_no }}）</span>
              </li>
            </ul>
          </div>
          <div>
            <h4>还可改排</h4>
            <p v-if="!state.reconciliation.reschedulable.length" class="muted">没有待改排申请</p>
            <ul>
              <li v-for="item in state.reconciliation.reschedulable" :key="item.code" data-testid="reschedulable-item">
                {{ item.code }} · {{ item.status }}
                <span v-if="item.shortage_reasons.length" class="error-text">（{{ item.shortage_reasons[0] }}）</span>
              </li>
            </ul>
          </div>
          <div>
            <h4>旧承诺实际用了谁</h4>
            <p v-if="!state.reconciliation.old_commitments.length" class="muted">尚无被更正/撤回的旧承诺</p>
            <ul>
              <li v-for="old in state.reconciliation.old_commitments" :key="old.commitment_id" data-testid="old-usage-item">
                {{ old.code }}（{{ old.headcount }}人/{{ old.status }}）：
                {{ old.actual_users.map((u) => `${u.name}(${u.via})`).join('、') || '无实际签到' }}
              </li>
            </ul>
          </div>
        </div>
        <p class="crew-refresh-time muted">最近刷新：{{ state.generated_at }}</p>
      </article>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  confirmApplication,
  correctCommitment,
  getCrewState,
  restoreApplication,
  checkApplication,
  type CrewState,
} from '@/api/crew-lock'

const props = defineProps<{ moduleKey: string }>()

const state = ref<CrewState | null>(null)
const error = ref('')
const notice = ref<{ ok: boolean; text: string } | null>(null)
const busy = ref(false)
const newHeadcount = ref<number>(8)
const correctReason = ref('')

const team = computed(() => state.value?.teams[0] ?? null)
const current = computed(() => state.value?.reconciliation.current_commitment ?? null)
const scheduleApps = computed(() =>
  (state.value?.applications ?? []).filter((app) => app.team_id === team.value?.id),
)

function statusClass(status: string): string {
  if (status === '可施工' || status === '已开工') return 'badge-ok'
  if (status === '不足改排') return 'badge-bad'
  return 'badge-warn'
}

function receiptOf(code: string): string {
  const app = state.value?.applications.find((item) => item.code === code)
  return app?.receipt?.no ?? ''
}

async function reload() {
  error.value = ''
  try {
    state.value = await getCrewState()
    if (current.value && !Number.isFinite(newHeadcount.value)) {
      newHeadcount.value = current.value.headcount
    }
    if (current.value) newHeadcount.value = current.value.headcount
  } catch (err) {
    error.value = err instanceof Error ? err.message : '班组承诺数据读取失败'
  }
}

async function run(action: () => Promise<{ ok: boolean; message: string }>) {
  busy.value = true
  notice.value = null
  try {
    const result = await action()
    notice.value = { ok: result.ok, text: result.message }
    await reload()
  } catch (err) {
    notice.value = { ok: false, text: err instanceof Error ? err.message : '操作失败' }
  } finally {
    busy.value = false
  }
}

function submitCorrect() {
  if (!current.value) return
  void run(() => correctCommitment(current.value!.id, Number(newHeadcount.value), correctReason.value || undefined))
}

function doCheck(code: string) {
  void run(async () => {
    const result = await checkApplication(code)
    return { ok: result.ok !== false && result.can_confirm !== false, message: result.message as string }
  })
}

function doConfirm(code: string) {
  void run(() => confirmApplication(code))
}

function doRestore(code: string) {
  void run(() => restoreApplication(code))
}

onMounted(reload)

// 保留 props 引用以便模板按入口区分
void props
</script>

<style scoped>
.crew-entry {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
  margin: 14px 0 18px;
}
.crew-entry-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.crew-entry-head h3 { margin: 0 0 4px; font-size: 17px; }
.crew-entry-sub { margin: 0; color: var(--muted); font-size: 12.5px; line-height: 1.7; }
.crew-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: 14px; margin-top: 12px; }
@media (max-width: 1100px) { .crew-grid { grid-template-columns: 1fr; } }
.crew-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; background: #fcfdfc; }
.crew-card-title { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-weight: 700; font-size: 14px; margin-bottom: 8px; flex-wrap: wrap; }
.crew-facts { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 14px; margin: 0; }
.crew-facts dt { font-size: 11.5px; color: var(--muted); }
.crew-facts dd { margin: 2px 0 6px; font-size: 13px; }
.crew-rule { font-size: 12px; color: var(--muted); margin: 6px 0 0; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-ok { background: #e3f3e8; color: #176b3a; }
.badge-warn { background: #fdf3e0; color: #8a5a12; }
.badge-bad { background: #fde7e4; color: #b42318; }
.crew-notice { border-radius: 8px; padding: 8px 12px; font-size: 13px; margin: 10px 0 0; }
.crew-notice.ok { background: #eaf6ee; color: #176b3a; }
.crew-notice.bad { background: #fdeceb; color: #b42318; }
.crew-form { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; margin-top: 12px; }
.crew-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.crew-form label.grow { flex: 1; min-width: 180px; }
.crew-form input { border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; min-width: 90px; }
.crew-app-actions { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
.crew-app-row { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 10px; align-items: center; border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; background: #fff; }
.crew-app-info { display: flex; flex-direction: column; gap: 2px; font-size: 13px; min-width: 0; }
.crew-app-info .muted { font-size: 12px; }
.crew-btns { display: flex; gap: 10px; flex-wrap: wrap; justify-content: flex-end; }
.primary-link { color: #175849; font-weight: 700; }
.muted { color: var(--muted); }
.crew-mini-table { font-size: 12px; }
.crew-mini-table th, .crew-mini-table td { padding: 6px 8px; }
.crew-recon-lists { display: grid; grid-template-columns: 1fr; gap: 6px; margin-top: 10px; }
.crew-recon-lists h4 { margin: 8px 0 2px; font-size: 13px; }
.crew-recon-lists ul { margin: 0; padding-left: 18px; font-size: 12.5px; line-height: 1.7; }
.crew-refresh-time { margin: 8px 0 0; font-size: 11.5px; text-align: right; }
</style>
