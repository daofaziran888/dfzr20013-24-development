/** 班组可兑现排期锁定接口封装：两个入口（供应商报价 / 排期统筹）共用同一数据源。 */
import { fetchJson, request } from './client'

export type CrewMember = {
  member_id: string
  name: string
  qualifications?: string[]
}

export type CrewTeam = {
  id: number
  code: string
  name: string
  vendor_name: string
  quote_module?: string
  quote_id?: number
  quote_no?: string
  quoted_headcount: number
  window_start: string
  window_end: string
  qualifications: string[]
  members: CrewMember[]
  remark?: string
}

export type Commitment = {
  id: number
  code: string
  team_id: number
  version: number
  headcount: number
  quoted_headcount?: number
  window_start: string
  window_end: string
  qualifications: string[]
  members?: CrewMember[]
  status: '有效' | '已更正' | '已撤回' | string
  reason?: string
  created_at: string
  based_on?: number | null
  superseded_by?: number | null
}

export type Receipt = {
  no: string
  issued_at: string
  commitment_id?: number
  commitment_code?: string
  commitment_version?: number
  team_code?: string
  headcount: number
  window_start: string
  window_end: string
  qualifications?: string[]
  lock_code?: string
}

export type CrewEvent = { at: string; action: string; detail: string }

export type CrewApplication = {
  id: number
  code: string
  name: string
  team_id: number
  schedule_entry_id?: number | null
  window_start: string
  window_end: string
  required_headcount: number
  required_qualifications: string[]
  status: '待回执' | '可施工' | '不足改排' | '已改排' | '已开工' | '已撤回' | string
  commitment_id?: number | null
  lock_id?: number | null
  receipt?: Receipt | null
  original_window?: { start: string; end: string }
  rescheduled?: boolean
  submitted_at?: string
  confirmed_at?: string | null
  note?: string
  events?: CrewEvent[]
  last_check?: { ok?: boolean; reasons?: string[]; [key: string]: unknown } | null
}

export type LockSlot = {
  slot_no: number
  planned_member_id?: string | null
  planned_name?: string | null
  state: string
  actual_member_id?: string | null
  actual_name?: string | null
  checkin_id?: number | null
}

export type CrewLock = {
  id: number
  code: string
  application_id: number
  application_code: string
  team_id: number
  commitment_id: number
  headcount: number
  window_start: string
  window_end: string
  status: string
  slots?: LockSlot[]
  commitment_triple?: {
    commitment_code?: string
    commitment_version?: number
    commitment_headcount?: number
    window_start?: string
    window_end?: string
    qualifications?: string[]
  }
  created_at?: string
}

export type CrewCheckin = {
  id: number
  code: string
  team_id: number
  commitment_id: number
  application_id: number
  lock_id: number
  slot_no?: number
  member_id: string
  member_name: string
  kind: '签到' | '替班' | '回签' | string
  replaces_member_id?: string | null
  at: string
  duplicate?: boolean
  note?: string
}

export type ReconciliationEntry = {
  application_id: number
  code: string
  name: string
  status: string
  window_start: string
  window_end: string
  required_headcount: number
  bound_commitment_id?: number | null
  receipt_no?: string | null
  can_start: boolean
  reschedulable: boolean
  occupancy?: { locked_slots: number; filled_slots: number; vacant_slots: number }
  capacity_now?: { capacity: number; overlap_used: number; remaining: number; reasons?: string[] } | null
}

export type OldCommitmentUsage = {
  commitment_id: number
  code: string
  version: number
  headcount: number
  status: string
  reason?: string
  actual_users: {
    member_id: string
    name: string
    via: string
    application_code?: string
    application_name?: string
    at?: string
  }[]
  used_member_count: number
}

export type Reconciliation = {
  ok: boolean
  team?: CrewTeam
  quote?: Record<string, unknown> | null
  current_commitment?: Commitment | null
  triple_consistency?: {
    rule?: string
    all_locks_consistent?: boolean
    locks?: { lock_code: string; application_code: string; triple_consistent: boolean; bound_commitment_status?: string }[]
  }
  entries: ReconciliationEntry[]
  can_start: { code: string; name: string; receipt_no?: string; window_start: string; window_end: string }[]
  reschedulable: { code: string; name: string; status: string; window_start: string; window_end: string; shortage_reasons: string[] }[]
  old_commitments: OldCommitmentUsage[]
  remaining_slots: { application_code: string; window_start: string; window_end: string; commitment_code: string; capacity: number; overlap_locked: number; remaining: number }[]
}

export type CrewState = {
  ok: boolean
  generated_at: string
  teams: CrewTeam[]
  commitments: Commitment[]
  applications: CrewApplication[]
  locks: CrewLock[]
  checkins: CrewCheckin[]
  reconciliation: Reconciliation
}

export type CrewResult = {
  ok: boolean
  message: string
  [key: string]: unknown
}

export async function getCrewState(): Promise<CrewState> {
  return fetchJson<CrewState>('/api/crew-lock/state')
}

export async function resetCrewScenario(): Promise<CrewState> {
  const response = await request('/api/crew-lock/reset', { method: 'POST' })
  if (!response.ok) throw new Error(`场景重置失败：${response.status}`)
  return (await response.json()) as CrewState
}

export async function correctCommitment(id: number | string, headcount: number, reason?: string): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/commitments/${id}/correct`, {
    method: 'POST',
    body: JSON.stringify({ headcount, reason }),
  })
  return (await response.json()) as CrewResult
}

export async function confirmApplication(code: string, commitmentId?: number): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/applications/${encodeURIComponent(code)}/confirm`, {
    method: 'POST',
    body: JSON.stringify(commitmentId ? { commitment_id: commitmentId } : {}),
  })
  return (await response.json()) as CrewResult
}

export async function checkApplication(code: string): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/applications/${encodeURIComponent(code)}/check`, { method: 'POST' })
  return (await response.json()) as CrewResult
}

export async function submitCrewApplication(payload: Record<string, unknown>): Promise<CrewResult> {
  const response = await request('/api/crew-lock/applications', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return (await response.json()) as CrewResult
}

export async function restoreApplication(code: string): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/applications/${encodeURIComponent(code)}/restore`, { method: 'POST' })
  return (await response.json()) as CrewResult
}

export async function rescheduleApplication(
  code: string,
  windowStart: string,
  windowEnd: string,
  reason?: string,
): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/applications/${encodeURIComponent(code)}/reschedule`, {
    method: 'POST',
    body: JSON.stringify({ window_start: windowStart, window_end: windowEnd, reason }),
  })
  return (await response.json()) as CrewResult
}

export async function checkinApplication(code: string, payload: Record<string, unknown>): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/applications/${encodeURIComponent(code)}/checkin`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return (await response.json()) as CrewResult
}

export async function resignApplication(code: string, memberId: string): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/applications/${encodeURIComponent(code)}/resign`, {
    method: 'POST',
    body: JSON.stringify({ member_id: memberId }),
  })
  return (await response.json()) as CrewResult
}

export async function substituteApplication(code: string, payload: Record<string, unknown>): Promise<CrewResult> {
  const response = await request(`/api/crew-lock/applications/${encodeURIComponent(code)}/substitute`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return (await response.json()) as CrewResult
}
