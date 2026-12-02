import { createRouter, createWebHistory } from 'vue-router'

import CrewLockView from '@/views/CrewLockView.vue'
import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/crew-lock', name: 'crew-lock', component: CrewLockView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
