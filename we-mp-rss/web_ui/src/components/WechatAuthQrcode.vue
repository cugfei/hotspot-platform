<template>
  <a-modal
    v-model:visible="visible"
    title="微信授权"
    :footer="false"
    :mask-closable="false"
    width="400px"
    @cancel="stopPolling"
  >
    <div class="qrcode-container">
      <div v-if="loading" class="loading">
        <a-spin size="large" />
        <p>正在获取二维码...</p>
      </div>
      <div v-else-if="qrcodeUrl" class="qrcode" style="text-align:center;">
        <img :src="qrcodeUrl" alt="微信授权二维码" />
        <a-tooltip content="扫码请选择公众号或者服务号，如果没有帐号，请点击下方注册" placement="top">
        <p>请使用微信扫码授权</p>
        </a-tooltip>
        <p v-if="statusHint" class="status-hint">{{ statusHint }}</p>
        <p>如果提示没有可用帐号码，请点此
          <a-tooltip content="注册时请选择公众号或者服务号" placement="top">
          <a-link href="https://mp.weixin.qq.com/cgi-bin/registermidpage?action=index&weblogo=1&lang=zh_CN" target="_blank">注册</a-link><br/>
          </a-tooltip>
        </p>
      </div>
      <div v-else class="error">
        <a-alert type="error" :message="errorMessage" />
        <a-button type="primary" @click="startAuth">重试</a-button>
      </div>
    </div>
  </a-modal>
</template>

<script lang="ts" setup>
import { ref } from 'vue'
import { QRCode, checkQRCodeStatus, stopQRCodeStatusPolling } from '@/api/auth'
import { Message } from '@arco-design/web-vue'

const emit = defineEmits(['success', 'error'])

const visible = ref(false)
const loading = ref(false)
const qrcodeUrl = ref('')
const errorMessage = ref('')

const startAuth = async () => {
  try {
    visible.value = true
    loading.value = true
    errorMessage.value = ''
    statusHint.value = ''
    stopPolling()

    // 获取二维码
    const res = await QRCode()
    qrcodeUrl.value = res?.code
    loading.value = false

    // 开始检查授权状态（auth.ts 内部已做轮询，onStatus 回调用于展示中间态提示）
    checkQRCodeStatus((status: string) => {
      if (status === 'scanned') {
        statusHint.value = '已扫描，请在手机上确认登录'
      } else {
        statusHint.value = ''
      }
    }).then((statusRes: any) => {
      if (statusRes?.login_status) {
        emit('success', statusRes)
        visible.value = false
      }
    }).catch((err: any) => {
      console.error('检查二维码状态失败:', err)
      errorMessage.value = err?.message || '授权失败，请重试'
      // 保持弹窗可见并在弹窗内展示重试入口，避免直接关闭让用户困惑
      qrcodeUrl.value = ''
      emit('error', err)
    })
  } catch (err: any) {
    loading.value = false
    errorMessage.value = err?.message || '获取二维码失败，请重试'
    emit('error', err)
  }
}

const stopPolling = () => {
  stopQRCodeStatusPolling()
}

defineExpose({
  startAuth
})
</script>

<style scoped>
.qrcode-container {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 20px;
}

.loading,
.qrcode,
.error {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
}

.qrcode img {
  width: 200px;
  height: 200px;
}
</style>