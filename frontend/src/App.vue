<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import AuthPage from './AuthPage.vue'
import DiagnosticPage from './DiagnosticPage.vue'
import TaskDetail from './TaskDetail.vue'
import type { Diagnostic } from './agentTypes'
import {
  API, APIError, actorName, formatTime, isTerminal, request, stateLabels,
  type Account, type Detail, type Progress, type Scope, type Summary, type TaskTemplate,
} from './api'

const user = ref<Account | null>(null)
const initializing = ref(true)
const route = ref(location.hash.slice(1))
const error = ref('')
const busy = ref(false)
const loading = ref(false)
const deciding = ref(false)
const items = ref<Summary[]>([])
const nextOffset = ref<number | null>(null)
const task = ref<Detail | null>(null)
const templates = ref<TaskTemplate[]>([])
const templateId = ref('')
const parameters = ref<Record<string, string>>({})
const reason = ref('')
const newMode = ref<'agent' | 'template'>('agent')
const requirement = ref('把测试环境的订单服务扩容到 5 个副本')
const diagnostic = ref<Diagnostic | null>(null)
const progress = ref<Progress>('connecting')
const activeTemplate = computed(() => templates.value.find(template => template.id === templateId.value))
const taskId = computed(() => /^task\/([0-9a-f-]{36})$/i.exec(route.value)?.[1])
const diagnosticId = computed(() => /^diagnosis\/([0-9a-f-]{36})$/i.exec(route.value)?.[1])
const inDiagnosis = computed(() => route.value === 'diagnosis' || Boolean(diagnosticId.value))
const canCreate = computed(() => user.value?.role === 'applicant' && route.value === 'new')
const scope = computed<Scope>(() => user.value?.role === 'applicant' ? 'mine' : (route.value === 'reviewed' ? 'reviewed' : 'inbox'))
const titles: Record<Scope, string> = { mine: '我的申请', inbox: '待我审批', reviewed: '已处理' }
let source: EventSource | null = null
let refreshTimer: number | undefined
let viewEpoch = 0
let detailEpoch = 0

function go(hash: string) {
  location.hash = hash
  route.value = hash
}

function syncHash() { route.value = location.hash.slice(1) }

function stopStream() {
  source?.close()
  source = null
  window.clearTimeout(refreshTimer)
}

function reportError(cause: unknown) {
  if (cause instanceof APIError && cause.status === 401 && user.value) {
    user.value = null
    stopStream()
    error.value = '会话已过期，请重新登录。'
  } else {
    error.value = cause instanceof Error ? cause.message : '服务暂不可用，请稍后重试。'
  }
}

function chooseTemplate(id: string) {
  templateId.value = id
  parameters.value = Object.fromEntries((activeTemplate.value?.fields ?? []).map(field => [field.key, field.default]))
}

function signIn(account: Account) {
  error.value = ''
  user.value = account
  go(account.role === 'applicant' ? 'mine' : 'inbox')
}

async function leave() {
  busy.value = true
  try {
    await request('/logout', {})
    user.value = null
    items.value = []
    templates.value = []
    task.value = null
    diagnostic.value = null
    reason.value = ''
    error.value = ''
    go('')
  } catch (cause) {
    reportError(cause)
  } finally {
    busy.value = false
  }
}

async function loadList(offset = 0) {
  const epoch = viewEpoch
  loading.value = true
  if (!offset) items.value = []
  try {
    const list = await request<{ items: Summary[]; next_offset: number | null }>('/tasks?scope=' + scope.value + '&offset=' + offset)
    if (epoch !== viewEpoch) return
    items.value = [...items.value, ...list.items]
    nextOffset.value = list.next_offset
  } catch (cause) {
    if (epoch === viewEpoch) reportError(cause)
  } finally {
    if (epoch === viewEpoch) loading.value = false
  }
}

async function readDetail(id: string) {
  const revision = ++detailEpoch
  try {
    const snapshot = await request<Detail>('/tasks/' + id)
    if (taskId.value !== id || revision !== detailEpoch || !user.value) return
    task.value = snapshot
    if (isTerminal(snapshot.status)) {
      stopStream()
      progress.value = 'settled'
    }
    return snapshot
  } catch (cause) {
    if (taskId.value === id && revision === detailEpoch) reportError(cause)
  }
}

function subscribe(id: string, after: number) {
  stopStream()
  progress.value = 'connecting'
  const stream = new EventSource(API + '/tasks/' + id + '/events?after=' + after)
  source = stream
  stream.onopen = () => { if (source === stream) progress.value = 'live' }
  stream.onmessage = () => {
    if (source !== stream) return
    window.clearTimeout(refreshTimer)
    refreshTimer = window.setTimeout(() => void readDetail(id), 60)
  }
  stream.onerror = () => {
    if (source !== stream) return
    progress.value = 'reconnecting'
    void readDetail(id)
  }
}

