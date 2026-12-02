<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { request, type Account } from './api'

const props = defineProps<{ registering: boolean; initializing: boolean; startupError: string }>()
const emit = defineEmits<{ signedIn: [account: Account]; showLogin: [] }>()
const username = ref('')
const password = ref('')
const confirmation = ref('')
const visible = ref(false)
const pending = ref(false)
const error = ref('')
const notice = ref('')
const passwordType = computed(() => visible.value ? 'text' : 'password')

watch(() => props.registering, (registering) => {
  password.value = ''
  confirmation.value = ''
  visible.value = false
  error.value = ''
  if (registering) notice.value = ''
})

async function submit() {
  if (pending.value) return
  error.value = ''
  notice.value = ''
  if (props.registering && password.value !== confirmation.value) {
    error.value = '两次输入的密码不一致。'
    return
  }

  const registering = props.registering
  pending.value = true
  try {
    const body = { username: username.value.trim(), password: password.value }
    const account = await request<Account>(registering ? '/register' : '/login', body)
    if (registering) {
      username.value = account.username
      notice.value = '注册成功，请用新账号登录。'
      emit('showLogin')
    } else {
      emit('signedIn', account)
    }
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '服务暂不可用，请稍后重试。'
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <main class="login-layout">
    <div class="login-intro">
      <div class="wordmark"><span class="logo">A</span>Enterprise Agent Hub</div>
      <h1>研发运维<br>审批工作台</h1>
      <p>提交测试环境检查，通过复核后查看执行进度和审计记录。</p>
    </div>

    <section class="panel login-panel" aria-labelledby="auth-title">
      <nav class="auth-nav" aria-label="账号入口">
        <a href="#login" :aria-current="!registering ? 'page' : undefined">登录</a>
        <a href="#register" :aria-current="registering ? 'page' : undefined">注册</a>
      </nav>
      <h2 id="auth-title">{{ registering ? '注册申请人账号' : '登录工作台' }}</h2>

      <p v-if="registering" class="muted auth-description">注册后可以提交申请和查看自己的任务。</p>
      <div v-else class="role-shortcuts" aria-label="演示账号">
        <button type="button" :aria-pressed="username === 'applicant'" @click="username = 'applicant'">申请人</button>
        <button type="button" :aria-pressed="username === 'approver'" @click="username = 'approver'">值班审批人</button>
      </div>

      <form @submit.prevent="submit">
        <label for="username">用户名</label>
        <input id="username" v-model.trim="username" autocomplete="username" autocapitalize="none" :spellcheck="false"
               :maxlength="registering ? 24 : 40" :pattern="registering ? '[A-Za-z][A-Za-z0-9_]{2,23}' : undefined"
               :aria-describedby="registering ? 'username-hint' : undefined" required>
        <p v-if="registering" id="username-hint" class="field-hint">3–24 个字符，以字母开头，可使用字母、数字和下划线。</p>

        <label for="password">密码</label>
        <div class="password-field">
          <input id="password" v-model="password" :type="passwordType" :autocomplete="registering ? 'new-password' : 'current-password'"
                 :minlength="registering ? 15 : undefined" :maxlength="registering ? 128 : 256"
                 :aria-describedby="registering ? 'password-hint' : undefined" required>
          <button type="button" class="quiet-button" :aria-pressed="visible" @click="visible = !visible">
            {{ visible ? '隐藏密码' : '显示密码' }}
          </button>
        </div>
        <p v-if="registering" id="password-hint" class="field-hint">使用 15–128 个字符。</p>

        <template v-if="registering">
          <label for="confirm-password">确认密码</label>
          <input id="confirm-password" v-model="confirmation" :type="passwordType" autocomplete="new-password" maxlength="128" required>
        </template>

        <p v-if="error || startupError" class="alert" role="alert">{{ error || startupError }}</p>
        <p v-if="notice && !registering" class="auth-success" role="status">{{ notice }}</p>
        <button class="primary login-button" type="submit" :disabled="pending || initializing">
          {{ pending ? (registering ? '正在注册' : '正在登录') : (registering ? '创建账号' : '登录') }}
        </button>
      </form>
    </section>
  </main>
</template>
