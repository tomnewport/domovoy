import { createRouter, createWebHistory } from 'vue-router'

// `meta.nav` names the navigation entry a page belongs to (see
// components/layout/destinations.ts), or is false for pages without
// navigation (logging in, joining).
const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/',
      name: 'home',
      component: () => import('@/views/TasksView.vue'),
      meta: { nav: 'tasks' }
    },
    {
      path: '/tasks',
      name: 'tasks',
      component: () => import('@/views/TasksView.vue'),
      meta: { nav: 'tasks' }
    },
    {
      path: '/tasks/:jobId/edit',
      name: 'tasksEditor',
      component: () => import('@/views/TasksView.vue'),
      meta: { nav: 'tasks' }
    },
    {
      path: '/homes',
      name: 'homes',
      component: () => import('@/views/HomesView.vue'),
      meta: { nav: 'homes' }
    },
    {
      path: '/homes/:homeId',
      name: 'HomeDetail',
      component: () => import('@/views/HomeDetailView.vue'),
      meta: { nav: 'homes' }
    },
    {
      path: '/homes/:homeId/jobs',
      name: 'HomeJobList',
      component: () => import('@/views/HomeJobsView.vue'),
      meta: { nav: 'homes' }
    },
    {
      path: '/homes/:homeId/jobs/:jobId',
      name: 'HomeJobEditor',
      component: () => import('@/views/HomeJobsView.vue'),
      meta: { nav: 'homes' }
    },
    {
      path: '/capacity',
      name: 'capacity',
      component: () => import('@/views/CapacityView.vue'),
      meta: { nav: 'capacity' }
    },
    {
      path: '/profile',
      name: 'profile',
      component: () => import('@/views/ProfileView.vue'),
      meta: { nav: 'profile' }
    },
    {
      path: '/join/:token',
      name: 'join',
      component: () => import('@/views/JoinHomeView.vue'),
      meta: { nav: false }
    },
    {
      path: '/register',
      name: 'register',
      component: () => import('@/views/RegisterView.vue'),
      meta: { nav: false }
    },
    {
      path: '/auth_link/:emailB64/:emailCode',
      name: 'auth_link_login',
      component: () => import('@/views/AuthLinkLogin.vue'),
      meta: { nav: false }
    },
    {
      path: '/auth_link/error',
      name: 'auth_link_error',
      component: () => import('@/views/AuthLinkError.vue'),
      meta: { nav: false }
    }
  ]
})

export default router
