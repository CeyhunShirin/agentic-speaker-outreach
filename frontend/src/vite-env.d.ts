/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

// Some package mirrors omit declaration artifacts even though the runtime
// bundles are present. These small fallbacks keep the app type-checkable.
declare module 'react-router-dom' {
  import type { ComponentType, ReactNode } from 'react'
  export const BrowserRouter: ComponentType<{ children?: ReactNode }>
  export const Routes: ComponentType<{ children?: ReactNode }>
  export const Route: ComponentType<Record<string, unknown>>
  export const Navigate: ComponentType<{ to: string; replace?: boolean }>
  export const Outlet: ComponentType
  export const Link: ComponentType<Record<string, unknown>>
  export function useLocation(): { pathname: string }
}

declare module 'recharts' {
  import type { ComponentType } from 'react'
  export const ResponsiveContainer: ComponentType<Record<string, unknown>>
  export const BarChart: ComponentType<Record<string, unknown>>
  export const Bar: ComponentType<Record<string, unknown>>
  export const CartesianGrid: ComponentType<Record<string, unknown>>
  export const XAxis: ComponentType<Record<string, unknown>>
  export const YAxis: ComponentType<Record<string, unknown>>
  export const Tooltip: ComponentType<Record<string, unknown>>
  export const Legend: ComponentType<Record<string, unknown>>
  export const PieChart: ComponentType<Record<string, unknown>>
  export const Pie: ComponentType<Record<string, unknown>>
  export const Cell: ComponentType<Record<string, unknown>>
}
