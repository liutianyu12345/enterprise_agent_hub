<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { actorName, formatTime, type Account, type Detail } from './api'

const props = defineProps<{ task: Detail; user: Account; busy: boolean }>()
const emit = defineEmits<{
  decision: [approved: boolean, comment: string, returned: boolean]
  revise: [request: string]
  reconcile: []
}>()
const selected = ref<number | null>(null)
const revision = ref('')
const comment = ref('')
const change = computed(() => props.task.change)
const plan = computed(() => change.value?.versions.find(item => item.version === (selected.value ?? change.value?.current_version)))
const viewingCurrent = computed(() => plan.value?.version === change.value?.current_version)
const reviewer = computed(() => props.user.username === props.task.reviewer)
const canReview = computed(() => reviewer.value && viewingCurrent.value && Boolean(plan.value)
  && ['PENDING_APPROVAL', 'NEEDS_REVIEW'].includes(props.task.status))
const canRevise = computed(() => (viewingCurrent.value || !plan.value) && (
  (props.task.status === 'CLARIFICATION' && props.user.username === props.task.applicant)
  || ['RETURNED', 'NEEDS_REVIEW', 'PENDING_APPROVAL'].includes(props.task.status)
))
watch([() => props.task.id, () => change.value?.current_version], () => {
  selected.value = null
  revision.value = ''
  comment.value = ''
})

const sandboxLabels: Record<string, string> = {
  PASSED: '成功', FAILED: '失败', SKIPPED: '已阻断', UNAVAILABLE: '环境不可用', TIMED_OUT: '超时',
}
const briefClaims = {
  expected_impact: '预计影响', observation: '实际样本观测', validated: '已验证', remaining_risk: '剩余风险',
} as const

function revise() {
  const value = revision.value.trim()
  if (value) {
    emit('revise', value)
    revision.value = ''
  }
}
</script>

