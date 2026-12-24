import { createApp } from 'vue'
import './styles/theme.css'
import App from './App.vue'

import GuestScreen from './components/GuestScreen.vue'

// 同一标签页粘贴另一条分享链接时，也必须重新进入独立访客流程。
window.addEventListener('hashchange', () => {
  if (location.hash.startsWith('#share=')) location.reload()
})

createApp(location.hash.startsWith('#share=') ? GuestScreen : App).mount('#app')
