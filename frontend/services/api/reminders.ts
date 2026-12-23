import API from "./client";

function authHeaders(): Record<string, string> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API}${path}`, init);
  } catch {
    throw new Error("Cannot reach the RajOS server. Check your connection and try again.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401) {
      throw new Error("You are not signed in. Please sign in again.");
    }
    throw new Error((data as { detail?: string }).detail || `Request failed (HTTP ${res.status})`);
  }
  return data as T;
}

export type ReminderKind = "once" | "daily" | "weekly" | "monthly" | "yearly" | "custom";

export interface Reminder {
  id: number;
  user_id: number;
  task_id: number | null;
  task_title: string | null;
  kind: ReminderKind;
  frequency: ReminderKind;
  interval_count: number;
  interval_unit: ReminderKind | null;
  message: string;
  trigger_time: string;
  status: string;
  delivery_attempts: number;
  last_delivered_at: string | null;
  acknowledged_at: string | null;
  dismissed_at: string | null;
  created_at: string | null;
  overdue: boolean;
  urgency: "normal" | "urgent" | "overdue";
}

export interface ReminderPreferences {
  master_enabled: boolean;
  task_notifications: boolean;
  voice_reminders: boolean;
  daily_briefing: boolean;
  overdue_reminders: boolean;
  upcoming_alerts: boolean;
  recurring_reminders: boolean;
  morning_briefing_time: string;
  evening_summary_time: string;
  lead_time_minutes: number;
  quiet_hours_start: string | null;
  quiet_hours_end: string | null;
  max_attempts: number;
  repeat_interval_minutes: number;
  timezone: string;
  last_sync_at: string | null;
  updated_at: string | null;
  quiet_hours_active?: boolean;
}

export interface ReminderSummary {
  pending_reminders: number;
  upcoming_reminders: number;
  overdue_reminders: number;
  next_reminder: string | null;
  total_tasks: number;
  completed_tasks: number;
  pending_tasks: number;
  overdue_tasks: number;
  due_today: number;
  notifications_enabled: boolean;
  last_sync_at: string | null;
}

export async function fetchReminderPreferences(): Promise<ReminderPreferences> {
  return request<ReminderPreferences>("/v2/assistant/preferences", {
    headers: authHeaders(),
    cache: "no-store",
  });
}

export async function updateReminderPreferences(
  patch: Partial<ReminderPreferences>
): Promise<ReminderPreferences> {
  return request<ReminderPreferences>("/v2/assistant/preferences", {
    method: "PUT",
    headers: authHeaders(),
    body: JSON.stringify(patch),
  });
}

export async function resetReminderPreferences(): Promise<ReminderPreferences> {
  return request<ReminderPreferences>("/v2/assistant/preferences/reset", {
    method: "POST",
    headers: authHeaders(),
  });
}

export async function fetchReminders(params?: {
  status?: string;
  task_id?: number;
  limit?: number;
}): Promise<Reminder[]> {
  const query = new URLSearchParams();
  if (params?.status) query.set("status", params.status);
  if (params?.task_id) query.set("task_id", String(params.task_id));
  if (params?.limit) query.set("limit", String(params.limit));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return request<Reminder[]>(`/v2/assistant/reminders${suffix}`, {
    headers: authHeaders(),
    cache: "no-store",
  });
}

export async function fetchUpcomingReminders(hours?: number): Promise<Reminder[]> {
  const suffix = hours ? `?hours=${hours}` : "";
  return request<Reminder[]>(`/v2/assistant/reminders/upcoming${suffix}`, {
    headers: authHeaders(),
    cache: "no-store",
  });
}

export async function fetchOverdueReminders(): Promise<Reminder[]> {
  return request<Reminder[]>("/v2/assistant/reminders/overdue", {
    headers: authHeaders(),
    cache: "no-store",
  });
}

export async function fetchReminderHistory(limit = 50): Promise<Reminder[]> {
  return request<Reminder[]>(`/v2/assistant/reminders/history?limit=${limit}`, {
    headers: authHeaders(),
    cache: "no-store",
  });
}

export async function fetchReminderSummary(): Promise<ReminderSummary> {
  return request<ReminderSummary>("/v2/assistant/notifications/summary", {
    headers: authHeaders(),
    cache: "no-store",
  });
}

export async function snoozeReminder(reminderId: number, minutes = 10): Promise<Reminder> {
  return request<Reminder>(`/v2/assistant/reminders/${reminderId}/snooze`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({ snooze_minutes: minutes }),
  });
}

export async function acknowledgeReminder(reminderId: number): Promise<Reminder> {
  return request<Reminder>(`/v2/assistant/reminders/${reminderId}/acknowledge`, {
    method: "POST",
    headers: authHeaders(),
  });
}

export async function dismissReminder(reminderId: number): Promise<Reminder> {
  return request<Reminder>(`/v2/assistant/reminders/${reminderId}/dismiss`, {
    method: "POST",
    headers: authHeaders(),
  });
}