<template>
  <template v-if="change">
    <section class="panel section">
      <div class="section-heading"><h2>申请与澄清</h2><span class="muted">Agent 计划</span></div>
      <p class="multiline">{{ task.reason }}</p>
      <ul v-if="change.inputs.length > 1" class="checks">
        <li v-for="(message, index) in change.inputs.slice(1)" :key="index">{{ message }}</li>
      </ul>
      <ul v-if="change.questions.length" class="checks">
        <li v-for="question in change.questions" :key="question">{{ question }}</li>
      </ul>
      <p v-if="task.status === 'VALIDATING'" class="muted">正在生成并验证计划，可在右侧查看进度。</p>
      <template v-if="canRevise">
        <label for="revision">{{ task.status === 'CLARIFICATION' ? '补充说明' : '自然语言修订' }}</label>
        <textarea id="revision" v-model="revision" rows="3" maxlength="800" placeholder="例如，把超时时间改为 60 秒"></textarea>
        <div class="actions"><button class="quiet-button" type="button"
            :disabled="busy || !revision.trim()" @click="revise">{{ task.status === 'CLARIFICATION' ? '提交澄清' : '让 Agent 修订' }}</button></div>
      </template>
    </section>

    <template v-if="plan">
      <section class="panel section">
        <div class="section-heading"><h2>审批材料</h2><span class="badge" :data-status="plan.executable ? 'SUCCEEDED' : 'NEEDS_REVIEW'">{{ plan.executable ? '验证通过' : '需人工核对' }}</span></div>
        <label for="plan-version">计划版本</label>
        <select id="plan-version" :value="selected ?? change.current_version"
                @change="selected = Number(($event.target as HTMLSelectElement).value)">
          <option v-for="item in change.versions" :key="item.version" :value="item.version">v{{ item.version }}{{ item.version === change.current_version ? ' · 当前版本' : '' }}</option>
        </select>
        <p class="muted task-id">SHA-256 {{ plan.digest }}</p>
        <p class="muted">{{ plan.material.source === 'model' ? '模型参与生成' : plan.material.source === 'fixture' ? '演示模型替身' : '计划生成不可用' }}</p>
        <dl v-if="plan.material.plan" class="key-values">
          <div><dt>操作</dt><dd>{{ plan.material.plan.action === 'scale' ? '调整副本' : '只读检查' }}</dd></div>
          <div><dt>目标</dt><dd>{{ plan.material.plan.environment }} / {{ plan.material.plan.service }}</dd></div>
          <div v-if="plan.material.plan.action === 'scale'"><dt>目标副本数</dt><dd>{{ plan.material.plan.replicas }}</dd></div>
          <div><dt>执行超时</dt><dd>{{ plan.material.plan.timeout_seconds }} 秒</dd></div>
        </dl>
        <p v-if="plan.material.rationale" class="multiline">{{ plan.material.rationale }}</p>
        <details v-if="plan.material.manifest" class="separated" open>
          <summary>K8s YAML 草案</summary><pre class="code-block">{{ plan.material.manifest }}</pre>
        </details>
        <div v-if="plan.material.brief" class="notice">
          <strong>审批简报</strong>
          <p>{{ plan.material.brief.summary }}</p>
          <template v-for="(label, field) in briefClaims" :key="field">
            <p v-if="plan.material.brief[field]">
              {{ label }} · {{ plan.material.brief[field] }}
              <small v-if="plan.material.brief.citations?.[field]?.length" class="muted">（{{ plan.material.brief.citations[field].join(' · ') }}）</small>
            </p>
          </template>
          <p v-for="item in plan.material.brief.pending" :key="item">待确认 · {{ item }}</p>
          <p v-if="plan.material.brief.citations?.pending?.length" class="muted">待确认依据 {{ plan.material.brief.citations.pending.join(' · ') }}</p>
          <p v-if="plan.material.brief.links?.length" class="muted">依据 {{ plan.material.brief.links.join(' · ') }}</p>
        </div>
      </section>

      <section v-if="plan.material.refs?.length || plan.material.evidence?.source" class="panel section">
        <h2>规范与观测证据</h2>
        <ul class="checks">
          <li v-for="ref in plan.material.refs" :key="ref.id + ref.version + ref.clause">
            <strong>{{ ref.id }} · v{{ ref.version }} · {{ ref.clause }}</strong><span>{{ ref.summary }}</span>
          </li>
          <li v-for="issue in plan.material.norm_issues" :key="issue" class="text-error">{{ issue }}</li>
          <li v-if="plan.material.evidence?.source">
            <strong>OBS-01 · {{ plan.material.evidence.status }}</strong><span>{{ plan.material.evidence.source }} · 采集 {{ formatTime(plan.material.evidence.collected_at ?? null) }}</span>
            <span>副本 {{ plan.material.evidence.replicas }} · 资源修订 {{ plan.material.evidence.revision }}</span>
            <span>监控标签 {{ plan.material.evidence.monitoring ? '已开启' : '未开启' }} · 样本时间 {{ formatTime(plan.material.evidence.observed_at ?? null) }}</span>
            <span v-for="event in plan.material.evidence.events" :key="event.reason">{{ event.reason }} · {{ event.count }} 次 · {{ event.message }}</span>
            <span v-for="record in plan.material.evidence.history" :key="record.finished_at">历史操作 {{ record.handler ?? '待核对' }} · {{ record.status }} · {{ formatTime(record.finished_at) }}</span>
          </li>
          <template v-if="plan.material.diagnosis">
            <li v-for="item in plan.material.diagnosis.report.observations" :key="item.metric">
              <strong>{{ item.metric }} · {{ item.actual }}</strong><span>{{ item.evidence }} · 阈值 {{ item.threshold }} · {{ item.source }}</span>
            </li>
            <li v-for="tool in plan.material.diagnosis.report.evidence" :key="tool.tool">
              <strong>{{ tool.tool }} · {{ tool.status }}</strong><span>{{ tool.source }} · {{ formatTime(tool.collected_at) }}</span>
            </li>
          </template>
        </ul>
      </section>

      <section v-if="plan.material.rounds?.length" class="panel section">
        <h2>静态检查与容器预演</h2>
        <details v-for="attempt in plan.material.rounds" :key="attempt.number" class="separated" :open="attempt.number === plan.material.rounds?.length">
          <summary>第 {{ attempt.number }} 轮 · {{ sandboxLabels[attempt.sandbox.status] }}</summary>
          <ul class="checks">
            <li v-for="rule in attempt.checks" :key="rule.id">
              <strong :class="rule.passed ? 'text-good' : 'text-error'">{{ rule.id }} · {{ rule.severity }} · {{ rule.path }}</strong><span>{{ rule.reason }}</span>
            </li>
          </ul>
          <p class="separated">{{ attempt.sandbox.code }} · {{ attempt.sandbox.output }}</p>
          <p v-if="attempt.sandbox.after !== undefined">预演副本 {{ attempt.sandbox.before }} → {{ attempt.sandbox.after }}</p>
          <details v-if="attempt.sandbox.isolation" class="separated"><summary>容器隔离证据</summary><pre class="code-block">{{ JSON.stringify(attempt.sandbox.isolation, null, 2) }}</pre></details>
          <details class="separated">
            <summary>草案与参数差异</summary>
            <pre v-if="attempt.diff" class="code-block">{{ attempt.diff }}</pre>
            <p v-else class="muted">本轮 YAML 无变化。</p>
            <ul class="checks"><li v-for="field in attempt.parameter_diff" :key="field.field">{{ field.field }} · {{ field.before ?? '—' }} → {{ field.after ?? '—' }}</li></ul>
          </details>
        </details>
      </section>
    </template>

    <section v-if="canReview" class="panel section">
      <h2>处理 v{{ plan?.version }} 审批</h2>
      <label for="plan-comment">审批意见</label>
      <textarea id="plan-comment" v-model="comment" maxlength="500" rows="3"></textarea>
      <div class="actions">
        <button class="primary" type="button" :disabled="busy || !comment.trim() || !plan?.executable" @click="emit('decision', true, comment.trim(), false)">通过并执行</button>
        <button class="quiet-button" type="button" :disabled="busy || !comment.trim()" @click="emit('decision', false, comment.trim(), true)">退回修改</button>
        <button class="danger-button" type="button" :disabled="busy || !comment.trim()" @click="emit('decision', false, comment.trim(), false)">驳回申请</button>
      </div>
    </section>

    <section v-if="change.reviews.length" class="panel section">
      <h2>版本审批记录</h2>
      <ul class="checks">
        <li v-for="review in change.reviews" :key="review.version">
          <strong>v{{ review.version }} · {{ {approve: '通过', reject: '驳回', return: '退回修改'}[review.decision] }}</strong>
          <span>{{ actorName(review.reviewer) }} · {{ formatTime(review.decided_at) }}</span><p class="multiline">{{ review.comment }}</p>
        </li>
      </ul>
    </section>

    <section v-if="change.execution" class="panel section">
      <h2>受控执行</h2>
      <p>获批版本 v{{ change.execution.version }} · {{ change.execution.handler ?? '等待处理' }}</p>
      <p v-if="task.result && 'outcome' in task.result">{{ task.result.outcome }}</p>
      <p v-if="task.result && 'before' in task.result">实际副本 {{ task.result.before }} → {{ task.result.after }}</p>
      <pre v-if="task.result && 'replicas' in task.result" class="code-block">{{ JSON.stringify(task.result, null, 2) }}</pre>
    </section>
    <section v-if="task.status === 'NEEDS_CONFIRMATION'" class="panel section">
      <h2>核实执行目标</h2>
      <p>核实结果与原执行记录一并保留。需要再次变更时，请根据当前状态发起新申请。</p>
      <div v-if="reviewer" class="actions"><button class="quiet-button" type="button" :disabled="busy"
          @click="emit('reconcile')">读取目标现状</button></div>
      <ul v-if="change.reconciliations.length" class="checks">
        <li v-for="record in change.reconciliations" :key="record.id">
          <strong>v{{ record.version }} · {{ record.observation.status }}</strong>
          <span>{{ record.observation.source }} · {{ record.actor }} · {{ formatTime(record.created_at) }}</span>
          <span>获批副本 {{ record.observation.expected_replicas ?? '—' }} · 当前副本 {{ record.observation.observed_replicas ?? '—' }}</span>
        </li>
      </ul>
    </section>
  </template>
</template>