watch([user, route], async () => {
  const epoch = ++viewEpoch
  ++detailEpoch
  stopStream()
  task.value = null
  if (!user.value) return
  error.value = ''
  const id = taskId.value
  if (id) {
    loading.value = true
    const snapshot = await readDetail(id)
    if (epoch === viewEpoch) {
      loading.value = false
      if (snapshot && !isTerminal(snapshot.status)) {
        subscribe(id, snapshot.events.at(-1)?.id ?? 0)
      }
    }
  } else if (inDiagnosis.value) {
    diagnostic.value = null
    if (diagnosticId.value) {
      loading.value = true
      try {
        const report = await request<Diagnostic>('/diagnostics/' + diagnosticId.value)
        if (viewEpoch === epoch) diagnostic.value = report
      } catch (cause) {
        if (viewEpoch === epoch) reportError(cause)
      } finally {
        if (viewEpoch === epoch) loading.value = false
      }
    }
  } else if (canCreate.value) {
    loading.value = true
    try {
      templates.value = await request<TaskTemplate[]>('/templates')
      if (epoch === viewEpoch && !activeTemplate.value) chooseTemplate(templates.value[0]?.id ?? '')
    } catch (cause) {
      if (epoch === viewEpoch) reportError(cause)
    } finally {
      if (epoch === viewEpoch) loading.value = false
    }
  } else {
    await loadList()
  }
})

function submissionKey(fingerprint: string): string {
  const raw = sessionStorage.getItem('agent-hub-submission')
  const saved = raw ? JSON.parse(raw) as { fingerprint: string; key: string } : null
  if (saved?.fingerprint === fingerprint) return saved.key
  const key = crypto.randomUUID()
  sessionStorage.setItem('agent-hub-submission', JSON.stringify({ fingerprint, key }))
  return key
}

async function submit() {
  if (!activeTemplate.value || !reason.value.trim() || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const body = { template_id: templateId.value, parameters: parameters.value, reason: reason.value.trim() }
    const key = submissionKey(JSON.stringify(body))
    const created = await request<{ id: string }>('/tasks', body, { 'Idempotency-Key': key })
    sessionStorage.removeItem('agent-hub-submission')
    reason.value = ''
    go('task/' + created.id)
  } catch (cause) {
    reportError(cause)
  } finally {
    busy.value = false
  }
}

function versionBinding() {
  const current = task.value?.change?.versions.find(item => item.version === task.value?.change?.current_version)
  return current ? { version: current.version, digest: current.digest } : {}
}

async function submitChange(body: {request: string} | {diagnostic_id: string}) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const key = submissionKey(JSON.stringify(body))
    const created = await request<{ id: string }>('/changes', body, { 'Idempotency-Key': key })
    sessionStorage.removeItem('agent-hub-submission')
    go('task/' + created.id)
  } catch (cause) {
    reportError(cause)
  } finally {
    busy.value = false
  }
}

async function collectDiagnostic(query: string) {
  if (!query || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await request<Diagnostic>('/diagnostics', { request: query })
    go('diagnosis/' + result.id)
  } catch (cause) {
    reportError(cause)
  } finally {
    busy.value = false
  }
}

async function revise(value: string) {
  const id = taskId.value
  if (!id || deciding.value) return
  deciding.value = true
  error.value = ''
  try {
    await request('/tasks/' + id + '/revise', { request: value, ...versionBinding() })
    await readDetail(id)
  } catch (cause) {
    reportError(cause)
  } finally {
    deciding.value = false
  }
}

async function reconcile() {
  const id = taskId.value
  if (!id || deciding.value) return
  deciding.value = true
  error.value = ''
  try {
    await request('/tasks/' + id + '/reconcile', {})
    await readDetail(id)
  } catch (cause) {
    reportError(cause)
  } finally {
    deciding.value = false
  }
}

async function decide(approved: boolean, comment: string, returned = false) {
  const id = taskId.value
  if (!id || deciding.value) return
  deciding.value = true
  error.value = ''
  try {
    await request('/tasks/' + id + '/decision', { approved, comment, return_for_changes: returned, ...versionBinding() })
    await readDetail(id)
  } catch (cause) {
    reportError(cause)
    if (cause instanceof APIError && cause.status === 409) await readDetail(id)
  } finally {
    deciding.value = false
  }
}

onMounted(async () => {
  window.addEventListener('hashchange', syncHash)
  try {
    user.value = await request<Account>('/me')
  } catch (cause) {
    if (!(cause instanceof APIError) || cause.status !== 401) reportError(cause)
  } finally {
    initializing.value = false
  }
})

onUnmounted(() => {
  window.removeEventListener('hashchange', syncHash)
  stopStream()
})
</script>

