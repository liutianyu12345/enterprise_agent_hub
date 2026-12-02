<script setup lang="ts">
import { ref } from 'vue'
import { formatTime } from './api'
import type { Diagnostic } from './agentTypes'

defineProps<{ diagnostic: Diagnostic | null; busy: boolean }>()
const emit = defineEmits<{ collect: [query: string]; promote: [id: string] }>()
const query = ref('帮我查一下测试环境发版前有哪些配置异常')
</script>

<template>
  <div class="page-heading"><div><h1>发版前诊断</h1><p>收集测试环境订单服务的只读证据。</p></div></div>
  <form class="panel section" @submit.prevent="emit('collect', query.trim())">
    <label for="diagnostic-query">诊断需求</label>
    <textarea id="diagnostic-query" v-model="query" rows="3" maxlength="800" required></textarea>
    <div class="actions"><button class="primary" type="submit" :disabled="busy || !query.trim()">收集诊断证据</button></div>
  </form>
  <div v-if="diagnostic" class="detail-grid separated">
    <div class="stack">
      <section class="panel section">
        <div class="section-heading"><h2>实际观测</h2><span class="muted">{{ diagnostic.report.model_source === 'model' ? '模型选工具' : '演示工具调用替身' }}</span></div>
        <p class="muted">{{ diagnostic.report.scope.environment }} / {{ diagnostic.report.scope.service }}</p>
        <ul v-if="diagnostic.report.observations.length" class="checks">
          <li v-for="item in diagnostic.report.observations" :key="item.metric">
            <strong>{{ item.metric }} · {{ item.actual }}</strong>
            <span :class="item.abnormal ? 'text-error' : 'text-good'">{{ item.abnormal ? '异常' : '正常' }}</span>
            <span>阈值 {{ item.threshold }} · {{ item.source }}</span>
            <span>证据 {{ item.evidence }}</span>
          </li>
        </ul>
        <p v-else class="muted">当前缺少可用观测。</p>
      </section>
      <section class="panel section">
        <h2>可能原因</h2>
        <ul v-if="diagnostic.report.hypotheses.length" class="checks">
          <li v-for="hypothesis in diagnostic.report.hypotheses" :key="hypothesis.description">
            <strong>{{ hypothesis.status }}</strong><span>{{ hypothesis.description }}</span>
            <span>证据 {{ hypothesis.evidence }}</span>
          </li>
        </ul>
        <p v-else class="muted">暂无足够证据提出原因。</p>
        <h2 class="separated">建议</h2><p>{{ diagnostic.report.recommendation }}</p>
        <div class="actions"><button class="primary" type="button"
             :disabled="busy || !diagnostic.report.promotable" @click="emit('promote', diagnostic.id)">生成待审计划</button></div>
      </section>
    </div>
    <section class="panel section">
      <h2>工具证据</h2>
      <ul class="checks">
        <li v-for="item in diagnostic.report.evidence" :key="item.tool">
          <strong>{{ item.tool }} · {{ item.status }}</strong>
          <span>{{ item.source }} · 采集 {{ formatTime(item.collected_at) }}</span>
          <span v-if="item.observed_at">样本更新时间 {{ formatTime(item.observed_at) }}</span>
          <details v-if="item.data" class="separated"><summary>查看返回数据</summary><pre class="code-block">{{ JSON.stringify(item.data, null, 2) }}</pre></details>
        </li>
      </ul>
    </section>
  </div>
</template>
