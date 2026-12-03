export interface Option {
  value: string
  provider_value?: string | null
  weight: number
  enabled: boolean
  exclusive: boolean  // if chosen in multi, excludes all other options
  go_to_page?: number | null  // target page index for branching (null = next page)
}

export interface TextPoolItem {
  value: string
  weight: number
  enabled: boolean
  gender?: 'm' | 'f' | 'any'  // for gender-filtered name packs
}

export interface Question {
  id: string
  entry_id: string
  title: string
  description?: string
  qtype: 'single' | 'multi' | 'text' | 'textarea'
  required: boolean
  enabled: boolean
  options: Option[]
  yandex_boolean?: boolean
  yandex_matrix_row?: { question_id: string; row_id: string; title: string } | null
  exclude_selected_from?: string | null // entry_id of the checkbox question to exclude
  min_select: number
  max_select: number
  text_pool: TextPoolItem[]
  pack?: string | null           // built-in pack name as fallback
  linked_to_entry?: string | null // entry_id of gender question for name filtering
  page_index: number  // which section/page (0-based)
}

export interface ParsedForm {
  form_id: string
  provider?: 'google' | 'yandex'
  can_submit?: boolean
  title: string
  description?: string
  questions: Question[]
  page_transitions: Record<string, number>
}

export interface JobConfig {
  url: string
  form_id: string
  questions: Question[]
  page_transitions: Record<string, number>
  total: number
  concurrency: number
  min_delay: number
  max_delay: number
  retry_count: number
  batch_size: number
  batch_pause: number
}

export interface Job {
  id: string
  status: 'pending' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled'
  progress: number
  total: number
  success_count: number
  error_count: number
  created_at: string
  started_at?: string
  finished_at?: string
  config?: JobConfig
}

export interface LogEntry {
  ts: string
  level: 'INFO' | 'SUCCESS' | 'WARNING' | 'ERROR'
  message: string
  job_id: string
}

export type WSMessage =
  | ({ type: 'log' } & LogEntry)
  | ({ type: 'status' } & JobProgress)
  | { type: 'snapshot'; status: JobProgress; logs: LogEntry[] }

type JobProgress = Pick<Job, 'status' | 'progress' | 'total' | 'success_count' | 'error_count'>
