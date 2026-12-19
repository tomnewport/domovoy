import 'vue-router'
import type { NavKey } from '@/components/layout/destinations'

declare module 'vue-router' {
  interface RouteMeta {
    // The navigation entry the page belongs to; false for pages without
    // navigation (logging in, joining a home).
    nav?: NavKey | false
  }
}

export {}