<template>
  <AuthPage v-if="!user" :registering="route === 'register'" :initializing="initializing" :startup-error="error"
            @signed-in="signIn" @show-login="go('login')" />

  <div v-else class="workspace">
    <aside class="sidebar">
      <div class="wordmark"><span class="logo">A</span>Enterprise Agent Hub</div>
      <nav aria-label="工作台">
        <template v-if="user.role === 'applicant'">
          <a href="#mine" :aria-current="!taskId && !canCreate && !inDiagnosis ? 'page' : undefined">我的申请</a>
          <a href="#diagnosis" :aria-current="inDiagnosis ? 'page' : undefined">发版前诊断</a>
        </template>
        <template v-else>
          <a href="#inbox" :aria-current="!taskId && scope === 'inbox' ? 'page' : undefined">待我审批</a>
          <a href="#reviewed" :aria-current="!taskId && scope === 'reviewed' ? 'page' : undefined">已处理</a>
        </template>
      </nav>
      <div class="identity">
        <div><strong>{{ user.label }}</strong><p>{{ user.username }}</p></div>
        <button class="quiet-button" type="button" :disabled="busy" @click="leave">退出</button>
      </div>
    </aside>

    <main class="content">
      <p v-if="error" class="alert content-alert" role="alert">{{ error }}</p>
      <template v-if="taskId">
        <a class="back-link" :href="user.role === 'applicant' ? '#mine' : '#inbox'">← 返回任务列表</a>
        <TaskDetail v-if="task" :task="task" :user="user" :progress="progress" :deciding="deciding"
                    @decision="decide" @revise="revise" @reconcile="reconcile" />
        <p v-else-if="loading" class="muted">正在加载任务详情</p>
      </template>

      <DiagnosticPage v-else-if="inDiagnosis" :diagnostic="diagnostic" :busy="busy || loading"
                      @collect="collectDiagnostic" @promote="submitChange({ diagnostic_id: $event })" />

      <template v-else-if="canCreate">
        <a class="back-link" href="#mine">← 返回我的申请</a>
        <div class="page-heading"><div><h1>新建申请</h1><p>描述变更需求，或使用手动检查模板。</p></div></div>
        <div class="actions mode-picker">
          <button type="button" :class="newMode === 'agent' ? 'primary' : 'quiet-button'" :aria-pressed="newMode === 'agent'" @click="newMode = 'agent'">自然语言</button>
          <button type="button" :class="newMode === 'template' ? 'primary' : 'quiet-button'" :aria-pressed="newMode === 'template'" @click="newMode = 'template'">手动模板</button>
        </div>
        <form v-if="newMode === 'agent'" class="panel section" @submit.prevent="submitChange({ request: requirement.trim() })">
          <h2>用自然语言描述需求</h2>
          <label for="requirement">变更需求</label>
          <textarea id="requirement" v-model="requirement" rows="4" maxlength="800" required></textarea>
          <div class="actions"><button class="primary" type="submit" :disabled="busy || !requirement.trim()">生成计划</button></div>
        </form>
        <div v-else class="detail-grid">
          <form class="panel section" @submit.prevent="submit">
            <h2>任务参数</h2>
            <label for="template">检查模板</label>
            <select id="template" :value="templateId" :disabled="loading" required @change="chooseTemplate(($event.target as HTMLSelectElement).value)">
              <option v-for="template in templates" :key="template.id" :value="template.id">{{ template.name }}</option>
            </select>
            <template v-for="field in activeTemplate?.fields ?? []" :key="field.key">
              <label :for="field.key">{{ field.label }}</label>
              <select :id="field.key" v-model="parameters[field.key]" required>
                <option v-for="option in field.options" :key="option.value" :value="option.value">{{ option.label }}</option>
              </select>
            </template>
            <label for="reason">申请说明</label>
            <textarea id="reason" v-model="reason" rows="4" maxlength="400" required placeholder="填写本次检查的目的"></textarea>
            <div class="actions"><button class="primary" type="submit" :disabled="busy || loading || !reason.trim()">提交申请</button></div>
          </form>
          <section v-if="activeTemplate" class="panel section">
            <h2>{{ activeTemplate.name }}</h2>
            <p>{{ activeTemplate.description }}</p>
            <div class="notice"><strong>审批条件</strong><p>{{ activeTemplate.approval }}</p></div>
            <p>{{ activeTemplate.expected }}</p>
          </section>
        </div>
      </template>

      <template v-else>
        <div class="page-heading">
          <div><p class="eyebrow">研发运维审批工作台</p><h1>{{ titles[scope] }}</h1></div>
          <a v-if="user.role === 'applicant'" href="#new" class="primary link-button">新建申请</a>
        </div>
        <section class="panel">
          <div v-if="items.length" class="table-scroll">
            <table>
              <thead><tr><th>任务</th><th v-if="user.role === 'approver'">提交人</th><th>状态</th><th>提交时间</th></tr></thead>
              <tbody>
                <tr v-for="item in items" :key="item.id">
                  <td><a class="task-link" :href="'#task/' + item.id">{{ item.template_name }}</a><p class="row-reason">{{ item.reason }}</p></td>
                  <td v-if="user.role === 'approver'">{{ actorName(item.applicant) }}</td>
                  <td><span class="badge" :data-status="item.status">{{ stateLabels[item.status] }}</span></td>
                  <td>{{ formatTime(item.created_at) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="empty">{{ loading ? '正在加载任务' : scope === 'inbox' ? '暂无待审批任务' : '暂无任务记录' }}</div>
          <div v-if="nextOffset !== null && items.length" class="actions pager">
            <button type="button" class="quiet-button" :disabled="loading" @click="loadList(nextOffset ?? 0)">加载更多</button>
          </div>
        </section>
      </template>
    </main>
  </div>
</template>
