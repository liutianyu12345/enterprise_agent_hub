<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ChangePanel from './ChangePanel.vue'
import { actorName, formatTime, stateLabels, type Account, type Detail, type Progress } from './api'

const props = defineProps<{ task: Detail; user: Account; progress: Progress; deciding: boolean }>()
const emit = defineEmits<{ decision: [approved: boolean, comment: string, returned?: boolean]; revise: [request: string]; reconcile: [] }>()
const comment = ref('')
watch(() => props.task.id, () => { comment.value = '' })

const canDecide = computed(() => props.user.username === props.task.reviewer && props.task.status === 'PENDING_APPROVAL')
const progressLabel = {
  connecting: '正在连接实时更新',
  live: '实时更新',
  reconnecting: '正在重连',
  settled: '已读取历史',
}
const eventLabels: Record<string, string> = {
  AGENT_SUBMITTED: '提交自然语言需求', PLANNING: '开始规划', INTENT: '提取意图',
  POLICY: '检索规范与观测', DRAFT: '生成草案', VALIDATION_STEP: '校验与预演', CLARIFICATION: '等待澄清',
  REVISION_REQUESTED: '申请修订', NEEDS_REVIEW: '转人工核对', RETURNED: '退回修改', PENDING_APPROVAL: '提交版本审批',
  SUBMITTED: '提交申请', APPROVED: '审批通过', REJECTED: '审批驳回', STARTED: '开始执行',
  PROGRESS: '执行进度', SUCCEEDED: '检查通过', FAILED: '检查失败',
  TIMED_OUT: '任务超时', NEEDS_CONFIRMATION: '执行结果待确认', RECONCILED: '核实目标现状',
}

function decide(approved: boolean) {
  const value = comment.value.trim()
  if (value && !props.deciding) emit('decision', approved, value)
}
</script>

<template>
  <div class="page-heading detail-heading">
    <div>
      <p class="eyebrow">任务详情</p>
      <h1>{{ task.template_name }}</h1>
      <p class="muted task-id">{{ task.id }}</p>
    </div>
    <span class="badge" :data-status="task.status" role="status">{{ stateLabels[task.status] }}</span>
  </div>

  <div class="meta-grid panel">
    <div><span>提交人</span><strong>{{ task.applicant }}</strong></div>
    <div><span>审批人</span><strong>{{ actorName(task.reviewer) }} · {{ task.reviewer }}</strong></div>
    <div><span>提交时间</span><strong>{{ formatTime(task.created_at) }}</strong></div>
    <div><span>执行次数</span><strong>{{ task.run_count }} 次</strong></div>
  </div>

  <div class="detail-grid">
    <div class="stack">
      <ChangePanel v-if="task.change" :task="task" :user="user" :busy="deciding"
                   @decision="(approved, reason, returned) => emit('decision', approved, reason, returned)"
                   @revise="emit('revise', $event)" @reconcile="emit('reconcile')" />
      <section v-else class="panel section">
        <div class="section-heading"><h2>申请与校验</h2><span class="muted">模板 v{{ task.template_version }}</span></div>
        <p class="multiline">{{ task.reason }}</p>
        <dl class="key-values">
          <div v-for="(value, label) in task.preflight.parameters" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
        </dl>
        <ul class="checks">
          <li v-for="check in task.preflight.checks" :key="check.label">
            <strong>{{ check.label }}</strong><span>{{ check.detail }}</span>
          </li>
        </ul>
        <div class="notice"><strong>风险说明</strong><p>{{ task.preflight.risk }}</p></div>
        <p class="muted expected">{{ task.preflight.expected }}</p>
      </section>

      <section v-if="canDecide && !task.change" class="panel section">
        <h2>处理审批</h2>
        <label for="decision-comment">审批意见</label>
        <textarea id="decision-comment" v-model="comment" maxlength="500" rows="3" placeholder="记录同意或驳回的理由"></textarea>
        <div class="actions">
          <button class="primary" type="button" :disabled="!comment.trim() || deciding" @click="decide(true)">通过并执行</button>
          <button class="danger-button" type="button" :disabled="!comment.trim() || deciding" @click="decide(false)">驳回申请</button>
        </div>
      </section>

      <section v-if="task.review && !task.change" class="panel section">
        <div class="section-heading">
          <h2>审批决定</h2>
          <span class="badge" :data-status="task.review.approved ? 'SUCCEEDED' : 'REJECTED'">{{ task.review.approved ? '已通过' : '已驳回' }}</span>
        </div>
        <p class="muted">{{ actorName(task.review.reviewer) }} · {{ formatTime(task.review.decided_at) }}</p>
        <p class="multiline">{{ task.review.comment }}</p>
      </section>

      <section v-if="!task.change && task.status !== 'REJECTED' && (task.result || task.started_at || task.finished_at)" class="panel section">
        <div class="section-heading"><h2>执行结果</h2><span v-if="task.result" class="muted">{{ task.result.source }}</span></div>
        <dl class="key-values">
          <div><dt>开始时间</dt><dd>{{ formatTime(task.started_at) }}</dd></div>
          <div><dt>结束时间</dt><dd>{{ formatTime(task.finished_at) }}</dd></div>
        </dl>
        <template v-if="task.result && 'checks' in task.result">
          <ul class="checks results">
            <li v-for="check in task.result.checks" :key="check.label">
              <strong>{{ check.label }} <span :class="check.passed ? 'text-good' : 'text-error'">{{ check.passed ? '通过' : '未通过' }}</span></strong>
              <span>观察值 {{ check.observed }} · 预期 {{ check.expected }}</span>
            </li>
          </ul>
        </template>
        <p v-else class="muted">{{ task.events.at(-1)?.message }}</p>
      </section>
    </div>

    <section class="panel section timeline-panel">
      <div class="section-heading"><h2>审批与执行记录</h2><span class="stream-indicator" :data-progress="progress">{{ progressLabel[progress] }}</span></div>
      <ol class="timeline" aria-label="审批与执行记录">
        <li v-for="event in task.events" :key="event.id">
          <div class="event-indicator" :data-status="event.status"></div>
          <div class="event-heading"><strong>{{ eventLabels[event.action] ?? event.action }}</strong><time :datetime="event.occurred_at">{{ formatTime(event.occurred_at) }}</time></div>
          <p class="muted">{{ actorName(event.actor) }}</p>
          <p class="multiline">{{ event.message }}</p>
        </li>
      </ol>
    </section>
  </div>
</template>
